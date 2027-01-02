#!/usr/bin/env python3
"""test_cradl_cable_route.py -- resolve a real connector face, sweep its cable and verify the case cut.

Uses KiCad to export a tiny PCB assembly with a box-shaped connector STEP model, FreeCAD to
build both conformal skins, and an exported solid cable gauge to verify the final passage.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import fem_checkpoints
import cradl_fem_iterate
from cradl_fem_memory import memory_metrics as fem_read_memory_metrics
fails = 0


def check(name, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', name, detail), flush=True)
    fails += not ok


def action_cgroup_memory_state():
    """Read the current process's actual cgroup path and its memory ancestors."""
    metrics = fem_read_memory_metrics()
    return {
        'current_bytes': metrics['cgroup_current_bytes'],
        'peak_bytes': metrics['cgroup_peak_bytes'],
        'limit_bytes': metrics['cgroup_limit_bytes'],
        'events': metrics['cgroup_events'],
        'path': metrics['cgroup_path'],
        'version': metrics['cgroup_version'],
        'mountpoint': metrics['cgroup_mountpoint'],
        'system_available_bytes': metrics['system_available_bytes'],
        'discovery_error': metrics['cgroup_discovery_error'],
    }


def report_action_cgroup_memory(label, before=None):
    state = action_cgroup_memory_state()
    detail = json.dumps(state, sort_keys=True)
    if before is not None:
        keys = set(before['events']) | set(state['events'])
        delta = {key: state['events'].get(key, 0) - before['events'].get(key, 0)
                 for key in sorted(keys)
                 if state['events'].get(key, 0) != before['events'].get(key, 0)}
        detail += ' event_delta=' + json.dumps(delta, sort_keys=True)
    print('FEM job memory %s: %s' % (label, detail), flush=True)
    return state


cradl = os.path.join(ROOT, 'cradl')
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
spec_ = importlib.util.spec_from_loader(
    'cradl_cli_cable', importlib.machinery.SourceFileLoader('cradl_cli_cable', cradl))
cli = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(cli)
fc, kc = cli.find_freecadcmd(), cli.find_kicad_cli()
if not fc or not kc:
    print('skip: needs FreeCAD (freecadcmd) and kicad-cli')
    sys.exit(0)


def connector_fp(ref, x, y, model, extra=''):
    return (
        '  (footprint "Connector_USB:USB_C_Receptacle" (layer "F.Cu") (at %g %g)\n'
        '    (property "Reference" "%s")\n'
        '    (property "Value" "USB_C")\n'
        '    (fp_rect (start -3 -2) (end 3 2) (stroke (width 0.05) (type solid)) '
        '(fill none) (layer "F.CrtYd"))\n'
        '%s'
        '    (model "%s" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) '
        '(rotate (xyz 0 0 0)))\n'
        '  )\n'
    ) % (x, y, ref, extra, model)


def mount_hole(ref, x, y):
    return (
        '  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (at %g %g)\n'
        '    (property "Reference" "%s" (at 0 -4) (layer "F.SilkS"))\n'
        '    (property "Value" "M3")\n'
        '    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) '
        '(drill 3.2) (layers "*.Cu" "*.Mask"))\n'
        '  )\n'
    ) % (x, y, ref)


T = tempfile.mkdtemp(prefix='cradl-cable-route-')
try:
    model_path = os.path.join(T, 'usb-c-mating-face.step')
    plug_model_path = os.path.join(T, 'usb-c-plug-envelope.step')
    make_model = os.path.join(T, 'make_model.py')
    with open(make_model, 'w', encoding='utf-8') as stream:
        stream.write(
            'import Part, FreeCAD as App\n'
            'Part.makeBox(6, 4, 4, App.Vector(-3, -2, 3)).exportStep(%r)\n'
            'plug = Part.makeBox(12, 4, 3, App.Vector(0, -2, -1.5))\n'
            'plug = plug.fuse(Part.makeBox(2, 2, 1, App.Vector(6, 2, -0.5)))\n'
            'plug = plug.fuse(Part.makeBox(8, 2, 1, App.Vector(8, 4, -0.5))).removeSplitter()\n'
            'plug.exportStep(%r)\n'
            % (model_path, plug_model_path)

        )
    made = subprocess.run(fc + [make_model], capture_output=True, text=True, timeout=300)
    check('synthetic connector STEP model is created',
          made.returncode == 0 and os.path.isfile(model_path) and os.path.getsize(model_path) > 0,
          (made.stdout + made.stderr)[-600:])
    if not os.path.isfile(model_path):
        sys.exit(1)

    # Exercise the planner-to-FreeCAD solid-sweep path independently of the J10 FEM fixture.
    bent_test = subprocess.run(
        fc + [os.path.join(HERE, 'test_cradl_cable_geometry.py')],
        capture_output=True, text=True, timeout=300,
    )
    check('FreeCAD routes a cable around a 3D obstruction with true-radius bends',
          bent_test.returncode == 0, (bent_test.stdout + bent_test.stderr)[-2200:])

    edge_access_fields = (
        '    (property "CRADL_ACCESS_INTENT" "external" (at 0 0) (layer "F.Fab") (hide yes))\n'
        '    (property "CRADL_CABLE_EXIT" "right" (at 0 0) (layer "F.Fab") (hide yes))\n'
    )
    edge_plug_fields = (
        edge_access_fields.rstrip() + '\n'
        '    (property "CRADL_MATING_MODEL" "%s" (at 0 0) (layer "F.Fab") (hide yes))\n'
        '    (property "CRADL_MATING_ROLL" "0" (at 0 0) (layer "F.Fab") (hide yes))\n'
    ) % plug_model_path
    access_fields = (
        '    (property "CRADL_ROLE" "connector" (at 0 0) (layer "F.Fab") (hide yes))\n'
        '    (property "CRADL_ACCESS_INTENT" "external" (at 0 0) (layer "F.Fab") (hide yes))\n'
        '    (property "CRADL_CABLE_PROFILE" "usb-c-avpro-20gbps" (at 0 0) (layer "F.Fab") (hide yes))\n'
        '    (property "CRADL_CABLE_EXIT" "right" (at 0 0) (layer "F.Fab") (hide yes))\n'
        '    (property "CRADL_CABLE_CLEARANCE" "0.25" (at 0 0) (layer "F.Fab") (hide yes))\n'
    )
    board = (
        '(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")\n'
        '  (general (thickness 1.6) (legacy_teardrops no))\n'
        '  (paper "A4")\n'
        '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user) '
        '(46 "B.CrtYd" user "B.Courtyard") (47 "F.CrtYd" user "F.Courtyard") '
        '(48 "B.Fab" user) (49 "F.Fab" user))\n'
        '  (setup (pad_to_mask_clearance 0))\n'
        '  (net 0 "")\n'
        '  (gr_rect (start 0 0) (end 60 40) '
        '(stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))\n'
        + mount_hole('H1', 5, 5)
        + mount_hole('H2', 55, 5)
        + connector_fp('J10', 20, 20, model_path, access_fields)
        + connector_fp('J11', 57.5, 10, model_path, edge_access_fields)
        + connector_fp('J12', 57.5, 30, model_path, edge_plug_fields)
        + ')\n'
    )
    board_path = os.path.join(T, 'cable.kicad_pcb')
    with open(board_path, 'w', encoding='utf-8') as stream:
        stream.write(board)
    config_path = os.path.join(T, 'cable.cradl.json')
    with open(config_path, 'w', encoding='utf-8') as stream:
        json.dump({
            'splits': [0.0],
            'skin': True,
            'recess': 'shape',
            'fasten': 'screws',
            'wall': 1.6,
            'back_wall': 1.2,
            'top_wall': 1.2,
            'edge_clear': 0.3,
            # This integration fixture deliberately supplies a structural web. It ties the
            # J10 conformal shell island to the perimeter wall on the far side of the cable
            # gauge: 1.6 mm web width (the configured wall), 0.45 mm nominal gauge clearance.
            # It is test geometry, not an inferred production reinforcement or design load.
            'ribs': [{'piece': 'front', 'from': [24.0, 15.6], 'to': [61.0, 15.6],
                      'width': 1.6, 'z': [0.0, 8.5]}],
            'material': {'catalog': os.path.join(ROOT, 'materials', 'resins.json'), 'name': 'Blu'},
        }, stream)
    out = os.path.join(T, 'out')
    build = subprocess.run(
        [sys.executable, cradl, 'build', board_path, config_path, out],
        capture_output=True, text=True, timeout=1200,
    )
    auto_path = os.path.join(out, 'auto.json')
    report_path = os.path.join(out, 'report.json')
    verify_path = os.path.join(out, 'verify.json')
    auto = json.load(open(auto_path, encoding='utf-8')) if os.path.isfile(auto_path) else {}
    report = json.load(open(report_path, encoding='utf-8')) if os.path.isfile(report_path) else {}
    verify = json.load(open(verify_path, encoding='utf-8')) if os.path.isfile(verify_path) else {}
    verify_blockers = [
        {'id': item.get('id'), 'title': item.get('title'), 'evidence': item.get('evidence')}
        for item in verify.get('checks', []) if item.get('status') == 'blocker'
    ]
    build_detail = json.dumps({
        'returncode': build.returncode,
        'auto_status': auto.get('status'),
        'route_report': report.get('cable_routes'),
        'verification_status': verify.get('status'),
        'verification_blockers': verify_blockers,
        'stdout_tail': build.stdout[-3500:],
        'stderr_tail': build.stderr[-3500:],
    }, sort_keys=True)
    check('automatic build resolves the explicit external connector request and finishes',
          build.returncode == 0 and auto.get('status') == 'built_not_print_ready',
          build_detail)
    if build.returncode:
        sys.exit(1)
    port_frame_check = next((item for item in verify.get('checks', [])
                             if item.get('id') == 'connector_port_frames'), {})
    port_frame_summary = verify.get('connector_port_frames', {})
    check('cradl verify independently validates connector port points and outward-axis frames',
          port_frame_check.get('status') == 'pass'
          and port_frame_summary.get('status') == 'pass'
          and port_frame_summary.get('ports_checked') == 3
          and port_frame_summary.get('points_checked') == 3
          and port_frame_summary.get('axes_checked') == 3,
          str((port_frame_check, port_frame_summary)))
    fem_port_check = next((item for item in verify.get('checks', [])
                           if item.get('id') == 'fem_port_provenance'), {})
    fem_port_summary = verify.get('fem_port_provenance', {})
    check('build with no FEM loads leaves FEM port provenance explicitly unverified',
          not os.path.isfile(os.path.join(out, 'strength.json'))
          and fem_port_check.get('status') == 'unverified'
          and fem_port_summary.get('status') == 'unverified',
          str((fem_port_check, fem_port_summary)))
    fem_tunnel_check = next((item for item in verify.get('checks', [])
                              if item.get('id') == 'fem_tunnel_provenance'), {})
    fem_tunnel_summary = verify.get('fem_tunnel_provenance', {})
    check('build with no application FEM load keeps tunnel provenance unverified',
          not os.path.isfile(os.path.join(out, 'strength.json'))
          and fem_tunnel_check.get('status') == 'unverified'
          and fem_tunnel_summary.get('status') == 'unverified',
          str((fem_tunnel_check, fem_tunnel_summary)))

    # The verifier must validate its own builder input, not just trust the builder's return code.
    frame_probe = os.path.join(T, 'port-frame-verifier-probe.py')
    frame_probe_json = os.path.join(T, 'port-frame-verifier-probe.json')
    with open(frame_probe, 'w', encoding='utf-8') as stream:
        stream.write('''import copy, json, os, sys, Part
sys.path.insert(0, %r)
import cradl_verify
base = json.load(open(%r, encoding='utf-8'))
verify = json.load(open(%r, encoding='utf-8'))
results = {}
results['valid'] = cradl_verify.validate_connector_port_frames(base)
bad = copy.deepcopy(base)
bad['connector_ports'][0]['actual_point_step_mm'][0] += 1.0
results['point_mismatch'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['case_step_translation_mm'] = [1.0, 2.0]
results['bad_translation'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'][0]['actual_outward_axis_step'] = [2.0, 0.0, 0.0]
results['non_unit_axis'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'][0]['actual_outward_axis_step'] = [0.0, 1.0, 0.0]
results['axis_disagrees_with_source'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'][0].pop('actual_outward_axis_step', None)
bad['connector_ports'][0]['axis_coordinate_frame'] = 'assembly_step_axes'
results['wrong_axis_frame_without_axis'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'][0]['coordinate_frame'] = 'assembly_step_mm'
results['wrong_point_frame'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'].append(copy.deepcopy(bad['connector_ports'][0]))
results['duplicate_ref'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'][0].pop('actual_outward_axis_step', None)
bad['connector_ports'][0].pop('axis_coordinate_frame', None)
results['missing_axis'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad['connector_ports'] = []
bad['cable_routes'] = []
bad['mating_envelopes'] = []
results['no_ports'] = cradl_verify.validate_connector_port_frames(bad)
bad = copy.deepcopy(base)
bad.pop('connector_ports', None)
results['legacy_report'] = cradl_verify.validate_connector_port_frames(bad)
strength_good = {
    'loads': [{
        'load': 'cable pull', 'at': {'port': 'J10'}, 'port_ref': 'J10',
        'port_point_cad_mm': base['connector_ports'][0]['actual_point_cad_mm'],
        'port_source_coordinate_frame': 'assembly_step_mm',
        'port_point_step_mm': base['connector_ports'][0]['actual_point_step_mm'],
        'coordinate_frame': 'case_step_mm',
        'port_outward_axis_step': base['connector_ports'][0]['actual_outward_axis_step'],
        'port_outward_axis_frame': 'case_step_axes',
    }],
}
results['fem_valid'] = cradl_verify.validate_strength_port_provenance(strength_good, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0]['port_point_step_mm'][0] += 0.5
results['fem_point_mismatch'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0]['port_ref'] = 'J11'
results['fem_ref_mismatch'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0]['port_outward_axis_step'] = [0.0, 1.0, 0.0]
results['fem_axis_mismatch'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0]['port_source_coordinate_frame'] = 'case_step_mm'
results['fem_source_frame_mismatch'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0]['port_point_cad_mm'][0] += 0.5
results['fem_source_point_mismatch'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0]['port_outward_axis_frame'] = 'assembly_step_axes'
results['fem_axis_frame_mismatch'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
bad_strength = copy.deepcopy(strength_good)
bad_strength['loads'][0].pop('port_outward_axis_step', None)
bad_strength['loads'][0]['port_outward_axis_frame'] = 'assembly_step_axes'
results['fem_axis_frame_without_vector'] = cradl_verify.validate_strength_port_provenance(bad_strength, base)
results['fem_no_strength'] = cradl_verify.validate_strength_port_provenance(None, base)
legacy_strength_report = {key: value for key, value in base.items() if key != 'connector_ports'}
results['fem_legacy_report'] = cradl_verify.validate_strength_port_provenance(
    strength_good, legacy_strength_report)
results['fem_no_port_loads'] = cradl_verify.validate_strength_port_provenance({'loads': []}, base)

# Validate tunnel-region FEM provenance against the real J10 gauge and front piece exported by this build.
route = next((item for item in base.get('cable_routes', [])
              if isinstance(item, dict) and str(item.get('ref')) == 'J10'), None)
if route is None:
    raise RuntimeError('report.json has no cable_routes record with ref J10')
layers = route.get('affected_case_layers')
if not isinstance(layers, list) or not layers:
    raise RuntimeError('J10 cable route has no affected_case_layers entry')
piece_name = base['files'][layers[0]]
piece_shape = Part.read(os.path.join(os.path.dirname(%r), piece_name + '.step'))
results['front_piece_solid_count'] = len(piece_shape.Solids)
pb = piece_shape.BoundBox
piece_bounds = [float(pb.XMin), float(pb.YMin), float(pb.ZMin),
                float(pb.XMax), float(pb.YMax), float(pb.ZMax)]
gauge_bounds = verify['cable_gauge_bounds_case_step_mm']['J10']
margin = 2.5
gx0, gy0, gz0, gx1, gy1, gz1 = [float(v) for v in gauge_bounds]
px0, py0, pz0, px1, py1, pz1 = piece_bounds
analysis = [max(px0, gx0-margin), max(py0, gy0-margin), max(pz0, gz0-margin),
            min(px1, gx1+margin), min(py1, gy1+margin), min(pz1, gz1+margin)]
if route['wall'] == 'right':
    analysis[0], analysis[3] = max(analysis[0], px1-margin), px1
elif route['wall'] == 'left':
    analysis[0], analysis[3] = px0, min(analysis[3], px0+margin)
elif route['wall'] == 'top':
    analysis[1], analysis[4] = max(analysis[1], py1-margin), py1
else:
    analysis[1], analysis[4] = py0, min(analysis[4], py0+margin)
sample = verify['cable_path_wall_thickness']['J10']['pieces'][piece_name]
sampled_ligament = float(sample['minimum_sampled_mm'])
good_edge = min(0.14, sampled_ligament * 0.4)
strength_good['loads'][0].update({
    'piece': piece_name, 'governs': 'wall',
    'tunnel_region': {
        'status': 'sampled_refined', 'ref': 'J10', 'wall': route['wall'],
        'gauge_file': route['gauge_file'], 'gauge_coordinate_frame': 'case_step_mm',
        'gauge_bounds_case_step_mm': list(gauge_bounds),
        'analysis_coordinate_frame': 'case_step_mm',
        'analysis_bounds_case_step_mm': [round(float(v), 6) for v in analysis],
        'piece_mesh_bounds_case_step_mm': [round(float(v), 6) for v in piece_bounds],
        'margin_mm': margin, 'element_count': 240, 'max_von_mises_mpa': 12.0,
        'max_element_edge_mm': good_edge, 'target_element_mm': 0.15,
    },
})
auto_good = {
    'strength': {
        'mesh_convergence': {
            'converged': True, 'tolerance_percent': 10.0,
            'levels': [
                {'loads': {'cable pull [wall]': {'tunnel_stress_mpa': 12.0}}},
                {'loads': {'cable pull [wall]': {'tunnel_stress_mpa': 12.4}}},
                {'loads': {'cable pull [wall]': {'tunnel_stress_mpa': 12.5}}},
            ],
        },
    },
}
samples = verify['cable_path_wall_thickness']
imported_gauges = verify['cable_gauge_bounds_case_step_mm']
results['tunnel_valid'] = cradl_verify.validate_strength_tunnel_provenance(
    strength_good, base, imported_gauges, samples, auto_good)
bad_tunnel = copy.deepcopy(strength_good)
bad_tunnel['loads'][0]['tunnel_region']['gauge_file'] = 'wrong.step'
results['tunnel_wrong_gauge'] = cradl_verify.validate_strength_tunnel_provenance(
    bad_tunnel, base, imported_gauges, samples, auto_good)
bad_tunnel = copy.deepcopy(strength_good)
bad_tunnel['loads'][0]['tunnel_region']['analysis_coordinate_frame'] = 'assembly_step_mm'
results['tunnel_wrong_analysis_frame'] = cradl_verify.validate_strength_tunnel_provenance(
    bad_tunnel, base, imported_gauges, samples, auto_good)
bad_tunnel = copy.deepcopy(strength_good)
bad_tunnel['loads'][0]['tunnel_region']['max_element_edge_mm'] = sampled_ligament * 0.7
results['tunnel_coarse_mesh'] = cradl_verify.validate_strength_tunnel_provenance(
    bad_tunnel, base, imported_gauges, samples, auto_good)
bad_tunnel = copy.deepcopy(strength_good)
bad_tunnel['loads'][0]['tunnel_region']['status'] = 'sampled_unrefined'
results['tunnel_unrefined'] = cradl_verify.validate_strength_tunnel_provenance(
    bad_tunnel, base, imported_gauges, samples, auto_good)
bad_auto = copy.deepcopy(auto_good)
bad_auto['strength']['mesh_convergence']['levels'] = bad_auto['strength']['mesh_convergence']['levels'][:2]
results['tunnel_two_levels'] = cradl_verify.validate_strength_tunnel_provenance(
    strength_good, base, imported_gauges, samples, bad_auto)
results['tunnel_missing_auto'] = cradl_verify.validate_strength_tunnel_provenance(
    strength_good, base, imported_gauges, samples, None)
json.dump(results, open(%r, 'w', encoding='utf-8'), indent=2)
''' % (ROOT, report_path, verify_path, report_path, frame_probe_json))
    frame_probe_run = subprocess.run(fc + [frame_probe], capture_output=True, text=True, timeout=300)
    frame_probe_result = json.load(open(frame_probe_json, encoding='utf-8')) if os.path.isfile(frame_probe_json) else {}
    check('independent port verifier passes complete builder frame data',
          frame_probe_run.returncode == 0 and frame_probe_result.get('valid', {}).get('status') == 'pass',
          (frame_probe_run.stdout + frame_probe_run.stderr)[-600:] + str(frame_probe_result.get('valid')))
    check('test-only web joins the J10 connector island to the perimeter without crossing the cable gauge',
          frame_probe_run.returncode == 0
          and isinstance(frame_probe_result.get('front_piece_solid_count'), int)
          and 0 < frame_probe_result.get('front_piece_solid_count', 99) <= 2,
          str(frame_probe_result.get('front_piece_solid_count')))
    check('tunnel FEM verifier accepts a corridor tied to the exact imported gauge and sampled ligament',
          frame_probe_run.returncode == 0
          and frame_probe_result.get('tunnel_valid', {}).get('status') == 'pass'
          and frame_probe_result.get('tunnel_valid', {}).get('loads_checked') == 1
          and any(str(item).startswith('J10/') for item in frame_probe_result.get('tunnel_valid', {}).get('evidence', [])),
          str(frame_probe_result.get('tunnel_valid')))
    check('tunnel FEM verifier blocks a mismatched gauge identity',
          frame_probe_result.get('tunnel_wrong_gauge', {}).get('status') == 'blocker',
          str(frame_probe_result.get('tunnel_wrong_gauge')))
    check('tunnel FEM verifier blocks an analysis region in the wrong coordinate frame',
          frame_probe_result.get('tunnel_wrong_analysis_frame', {}).get('status') == 'blocker',
          str(frame_probe_result.get('tunnel_wrong_analysis_frame')))
    check('tunnel FEM verifier flags a mesh too coarse relative to the sampled ligament',
          frame_probe_result.get('tunnel_coarse_mesh', {}).get('status') == 'review',
          str(frame_probe_result.get('tunnel_coarse_mesh')))
    check('tunnel FEM verifier does not accept an unrefined corridor mesh',
          frame_probe_result.get('tunnel_unrefined', {}).get('status') == 'unverified',
          str(frame_probe_result.get('tunnel_unrefined')))
    check('tunnel FEM verifier requires a baseline plus two local refinement levels',
          frame_probe_result.get('tunnel_two_levels', {}).get('status') == 'unverified',
          str(frame_probe_result.get('tunnel_two_levels')))
    check('tunnel FEM verifier leaves manual/non-auto FEM without mesh convergence explicitly unverified',
          frame_probe_result.get('tunnel_missing_auto', {}).get('status') == 'unverified',
          str(frame_probe_result.get('tunnel_missing_auto')))
    check('independent port verifier blocks contradictory source/STEP coordinates',
          frame_probe_result.get('point_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('point_mismatch')))
    check('independent port verifier blocks malformed translation vectors',
          frame_probe_result.get('bad_translation', {}).get('status') == 'blocker',
          str(frame_probe_result.get('bad_translation')))
    check('independent port verifier blocks non-unit outward normals',
          frame_probe_result.get('non_unit_axis', {}).get('status') == 'blocker',
          str(frame_probe_result.get('non_unit_axis')))
    check('independent port verifier blocks source/STEP outward-axis disagreement',
          frame_probe_result.get('axis_disagrees_with_source', {}).get('status') == 'blocker',
          str(frame_probe_result.get('axis_disagrees_with_source')))
    check('independent port verifier blocks a wrong axis frame even when the vector is missing',
          frame_probe_result.get('wrong_axis_frame_without_axis', {}).get('status') == 'blocker',
          str(frame_probe_result.get('wrong_axis_frame_without_axis')))
    check('independent port verifier blocks mislabeled final STEP coordinates',
          frame_probe_result.get('wrong_point_frame', {}).get('status') == 'blocker',
          str(frame_probe_result.get('wrong_point_frame')))
    check('independent port verifier blocks duplicate connector references',
          frame_probe_result.get('duplicate_ref', {}).get('status') == 'blocker',
          str(frame_probe_result.get('duplicate_ref')))
    check('independent port verifier keeps missing legacy normals unverified, not green',
          frame_probe_result.get('missing_axis', {}).get('status') == 'unverified',
          str(frame_probe_result.get('missing_axis')))
    check('independent port verifier passes builds with no connector ports',
          frame_probe_result.get('no_ports', {}).get('status') == 'pass',
          str(frame_probe_result.get('no_ports')))
    check('independent port verifier leaves pre-port legacy reports unverified',
          frame_probe_result.get('legacy_report', {}).get('status') == 'unverified',
          str(frame_probe_result.get('legacy_report')))
    check('FEM port provenance passes when strength.json matches the builder port report',
          frame_probe_result.get('fem_valid', {}).get('status') == 'pass'
          and frame_probe_result.get('fem_valid', {}).get('port_loads_checked') == 1,
          str(frame_probe_result.get('fem_valid')))
    check('FEM port provenance blocks a load point that differs from the final STEP port',
          frame_probe_result.get('fem_point_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_point_mismatch')))
    check('FEM port provenance blocks a mismatched connector reference',
          frame_probe_result.get('fem_ref_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_ref_mismatch')))
    check('FEM port provenance blocks a mismatched outward normal',
          frame_probe_result.get('fem_axis_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_axis_mismatch')))
    check('FEM port provenance blocks mislabeled source assembly-STEP coordinates',
          frame_probe_result.get('fem_source_frame_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_source_frame_mismatch')))
    check('FEM port provenance blocks source-point disagreement',
          frame_probe_result.get('fem_source_point_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_source_point_mismatch')))
    check('FEM port provenance blocks mislabeled outward-axis frame',
          frame_probe_result.get('fem_axis_frame_mismatch', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_axis_frame_mismatch')))
    check('FEM port provenance blocks an incorrect outward-axis frame even without a vector',
          frame_probe_result.get('fem_axis_frame_without_vector', {}).get('status') == 'blocker',
          str(frame_probe_result.get('fem_axis_frame_without_vector')))
    check('FEM port provenance remains unverified when strength.json is absent',
          frame_probe_result.get('fem_no_strength', {}).get('status') == 'unverified',
          str(frame_probe_result.get('fem_no_strength')))
    check('legacy FEM port results without canonical builder ports remain unverified, not blocked',
          frame_probe_result.get('fem_legacy_report', {}).get('status') == 'unverified',
          str(frame_probe_result.get('fem_legacy_report')))
    check('FEM provenance passes when no port-targeted loads were requested',
          frame_probe_result.get('fem_no_port_loads', {}).get('status') == 'pass',
          str(frame_probe_result.get('fem_no_port_loads')))
    connector_ports = {item.get('ref'): item for item in report.get('connector_ports', [])}
    j10_route_for_port = next((item for item in report.get('cable_routes', []) if item.get('ref') == 'J10'), {})
    check('builder records the exact cable exit and mating face independently of plug-gauge status',
          connector_ports.get('J10', {}).get('kind') == 'cable_exit'
          and connector_ports.get('J11', {}).get('kind') == 'mating_face'
          and connector_ports.get('J12', {}).get('kind') == 'mating_face'
          and connector_ports.get('J10', {}).get('actual_point_cad_mm') == j10_route_for_port.get('actual_exit_cad_mm')
          and connector_ports.get('J11', {}).get('actual_point_cad_mm') is not None
          and connector_ports.get('J12', {}).get('actual_point_cad_mm') is not None
          and all(item.get('source_coordinate_frame') == 'assembly_step_mm'
                  and item.get('coordinate_frame') == 'case_step_mm'
                  and item.get('translation_from_frame') == 'assembly_step_mm'
                  and item.get('axis_coordinate_frame') == 'case_step_axes'
                  and item.get('actual_outward_axis_step') == [1.0, 0.0, 0.0]
                  and len(item.get('actual_point_step_mm', [])) == 3
                  for item in connector_ports.values())
          and report.get('case_step_translation_mm') is not None
          and report.get('case_step_translation_from') == 'assembly_step_mm'
          and report.get('case_step_translation_to') == 'case_step_mm'
          and all(all(abs(item['actual_point_step_mm'][axis] -
                              (item['actual_point_cad_mm'][axis] + report['case_step_translation_mm'][axis])) < 0.001
                      for axis in range(3)) for item in connector_ports.values()),
          str(connector_ports))
    opening_spans = {item.get('ref'): item for item in report.get('opening_spans', [])}
    direct_opening = opening_spans.get('J11', {})
    gauged_opening = opening_spans.get('J12', {})
    check('near-wall connector is handled as a selected-side mating aperture, not a cable tunnel',
          direct_opening.get('wall') == 'right'
          and direct_opening.get('how') == 'shaped'
          and not any(route.get('ref') == 'J11' for route in report.get('cable_routes', [])),
          str(direct_opening))
    check('direct mating port is resolved even when no plug STEP insertion gauge was supplied',
          gauged_opening.get('wall') == 'right'
          and connector_ports.get('J11', {}).get('kind') == 'mating_face'
          and connector_ports.get('J11', {}).get('plug_insertion_gauge') == 'not supplied',
          str((gauged_opening, connector_ports.get('J11'))))
    mating = next((item for item in report.get('mating_envelopes', []) if item.get('ref') == 'J12'), {})
    mating_check = next((item for item in verify.get('checks', []) if item.get('id') == 'connector_mating:J12'), {})
    mating_gauge_path = os.path.join(out, mating.get('gauge_file') or '')
    check('an asymmetric plug STEP envelope uses its centred mating datum and clears the finished case solids',
          mating.get('status') == 'built' and mating.get('case_clearance_check') == 'passed'
          and mating.get('gauge_exported') is True and os.path.isfile(mating_gauge_path)
          and mating_check.get('status') == 'pass'
          and 'local X=0 mating plane' in mating.get('datum_convention', ''),
          str((mating, mating_check)))
    routes = report.get('cable_routes', [])
    route = routes[0] if routes else {}
    check('FreeCAD resolves the real STEP mating face and builds one route to the right wall',
          len(routes) == 1 and route.get('ref') == 'J10'
          and route.get('status') == 'built' and route.get('wall') == 'right'
          and bool(route.get('actual_model'))
          and route.get('actual_exit_cad_mm') is not None
          and abs(route.get('actual_exit_cad_mm', [0, 0, 0])[0] - 23.15) < 0.1,
          str(route))
    check('builder records the exported gauge bounds in the final case STEP frame',
          route.get('gauge_coordinate_frame') == 'case_step_mm'
          and route.get('gauge_bounds_source') == 'translated solid cable gauge used for exported STEP'
          and isinstance(route.get('gauge_bounds_case_step_mm'), list)
          and len(route['gauge_bounds_case_step_mm']) == 6
          and all(isinstance(value, (int, float)) for value in route['gauge_bounds_case_step_mm']),
          str({key: route.get(key) for key in ('gauge_coordinate_frame', 'gauge_bounds_case_step_mm', 'gauge_bounds_source')}))
    check('cable envelope is collision-free against assembly and protected case features',
          route.get('assembly_collision_free') is True
          and route.get('assembly_collisions') == []
          and route.get('structural_collision_check') == 'passed',
          str((route.get('assembly_collisions'), route.get('structural_collision_check'))))
    gauge_name = route.get('gauge_file')
    gauge_path = os.path.join(out, gauge_name or '')
    check('solid cable gauge is exported and traverses beyond the case outer wall',
          route.get('gauge_exported') is True and os.path.isfile(gauge_path)
          and os.path.getsize(gauge_path) > 0
          and route.get('points', [[0, 0], [0, 0]])[-1][0] >
              60.05 + 0.3 + 1.6 + route.get('swept_radius_mm', 0) + 0.5,
          str((gauge_name, route.get('points', [])[-2:] if route.get('points') else [])))
    cable_check = next((c for c in verify.get('checks', []) if c.get('id') == 'cable_passage:J10'), {})
    check('post-export verifier proves the gauge clears both conformal case STEP pieces',
          verify.get('geometry_integrity_passed') is True
          and verify.get('counts', {}).get('blockers') == 0
          and cable_check.get('status') == 'pass',
          str(cable_check))
    wall_screen = verify.get('wall_thickness', {})
    check('plug/cable route build records sampled local wall thickness on both conformal skins',
          set(wall_screen) == {'back', 'front'}
          and all(item.get('resolved_samples', 0) > 0 and item.get('minimum_sampled_mm', 0) > 0
                  and item.get('guaranteed_global_minimum') is False
                  for item in wall_screen.values()),
          str(wall_screen))
    route_wall_screen = verify.get('cable_path_wall_thickness', {}).get('J10', {})
    route_wall_pieces = route_wall_screen.get('pieces', {})
    check('cable egress gets a finer all-surface sample in its intersected case piece and reports the back piece as outside the corridor',
          route_wall_screen.get('status') == 'sampled'
          and set(route_wall_pieces) == {'back', 'front'}
          and route_wall_pieces['back'].get('status') == 'no_surface_in_region'
          and route_wall_pieces['back'].get('candidate_facets') == 0
          and route_wall_pieces['front'].get('resolved_samples', 0) > 0
          and route_wall_pieces['front'].get('minimum_sampled_mm', 0) > 0
          and route_wall_pieces['front'].get('guaranteed_global_minimum') is False
          and route_wall_pieces['front'].get('deflection_mm') == 0.3,
          str(route_wall_screen))
    exit_wall_screen = verify.get('cable_exit_wall_thickness', {}).get('J10', {})
    exit_wall_front = exit_wall_screen.get('pieces', {}).get('front', {})
    route_surface_min = route_wall_pieces.get('front', {}).get('minimum_sampled_mm')
    exit_wall_min = exit_wall_front.get('minimum_sampled_mm')
    check('selected right exit wall recovers the configured 1.6 mm sidewall separately from the sub-mm tunnel-edge sample',
          exit_wall_screen.get('status') == 'sampled'
          and exit_wall_screen.get('wall') == 'right'
          and exit_wall_front.get('status') == 'sampled'
          and exit_wall_front.get('normal_axis') == [1.0, 0.0, 0.0]
          and exit_wall_front.get('resolved_samples', 0) > 0
          and exit_wall_front.get('guaranteed_global_minimum') is False
          and isinstance(exit_wall_min, (int, float))
          and abs(exit_wall_min - 1.6) < 0.15
          and isinstance(route_surface_min, (int, float))
          and route_surface_min < 0.5
          and route_surface_min < exit_wall_min,
          str({'tunnel_edge_sample_mm': route_surface_min, 'sidewall_sample_mm': exit_wall_min,
               'report': exit_wall_screen}))

    probe = os.path.join(T, 'probe_cable.py')
    with open(probe, 'w', encoding='utf-8') as stream:
        stream.write('''import json, os, importlib.util, Part, FreeCAD as App
out = %r
cradl_verify_path = os.path.join(%r, 'cradl_verify.py')
spec = importlib.util.spec_from_file_location('cradl_verify', cradl_verify_path)
cradl_verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cradl_verify)
front = Part.read(out + "/front.step")
gauge = Part.read(out + "/cable-route-J10.step")
mating = Part.read(out + "/mating-gauge-J12.step")
gb = gauge.BoundBox
gauge_bounds = [gb.XMin, gb.YMin, gb.ZMin, gb.XMax, gb.YMax, gb.ZMax]
# Model frame is x=X, y=-Y, z=0 at the front board face. The tunnel should be
# air in the right wall and material immediately beside the cable envelope.
result = {
    "gauge_valid": gauge.isValid() and bool(gauge.Solids),
    "gauge_bounds_case_step_mm": [round(float(v), 4) for v in gauge_bounds],
    "mating_gauge_valid": mating.isValid() and bool(mating.Solids),
    "wall_center_is_open": not front.isInside(App.Vector(front.BoundBox.XMax - 0.75, gauge.BoundBox.Center.y, gauge.BoundBox.Center.z), 0.01, True),
    "wall_beside_is_solid": front.isInside(App.Vector(front.BoundBox.XMax - 0.75, gauge.BoundBox.Center.y - 4.0, gauge.BoundBox.Center.z), 0.01, True),
    "mating_aperture_is_open": not front.isInside(App.Vector(front.BoundBox.XMax - 0.75, -10.0, 5.0), 0.01, True),
    "mating_aperture_wall_is_retained": front.isInside(App.Vector(front.BoundBox.XMax - 0.75, -14.0, 5.0), 0.01, True),
}
# A curved annular wall is a controlled reference for the normal-ray thickness sampler.
outer = Part.makeCylinder(10.0, 6.0, App.Vector(0, 0, 0), App.Vector(0, 0, 1))
inner = Part.makeCylinder(9.7, 6.0, App.Vector(0, 0, 0), App.Vector(0, 0, 1))
curved_wall = outer.cut(inner)
curved_sample = cradl_verify.sampled_wall_thickness(
    curved_wall, max_samples=256, deflection_mm=0.1,
    region_box=[8.5, -1.5, 0.2, 10.2, 1.5, 5.8],
    normal_axis=[1.0, 0.0, 0.0], normal_alignment_threshold=0.70)
result['curved_wall_sample'] = curved_sample
json.dump(result, open(out + "/probe-cable.json", "w"))
''' % (out, ROOT))
    probed = subprocess.run(fc + [probe], capture_output=True, text=True, timeout=300)
    probe_result_path = os.path.join(out, 'probe-cable.json')
    probe_result = json.load(open(probe_result_path, encoding='utf-8')) if os.path.isfile(probe_result_path) else {}
    check('STEP probe finds the cable hole through the side wall without removing adjacent wall material',
          probed.returncode == 0 and probe_result.get('gauge_valid') is True
          and isinstance(route.get('gauge_bounds_case_step_mm'), list)
          and len(route.get('gauge_bounds_case_step_mm')) == 6
          and max(abs(probe_result.get('gauge_bounds_case_step_mm', [0] * 6)[i] -
                      route['gauge_bounds_case_step_mm'][i]) for i in range(6)) <= 0.03
          and probe_result.get('wall_center_is_open') is True
          and probe_result.get('wall_beside_is_solid') is True,
          (probed.stdout + probed.stderr)[-800:] + str(probe_result))
    check('STEP probe confirms the direct mating aperture while retaining adjacent case wall',
          probed.returncode == 0 and probe_result.get('mating_aperture_is_open') is True
          and probe_result.get('mating_aperture_wall_is_retained') is True,
          str(probe_result))
    check('exported physical plug gauge is a valid STEP solid',
          probed.returncode == 0 and probe_result.get('mating_gauge_valid') is True,
          str(probe_result))
    curved_sample = probe_result.get('curved_wall_sample', {})
    check('normal-ray sampler resolves a curved 0.3 mm annular wall',
          probed.returncode == 0 and curved_sample.get('status') == 'sampled'
          and curved_sample.get('resolved_samples', 0) > 0
          and curved_sample.get('minimum_sampled_mm') is not None
          and abs(curved_sample.get('minimum_sampled_mm', 0.0) - 0.3) < 0.12
          and curved_sample.get('guaranteed_global_minimum') is False,
          str(curved_sample))
    # Test-only FEM cable-pull loads verify the numerical pipeline; 1 N is not an application/design force.
    fem_python = cli.find_fem_python()
    if not fem_python:
        check('FEM tunnel solve is unavailable in this environment', False,
              'CI must provide CRADL_FEM_PYTHON with gmsh and scikit-fem.')
    else:
        import shutil
        import cradl_auto as ca
        fem_out = os.path.join(T, 'fem-out')
        shutil.copytree(out, fem_out)
        fem_config = json.load(open(config_path, encoding='utf-8'))
        j10_route = next(item for item in report['cable_routes'] if item.get('ref') == 'J10')
        fem_piece = report['files'][j10_route['affected_case_layers'][0]]
        # Use the production 2.5 mm corridor context; the solver's meshing halo is separate from
        # the narrower physical stress/ligament measurement region.
        fem_config['tunnel_refine_margin_mm'] = 2.5
        fem_config['loads'] = [{
            'name': 'test-only 1 N cable-pull solver probe',
            'piece': fem_piece, 'governs': 'wall',
            'at': {'port': 'J10'},
            'push': '-x',
            'force_direction': [1.0, 0.0, 0.0],
            'force': 1.0, 'radius': 2.5, 'limit': 0.25,
        }]
        fem_config_path = os.path.join(T, 'cable-fem-test-only.cradl.json')
        with open(fem_config_path, 'w', encoding='utf-8') as stream:
            json.dump(fem_config, stream, indent=2)
        commit_sha = os.environ.get('GITHUB_SHA') or 'local'
        run_id = os.environ.get('GITHUB_RUN_ID') or ''
        attempt = int(os.environ.get('GITHUB_RUN_ATTEMPT', '1'))
        # Keep the short-lived Actions credentials out of solver/runtime child processes.
        fem_solver_env = dict(os.environ)
        for credential in ('GITHUB_TOKEN', 'ACTIONS_RUNTIME_TOKEN', 'ACTIONS_RESULTS_URL'):
            fem_solver_env.pop(credential, None)
        runtime_signature = fem_checkpoints.runtime_signature(fem_python, env=fem_solver_env)
        artifact_modules = os.environ.get('CRADL_ACTIONS_ARTIFACT_NODE_MODULES')
        artifact_script = os.path.join(ROOT, 'tools', 'cradl_fem_artifacts.cjs')
        node = shutil.which('node')
        input_inventory = fem_checkpoints.input_inventory(
            fem_out, fem_config_path,
            {
                'test/test_cradl_cable_route.py': __file__,
                'cradl_fem_memory.py': os.path.join(ROOT, 'cradl_fem_memory.py'),
                'cradl_strength.py': os.path.join(ROOT, 'cradl_strength.py'),
                'cradl_fem_iterate.py': os.path.join(ROOT, 'cradl_fem_iterate.py'),
                'cradl_auto.py': os.path.join(ROOT, 'cradl_auto.py'),
                'cradl_verify.py': os.path.join(ROOT, 'cradl_verify.py'),
                'test/fem_checkpoints.py': os.path.join(ROOT, 'test', 'fem_checkpoints.py'),
                'tools/cradl_fem_artifacts.cjs': artifact_script,
            },
            commit_sha, runtime_signature)
        input_fingerprint = input_inventory['fingerprint']
        artifact_enabled = bool(
            run_id and os.environ.get('GITHUB_REPOSITORY')
            and os.environ.get('GITHUB_TOKEN') and artifact_modules
            and os.path.isdir(artifact_modules) and node and os.path.isfile(artifact_script))
        if os.environ.get('GITHUB_ACTIONS') == 'true' and not artifact_enabled:
            raise RuntimeError('GitHub Actions FEM checkpoint client is not configured.')

        print('FEM input inventory: %d files; aggregate fingerprint %s.' %
              (input_inventory['input_count'], input_fingerprint), flush=True)
        if artifact_enabled:
            inventory_dir = os.path.join(T, 'fem-input-inventory')
            os.makedirs(inventory_dir, exist_ok=True)
            inventory_payload = dict(input_inventory)
            inventory_payload.update({'run_id': str(run_id), 'attempt': attempt})
            inventory_path = os.path.join(inventory_dir, 'input-inventory.json')
            temporary_inventory_path = inventory_path + '.tmp'
            with open(temporary_inventory_path, 'w', encoding='utf-8') as stream:
                json.dump(inventory_payload, stream, indent=2, sort_keys=True)
                stream.write('\\n')
            os.replace(temporary_inventory_path, inventory_path)
            inventory_artifact = (
                'cradl-fem-input-inventory-v1-%s-attempt-%d' % (commit_sha, attempt))
            try:
                uploaded = subprocess.run(
                    [node, artifact_script, 'upload', inventory_artifact,
                     inventory_dir, 'input-inventory.json'],
                    capture_output=True, text=True, timeout=300)
                if uploaded.returncode:
                    print('FEM input inventory artifact upload failed; continuing with strict '
                          'checkpoint identity: %s %s' %
                          (uploaded.stdout[-800:], uploaded.stderr[-800:]), flush=True)
                else:
                    print('FEM input inventory artifact uploaded as %s.' %
                          inventory_artifact, flush=True)
            except subprocess.SubprocessError as error:
                print('FEM input inventory artifact upload failed; continuing with strict '
                      'checkpoint identity: %s' % error, flush=True)

        def restore_fem_checkpoint(level, profile):
            if not artifact_enabled:
                return None
            prefix = 'cradl-fem-checkpoint-v1-%s-level-%d-attempt-' % (commit_sha, level)
            download_dir = os.path.join(T, 'fem-checkpoint-download-%d' % level)
            if os.path.isdir(download_dir):
                shutil.rmtree(download_dir)
            os.makedirs(download_dir)
            downloaded = subprocess.run(
                [node, artifact_script, 'download', prefix, str(attempt), download_dir],
                capture_output=True, text=True, timeout=240)
            if downloaded.returncode == 3:
                print('FEM level %d has no checkpoint from an earlier workflow attempt.' %
                      level, flush=True)
                return None
            if downloaded.returncode:
                print('FEM level %d checkpoint lookup failed; recomputing this level: %s %s' %
                      (level, downloaded.stdout[-800:], downloaded.stderr[-800:]), flush=True)
                return None
            expected = {
                'commit_sha': commit_sha,
                'run_id': str(run_id),
                'level': level,
                'profile': profile,
                'input_fingerprint': input_fingerprint,
            }
            try:
                report_path, report = fem_checkpoints.load_checkpoint(download_dir, expected)
                print('FEM level %d resumed from a validated prior-attempt checkpoint.' %
                      level, flush=True)
                return report_path, report
            except (OSError, ValueError, TypeError, KeyError) as error:
                print('FEM level %d checkpoint rejected (%s); recomputing this level.' %
                      (level, error), flush=True)
                return None

        def upload_fem_checkpoint(level, profile, report_path):
            if not artifact_enabled:
                return
            stage_dir = os.path.join(T, 'fem-checkpoint-upload-%d' % level)
            os.makedirs(stage_dir, exist_ok=True)
            strength_name = 'strength.level-%d.json' % level
            shutil.copy2(report_path, os.path.join(stage_dir, strength_name))
            manifest = fem_checkpoints.make_manifest(
                os.path.join(stage_dir, strength_name), level, commit_sha,
                str(run_id), profile, input_fingerprint)
            manifest_path = os.path.join(stage_dir, 'checkpoint.json')
            temporary_manifest = manifest_path + '.tmp'
            with open(temporary_manifest, 'w', encoding='utf-8') as stream:
                json.dump(manifest, stream, indent=2, sort_keys=True)
                stream.write('\n')
            os.replace(temporary_manifest, manifest_path)
            artifact_name = (
                'cradl-fem-checkpoint-v1-%s-level-%d-attempt-%d'
                % (commit_sha, level, attempt))
            uploaded = subprocess.run(
                [node, artifact_script, 'upload', artifact_name, stage_dir,
                 'checkpoint.json', strength_name],
                capture_output=True, text=True, timeout=600)
            if uploaded.returncode:
                raise RuntimeError(
                    'FEM level %d checkpoint upload failed: %s %s'
                    % (level, uploaded.stdout[-1200:], uploaded.stderr[-1200:]))
            print('FEM level %d checkpoint uploaded as %s.' %
                  (level, artifact_name), flush=True)

        def iterate_checkpoint_identity(level, profile):
            return {
                'commit_sha': commit_sha,
                'run_id': str(run_id),
                'level': level,
                'profile': profile,
                'input_fingerprint': input_fingerprint,
                'runtime_signature': runtime_signature,
            }

        def restore_fem_iterate_checkpoint(level, profile):
            if not artifact_enabled:
                return None
            prefix = 'cradl-fem-iterate-v1-%s-level-%d-attempt-' % (commit_sha, level)
            download_dir = os.path.join(T, 'fem-iterate-restore-%d' % level)
            if os.path.isdir(download_dir):
                shutil.rmtree(download_dir)
            os.makedirs(download_dir)
            downloaded = subprocess.run(
                [node, artifact_script, 'download-iterate', prefix, str(attempt), download_dir],
                capture_output=True, text=True, timeout=240)
            if downloaded.returncode == 3:
                print('FEM level %d has no earlier-attempt LGMRES iterate snapshot.' %
                      level, flush=True)
                return None
            if downloaded.returncode:
                print('FEM level %d iterate lookup failed; restarting this level: %s %s' %
                      (level, downloaded.stdout[-800:], downloaded.stderr[-800:]), flush=True)
                return None
            try:
                manifest = cradl_fem_iterate.validate_checkpoint(
                    download_dir, expected=iterate_checkpoint_identity(level, profile),
                    attempt_before=attempt)
                print('FEM level %d found prior-attempt LGMRES snapshot at outer cycle %d '
                      '(attempt %d).' %
                      (level, manifest['completed_outer_cycles'], manifest['attempt']), flush=True)
                return download_dir, manifest
            except (OSError, ValueError, TypeError, KeyError) as error:
                print('FEM level %d iterate snapshot rejected (%s); restarting from zero.' %
                      (level, error), flush=True)
                return None

        def start_iterate_checkpoint_uploader(level, checkpoint_dir, metadata):
            if not artifact_enabled:
                return None
            stopped = threading.Event()
            state = {'uploaded_cycle': 0, 'upload_number': 0}

            def upload_latest():
                manifest_path = os.path.join(checkpoint_dir, cradl_fem_iterate.MANIFEST_FILE)
                if not os.path.isfile(manifest_path):
                    return
                stage_dir = os.path.join(T, 'fem-iterate-upload-%d' % level)
                if os.path.isdir(stage_dir):
                    shutil.rmtree(stage_dir)
                os.makedirs(stage_dir)
                # Copy the atomically replaced manifest first. Its immutable payload name
                # makes the two-file staging pair consistent even if the child advances.
                staged_manifest_path = os.path.join(stage_dir, 'checkpoint.json')
                shutil.copy2(manifest_path, staged_manifest_path)
                with open(staged_manifest_path, encoding='utf-8') as stream:
                    manifest_hint = json.load(stream)
                cycle_hint = manifest_hint.get('completed_outer_cycles')
                payload_name = manifest_hint.get('checkpoint_file')
                if (isinstance(cycle_hint, bool) or not isinstance(cycle_hint, int)
                        or not isinstance(payload_name, str)
                        or not cradl_fem_iterate.PAYLOAD_PATTERN.fullmatch(payload_name)):
                    raise ValueError('FEM iterate snapshot manifest has an invalid cycle or payload')
                if cycle_hint <= state['uploaded_cycle']:
                    shutil.rmtree(stage_dir, ignore_errors=True)
                    return
                shutil.copy2(
                    os.path.join(checkpoint_dir, payload_name),
                    os.path.join(stage_dir, payload_name))
                manifest = cradl_fem_iterate.validate_checkpoint(
                    stage_dir, expected=metadata)
                cycle = manifest['completed_outer_cycles']
                state['upload_number'] += 1
                artifact_name = (
                    'cradl-fem-iterate-v1-%s-level-%d-attempt-%d-cycle-%06d-upload-%03d'
                    % (commit_sha, level, attempt, cycle, state['upload_number']))
                uploaded = subprocess.run(
                    [node, artifact_script, 'upload', artifact_name, stage_dir,
                     'checkpoint.json', manifest['checkpoint_file']],
                    capture_output=True, text=True, timeout=300)
                if uploaded.returncode:
                    raise RuntimeError(
                        'FEM iterate artifact upload failed: %s %s' %
                        (uploaded.stdout[-1000:], uploaded.stderr[-1000:]))
                state['uploaded_cycle'] = cycle
                print('FEM level %d LGMRES iterate artifact uploaded: outer cycle %d, %s.' %
                      (level, cycle, artifact_name), flush=True)
                shutil.rmtree(stage_dir, ignore_errors=True)

            def worker():
                while not stopped.is_set():
                    try:
                        upload_latest()
                    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
                        print('FEM level %d LGMRES snapshot upload will retry: %s' %
                              (level, error), flush=True)
                    stopped.wait(5.0)
                # Flush a snapshot that may have appeared just before the solver timeout.
                try:
                    upload_latest()
                except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
                    print('FEM level %d final LGMRES snapshot upload failed: %s' %
                          (level, error), flush=True)

            thread = threading.Thread(
                target=worker, name='cradl-fem-iterate-upload-%d' % level, daemon=True)
            thread.start()
            return {'stop': stopped, 'thread': thread, 'state': state}

        def stop_iterate_checkpoint_uploader(uploader):
            if uploader is None:
                return
            uploader['stop'].set()
            uploader['thread'].join(timeout=620)
            if uploader['thread'].is_alive():
                print('FEM LGMRES snapshot upload thread did not finish within 620 seconds.',
                      flush=True)

        fem_levels = []
        fem_level_details = []
        fem_failed = None
        for level in range(3):
            profile = fem_checkpoints.level_profile(level)
            global_size = profile['global_size_mm']
            patch_size = profile['patch_size_mm']
            tunnel_size = profile['tunnel_size_mm']
            strength_path = os.path.join(fem_out, 'strength.json')
            restored = restore_fem_checkpoint(level, profile)
            if restored:
                restored_path, _ = restored
                shutil.copy2(restored_path, strength_path)
            else:
                try:
                    os.remove(strength_path)
                except FileNotFoundError:
                    pass
                args = [
                    fem_python, '-u', os.path.join(ROOT, 'cradl_strength.py'),
                    fem_config_path, fem_out, '--resin', 'Blu',
                    '--size', str(global_size), '--fine', str(patch_size),
                    '--tunnel-fine', str(tunnel_size),
                ]
                print('FEM level %d starting: global %.4f mm, patch %.4f mm, tunnel %.4f mm; '
                      'solver subprocess output follows live.' %
                      (level, global_size, patch_size, tunnel_size), flush=True)
                iterate_checkpoint_dir = os.path.join(T, 'fem-iterate-level-%d' % level)
                os.makedirs(iterate_checkpoint_dir, exist_ok=True)
                iterate_metadata = dict(
                    iterate_checkpoint_identity(level, profile),
                    attempt=attempt,
                )
                iterate_restore = restore_fem_iterate_checkpoint(level, profile)
                solver_env = dict(fem_solver_env)
                solver_env['CRADL_FEM_ITERATE_CHECKPOINT_DIR'] = iterate_checkpoint_dir
                solver_env['CRADL_FEM_ITERATE_CHECKPOINT_METADATA'] = json.dumps(
                    iterate_metadata, sort_keys=True)
                if iterate_restore:
                    solver_env['CRADL_FEM_ITERATE_RESTORE_DIR'] = iterate_restore[0]
                uploader = start_iterate_checkpoint_uploader(
                    level, iterate_checkpoint_dir, iterate_metadata)
                memory_before = report_action_cgroup_memory('before level %d solver' % level)
                try:
                    # Parent process exports atomic callback snapshots during the solve.
                    solved = subprocess.run(args, timeout=900, env=solver_env)
                except subprocess.TimeoutExpired:
                    uploaded_cycle = uploader['state']['uploaded_cycle'] if uploader else 0
                    fem_failed = {
                        'level': level, 'timeout_seconds': 900, 'timed_out': True,
                        'output': 'solver output was streamed to the live Actions log',
                        'iterate_snapshots_uploaded': uploaded_cycle,
                    }
                    print('FEM level %d timed out after 900 seconds; last uploaded LGMRES '
                          'snapshot reached outer cycle %d.' % (level, uploaded_cycle), flush=True)
                    break
                finally:
                    stop_iterate_checkpoint_uploader(uploader)
                    if (fem_failed is not None and fem_failed.get('level') == level
                            and fem_failed.get('timed_out') and uploader is not None):
                        fem_failed['iterate_snapshots_uploaded'] = (
                            uploader['state']['uploaded_cycle'])
                    report_action_cgroup_memory('after level %d solver' % level, memory_before)
                if solved.returncode or not os.path.isfile(strength_path):
                    fem_failed = {
                        'level': level, 'returncode': solved.returncode,
                        'output': 'solver output was streamed to the live Actions log',
                        'strength_report_written': os.path.isfile(strength_path),
                    }
                    print('FEM level %d failed with exit code %s.' %
                          (level, solved.returncode), flush=True)
                    break
            try:
                strength_report = json.load(open(strength_path, encoding='utf-8'))
                fem_checkpoints.validate_strength_report(strength_report, level)
                metrics = ca.strength_mesh_metrics(strength_report)
            except (OSError, ValueError, KeyError, TypeError) as ex:
                fem_failed = {'level': level, 'metrics_error': str(ex)}
                break
            load_result = next((item for item in strength_report.get('loads', [])
                                if item.get('load') == 'test-only 1 N cable-pull solver probe'), {})
            tunnel_result = load_result.get('tunnel_region', {})
            fem_levels.append({'loads': metrics})
            fem_level_details.append({
                'level': level, 'global_size_mm': global_size,
                'patch_size_mm': patch_size, 'tunnel_size_mm': tunnel_size,
                'metrics': metrics, 'tunnel_region': tunnel_result,
            })
            print('FEM level %d %s: tunnel target %.6f mm, realized max edge %s mm, '
                  'mesh-field VIn %s mm, corridor tets %s.' % (
                      level, 'resumed' if restored else 'complete', tunnel_size,
                      tunnel_result.get('max_element_edge_mm'),
                      tunnel_result.get('mesh_field_vin_mm'), tunnel_result.get('element_count')),
                  flush=True)
            level_report_path = os.path.join(fem_out, 'strength.level-%d.json' % level)
            shutil.copy2(strength_path, level_report_path)
            if not restored:
                try:
                    upload_fem_checkpoint(level, profile, level_report_path)
                except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                    fem_failed = {'level': level, 'checkpoint_upload_error': str(error)}
                    break
        if fem_failed is not None:
            check('test-only 1 N cable-pull FEM solve completes at all three mesh levels',
                  False, json.dumps(fem_failed, sort_keys=True)[-2500:])
        else:
            print('All three FEM mesh levels completed; checking the unchanged convergence gates.',
                  flush=True)
            comparisons = [
                ca.compare_mesh_metrics(fem_levels[index - 1]['loads'],
                                        fem_levels[index]['loads'], 10.0)
                for index in range(1, len(fem_levels))
            ]
            mesh_converged = bool(comparisons) and all(item.get('converged') for item in comparisons)
            max_edges = [item['tunnel_region'].get('max_element_edge_mm') for item in fem_level_details]
            local_counts = [item['tunnel_region'].get('element_count') for item in fem_level_details]
            check('test-only cable-port FEM output contains locally refined corridor metrics at all three levels',
                  len(fem_levels) == 3
                  and all(item['tunnel_region'].get('status') == 'sampled_refined'
                          and item['tunnel_region'].get('ref') == 'J10'
                          and item['tunnel_region'].get('element_count', 0) > 0
                          and isinstance(item['tunnel_region'].get('max_von_mises_mpa'), (int, float))
                          and isinstance(item['tunnel_region'].get('max_element_edge_mm'), (int, float))
                          for item in fem_level_details),
                  json.dumps(fem_level_details, sort_keys=True)[-3000:])
            check('local Gmsh corridor actually gets finer with each refinement level',
                  len(max_edges) == 3 and max_edges[0] > max_edges[1] > max_edges[2]
                  and local_counts[0] < local_counts[1] < local_counts[2],
                  str({'max_edge_mm': max_edges, 'element_count': local_counts}))
            check('global and tunnel-corridor FEM metrics converge within the 10 percent mesh tolerance',
                  mesh_converged,
                  json.dumps(comparisons, sort_keys=True)[-2400:])
            # A fully restored run has no live solver output; expose the finest validated level
            # under the conventional name consumed by cradl_verify.py.
            shutil.copy2(os.path.join(fem_out, 'strength.level-2.json'),
                         os.path.join(fem_out, 'strength.json'))
            auto_test_report = {
                'status': 'built_needs_strength_review',
                'strength': {
                    'status': 'stable',
                    'mesh_convergence': {
                        'status': 'converged' if mesh_converged else 'not_converged',
                        'converged': mesh_converged,
                        'tolerance_percent': 10.0,
                        'levels': fem_levels,
                        'comparisons': comparisons,
                    },
                },
            }
            with open(os.path.join(fem_out, 'auto.json'), 'w', encoding='utf-8') as stream:
                json.dump(auto_test_report, stream, indent=2)
            fem_verify_env = dict(os.environ, CRADL_OUT=fem_out, CRADL_CONFIG=fem_config_path)
            fem_verify_run = subprocess.run(
                fc + [os.path.join(ROOT, 'cradl_verify.py')],
                env=fem_verify_env, capture_output=True, text=True, timeout=600)
            fem_verify_path = os.path.join(fem_out, 'verify.json')
            fem_verify = json.load(open(fem_verify_path, encoding='utf-8')) if os.path.isfile(fem_verify_path) else {}
            tunnel_provenance = fem_verify.get('fem_tunnel_provenance', {})
            cable_samples = fem_verify.get('cable_path_wall_thickness', {}).get('J10', {})
            skin_sample = cable_samples.get('pieces', {}).get(fem_piece, {})
            check('real FEM verifier samples a positive tunnel-edge ligament on the affected case skin',
                  cable_samples.get('status') == 'sampled'
                  and skin_sample.get('status') == 'sampled'
                  and isinstance(skin_sample.get('minimum_sampled_mm'), (int, float))
                  and skin_sample.get('minimum_sampled_mm') > 0
                  and skin_sample.get('resolved_samples', 0) > 0,
                  json.dumps({'route_sample': cable_samples, 'skin_sample': skin_sample}, sort_keys=True)[-1800:])
            final_edge = max_edges[-1] if len(max_edges) == 3 else None
            sampled_ligament = skin_sample.get('minimum_sampled_mm')
            check('finest tunnel tetrahedra are no larger than half the measured ligament',
                  isinstance(final_edge, (int, float))
                  and isinstance(sampled_ligament, (int, float))
                  and final_edge <= 0.5 * sampled_ligament,
                  str({'finest_max_edge_mm': final_edge,
                       'sampled_ligament_mm': sampled_ligament,
                       'half_ligament_mm': (0.5 * sampled_ligament
                                            if isinstance(sampled_ligament, (int, float)) else None)}))
            check('real FEM verifier emits the matching J10 tunnel corridor load region',
                  tunnel_provenance.get('loads_checked') == 1
                  and len(tunnel_provenance.get('load_regions', [])) == 1
                  and tunnel_provenance.get('load_regions', [{}])[0].get('ref') == 'J10'
                  and tunnel_provenance.get('load_regions', [{}])[0].get('piece') == fem_piece,
                  json.dumps(tunnel_provenance, sort_keys=True)[-2200:])
            expected_tunnel_status = tunnel_provenance.get('status')
            check('cradl verify passes the exact-gauge tunnel provenance and convergence gate',
                  fem_verify_run.returncode == 0
                  and mesh_converged
                  and tunnel_provenance.get('status') == 'pass',
                  json.dumps({
                      'returncode': fem_verify_run.returncode,
                      'mesh_converged': mesh_converged,
                      'expected_tunnel_status': expected_tunnel_status,
                      'tunnel_provenance': tunnel_provenance,
                      'stdout_tail': fem_verify_run.stdout[-1500:],
                      'stderr_tail': fem_verify_run.stderr[-1500:],
                  }, sort_keys=True)[-3500:])
            check('mesh comparison records corridor stress at every FEM level',
                  all('tunnel_stress_mpa' in item['loads'].get('test-only 1 N cable-pull solver probe [wall]', {})
                      for item in fem_levels)
                  and len(comparisons) == 2,
                  json.dumps({'levels': fem_levels, 'comparisons': comparisons}, sort_keys=True)[-2500:])

finally:
    import shutil
    shutil.rmtree(T, ignore_errors=True)

sys.exit(1 if fails else 0)
