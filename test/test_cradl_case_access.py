#!/usr/bin/env python3
"""test_cradl_case_access.py -- jumpers reachable from outside the case, built for real: a small board
(written here) with its own box-shaped 3D models (made here by FreeCAD), built by `cradl build`, the
report read and the printed pieces probed by FreeCAD:

  - JP1, a jumper on the front in the open: an open hole over it through the front;
  - JP2, a jumper under a tall part (C1): no hole, the report naming C1's model in the way;
  - JP3, a jumper on the back: an open hole through the back;
  - JP4, a jumper with CRADL_ACCESS none: no hole;
  - U5, a DIP switch (not a jumper) with CRADL_ACCESS open: a hole all the same;
  - J9, a socket whose model (a module's slot, its own file) sits 20 mm off its courtyard by the top
    edge, with CRADL_OPENING top 6x2: the opening cut through the top wall where the slot is (CRADL
    once looked for a model's parts only near its footprint and cut nothing).

    python3 test/test_cradl_case_access.py

Needs kicad-cli and FreeCAD (freecadcmd); skips (exit 0) without them. A solid case (skin off), so
there is material everywhere but the reliefs and the holes, and a probe tells them apart.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail), flush=True)
    fails += not ok


cradl = os.path.join(ROOT, 'cradl')
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
spec_ = importlib.util.spec_from_loader('cradl_cli', importlib.machinery.SourceFileLoader('cradl_cli', cradl))
cli = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(cli)
fc, kc = cli.find_freecadcmd(), cli.find_kicad_cli()
if not fc or not kc:
    print('skip: needs FreeCAD (freecadcmd) and kicad-cli')
    sys.exit(0)


def fp(ref, value, x, y, crt, model, layer='F.Cu', extra=''):
    cl = 'B.CrtYd' if layer == 'B.Cu' else 'F.CrtYd'
    return ('  (footprint "Test:%s" (layer "%s") (at %g %g)\n    (property "Reference" "%s")\n    (property "Value" "%s")\n'
            '    (fp_rect (start %g %g) (end %g %g) (stroke (width 0.05) (type solid)) (fill none) (layer "%s"))\n%s'
            '    (model "%s" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n  )\n'
            % (value, layer, x, y, ref, value, crt[0], crt[1], crt[2], crt[3], cl, extra, model))


T = tempfile.mkdtemp(prefix='cradl-access-')
try:
    # the models: a jumper 2.5 x 1.5 x 0.6, a tall part 8 x 8 x 6, a DIP switch 6 x 4 x 2 (centred, on the board's face)
    mk = os.path.join(T, 'make_models.py')
    open(mk, 'w').write('import Part, FreeCAD as App\n'
                        'for name, (w, h, d) in {"jumper": (2.5, 1.5, 0.6), "tall": (8, 8, 6), "dip": (6, 4, 2)}.items():\n'
                        '    Part.makeBox(w, h, d, App.Vector(-w / 2, -h / 2, 0)).exportStep(%r + "/" + name + ".step")\n'
                        # a module's slot, its own file, 18..26 right of its footprint and 5..10 above it (KiCad's model y is up)
                        'Part.makeBox(8, 5, 2, App.Vector(18, 5, 0)).exportStep(%r + "/farslot.step")\n' % (T, T))
    subprocess.run(fc + [mk], capture_output=True, timeout=300)
    models = {n: os.path.join(T, n + '.step') for n in ('jumper', 'tall', 'dip', 'farslot')}
    check('the test models made', all(os.path.exists(m) for m in models.values()))
    board = ('(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")\n'
             '  (general (thickness 1.6) (legacy_teardrops no))\n  (paper "A4")\n'
             '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user) (46 "B.CrtYd" user "B.Courtyard")\n'
             '    (47 "F.CrtYd" user "F.Courtyard") (48 "B.Fab" user) (49 "F.Fab" user))\n'
             '  (setup (pad_to_mask_clearance 0))\n  (net 0 "")\n'
             '  (gr_rect (start 0 0) (end 40 30) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))\n'
             + '  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (at 5 5)\n'
             '    (property "Reference" "H1" (at 0 -4) (layer "F.SilkS"))\n'
             '    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask"))\n'
             '  )\n'
             '  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (at 35 5)\n'
             '    (property "Reference" "H2" (at 0 -4) (layer "F.SilkS"))\n'
             '    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask"))\n'
             '  )\n'
             + fp('JP1', 'SolderJumper', 10, 10, (-1.5, -1, 1.5, 1), models['jumper'])
             + fp('JP2', 'SolderJumper', 28, 15, (-1.5, -1, 1.5, 1), models['jumper'])
             + fp('C1', 'big cap', 28, 15, (-4.2, -4.2, 4.2, 4.2), models['tall'])
             + fp('JP3', 'SolderJumper', 10, 22, (-1.5, -1, 1.5, 1), models['jumper'], layer='B.Cu')
             + fp('JP4', 'SolderJumper', 20, 8, (-1.5, -1, 1.5, 1), models['jumper'], extra='    (property "CRADL_ACCESS" "none")\n')
             + fp('U5', 'DIP switch', 18, 22, (-3.2, -2.2, 3.2, 2.2), models['dip'], extra='    (property "CRADL_ACCESS" "open")\n')
             + fp('J9', 'socket', 2, 10, (-1.3, -1.3, 1.3, 1.3), models['farslot'], extra='    (property "CRADL_OPENING" "top 6x2")\n')
             + ')\n')
    bpath = os.path.join(T, 'access.kicad_pcb')
    open(bpath, 'w').write(board)
    cfg = os.path.join(T, 'access.cradl.json')
    json.dump({'splits': [0.0], 'skin': False, 'recess': 'box', 'fasten': 'screws', 'wall': 1.6, 'back_wall': 1.2,
               'top_wall': 1.2}, open(cfg, 'w'))
    out = os.path.join(T, 'out')
    r = subprocess.run([sys.executable, cradl, 'build', bpath, cfg, out], capture_output=True, text=True, timeout=900)
    auto_report_path = os.path.join(out, 'auto.json')
    auto_detail = ''
    if os.path.isfile(auto_report_path):
        try:
            auto_report = json.load(open(auto_report_path))
            preflight = auto_report.get('preflight', {})
            auto_detail = str({
                'status': auto_report.get('status'),
                'strength': auto_report.get('strength'),
                'verification': auto_report.get('verification'),
                'build_blockers': [c for c in preflight.get('checks', [])
                                   if c.get('gate') == 'build' and c.get('status') != 'pass'],
            })
        except (OSError, ValueError):
            auto_detail = 'auto.json was unreadable'
    check('cradl build', r.returncode == 0, (r.stdout + r.stderr)[-1000:] + auto_detail)
    if r.returncode:
        sys.exit(1)
    rep = json.load(open(os.path.join(out, 'report.json')))
    verify_run = subprocess.run([sys.executable, cradl, 'verify', out, cfg],
                                capture_output=True, text=True, timeout=600)
    verify_report = json.load(open(os.path.join(out, 'verify.json')))
    check('cradl verify re-imports every STEP piece and finds no hard geometry failures',
          verify_run.returncode == 0 and verify_report.get('geometry_integrity_passed') is True
          and verify_report.get('counts', {}).get('blockers') == 0
          and sorted(verify_report.get('parts', {})) == ['back', 'front'],
          (verify_run.stdout + verify_run.stderr)[-1000:] + str(verify_report.get('counts')))
    check('verifier keeps known access/box approximations as review and never claims print readiness',
          verify_report.get('status') == 'review'
          and verify_report.get('counts', {}).get('review', 0) > 0
          and verify_report.get('counts', {}).get('unverified', 0) > 0
          and verify_report.get('ready_to_print') is False)
    wall_thickness = verify_report.get('wall_thickness', {})
    check('final case report includes bounded local wall-thickness screening without claiming a guaranteed minimum',
          set(wall_thickness) == {'back', 'front'}
          and all(item.get('resolved_samples', 0) > 0
                  and item.get('minimum_sampled_mm', 0) > 0
                  and item.get('guaranteed_global_minimum') is False
                  for item in wall_thickness.values()),
          str(wall_thickness))
    # Analytic 20 x 20 x 2 mm block: normal-ray sampling should find the known 2 mm
    # thickness, while retaining its explicit sample-only/non-guaranteed status.
    thickness_probe = os.path.join(T, 'thickness_probe.py')
    with open(thickness_probe, 'w') as stream:
        stream.write('''import json, os, sys, Part
sys.path.insert(0, %r)
import cradl_verify
shape = Part.makeBox(20, 20, 2)
result = cradl_verify.sampled_wall_thickness(shape, max_samples=128, deflection_mm=0.2)
json.dump(result, open(%r, 'w'))
''' % (ROOT, os.path.join(T, 'wall-thickness.json')))
    thickness_run = subprocess.run(fc + [thickness_probe], capture_output=True, text=True, timeout=300)
    thickness_result = json.load(open(os.path.join(T, 'wall-thickness.json'))) if os.path.isfile(os.path.join(T, 'wall-thickness.json')) else {}
    check('known box thickness is measured as 2 mm by opposing normal rays',
          thickness_run.returncode == 0
          and thickness_result.get('resolved_samples', 0) > 0
          and abs(thickness_result.get('minimum_sampled_mm', 0) - 2.0) < 0.05
          and thickness_result.get('guaranteed_global_minimum') is False,
          (thickness_run.stdout + thickness_run.stderr)[-500:] + str(thickness_result))
    curved_thickness_probe = os.path.join(T, 'curved_thickness_probe.py')
    with open(curved_thickness_probe, 'w') as stream:
        stream.write('''import json, sys, Part
sys.path.insert(0, %r)
import cradl_verify
outer = Part.makeCylinder(10, 10)
inner = Part.makeCylinder(8, 10)
shell = outer.cut(inner)
result = cradl_verify.sampled_wall_thickness(shell, max_samples=256, deflection_mm=0.25)
json.dump(result, open(%r, 'w'))
''' % (ROOT, os.path.join(T, 'curved-wall-thickness.json')))
    curved_run = subprocess.run(fc + [curved_thickness_probe], capture_output=True, text=True, timeout=300)
    curved_result = json.load(open(os.path.join(T, 'curved-wall-thickness.json'))) if os.path.isfile(os.path.join(T, 'curved-wall-thickness.json')) else {}
    check('known 2 mm cylindrical shell is measured by curved-surface normal rays',
          curved_run.returncode == 0
          and curved_result.get('resolved_samples', 0) > 0
          and 1.8 <= curved_result.get('minimum_sampled_mm', 0) <= 2.3
          and curved_result.get('guaranteed_global_minimum') is False,
          (curved_run.stdout + curved_run.stderr)[-500:] + str(curved_result))
    calibration = auto_report.get('calibration', {})
    calibration_files = calibration.get('files', {})
    check('automatic build generates a printer/resin calibration coupon and measurement template',
          calibration.get('status') == 'ready_to_measure'
          and all(os.path.isfile(path) and os.path.getsize(path) > 0
                  for path in calibration_files.values())
          and set(calibration_files) == {'step', 'stl', 'measurements'},
          str(calibration))
    if calibration_files.get('measurements') and os.path.isfile(calibration_files['measurements']):
        calibration_template = json.load(open(calibration_files['measurements']))
        check('calibration template records nominal X/Y/Z, hole, fin and board-fit measurements',
              all(feature.get('measured') is None for feature in calibration_template.get('features', []))
              and {'x', 'y', 'z', 'hole', 'fin', 'fit'} <=
                  {feature.get('axis') for feature in calibration_template.get('features', [])},
              str(sorted({feature.get('axis') for feature in calibration_template.get('features', [])})))
    # A missing STEP part must fail verification rather than leaving a stale green report.
    front_step = os.path.join(out, 'front.step')
    missing_step = front_step + '.missing'
    os.replace(front_step, missing_step)
    try:
        missing_run = subprocess.run([sys.executable, cradl, 'verify', out, cfg],
                                     capture_output=True, text=True, timeout=600)
        missing_report = json.load(open(os.path.join(out, 'verify.json')))
        check('missing STEP piece is a hard verification failure',
              missing_run.returncode == 1 and missing_report.get('counts', {}).get('blockers', 0) > 0
              and any(c.get('id') == 'step_file:front' and c.get('status') == 'blocker'
                      for c in missing_report.get('checks', [])),
              (missing_run.stdout + missing_run.stderr)[-700:])
    finally:
        os.replace(missing_step, front_step)
    acc = {a['name']: a for a in rep.get('access', [])}
    check('the report: holes asked for JP1, JP2, JP3 and U5, not JP4', sorted(acc) == ['JP1', 'JP2', 'JP3', 'U5'], str(sorted(acc)))
    check('JP1: open, its courtyard grown 1 mm (5 x 4)', 'blocked_by' not in acc.get('JP1', {})
          and acc.get('JP1', {}).get('box') == [7.5, 8.0, 12.5, 12.0], str(acc.get('JP1')))
    check("JP2: no hole, C1's model named in the way", bool(acc.get('JP2', {}).get('blocked_by')), str(acc.get('JP2')))
    check('JP3: open, through the back', 'blocked_by' not in acc.get('JP3', {}) and acc.get('JP3', {}).get('side') == 'back')
    spans = {s_['ref']: s_ for s_ in rep.get('opening_spans', [])}
    check("J9: its far model found, its opening cut across the slot (X 21..27: 6 wide about its middle, 24)",
          spans.get('J9', {}).get('span') == [21.0, 27.0], str(spans.get('J9')))

    # the pieces probed: air in each open hole, material where there is none (export frame: x = X, y = -Y)
    probe = os.path.join(T, 'probe.py')
    open(probe, 'w').write('''import json, Part, FreeCAD as App
out = %r
front, back = Part.read(out + "/front.step"), Part.read(out + "/back.step")
ft, bb = front.BoundBox.ZMax - 0.2, back.BoundBox.ZMin + 0.2
pts = {"J9 opening": (front, 24, -1.1, 1.0), "J9 wall beside": (front, 14, -1.1, 1.0), "JP1": (front, 10, 10, ft), "JP2": (front, 28, 15, ft), "JP4": (front, 20, 8, ft), "U5": (front, 18, 22, ft),
       "front, nothing below": (front, 34, 26, ft), "JP3": (back, 10, 22, bb), "back, nothing above": (back, 30, 26, bb)}
res = {k: s.isInside(App.Vector(x, -y, z), 0.01, True) for k, (s, x, y, z) in pts.items()}
json.dump(res, open(out + "/probe.json", "w"))
''' % out)
    subprocess.run(fc + [probe], capture_output=True, timeout=300)
    pr = json.load(open(os.path.join(out, 'probe.json')))
    check('front: air over JP1 (its hole)', pr['JP1'] is False, str(pr))
    check('front: material over JP2 (blocked: no hole)', pr['JP2'] is True)
    check('front: material over JP4 (turned off)', pr['JP4'] is True)
    check('front: air over U5 (marked open)', pr['U5'] is False)
    check('front: material where nothing is (the probe tells them apart)', pr['front, nothing below'] is True)
    check('back: air under JP3 (its hole)', pr['JP3'] is False)
    check('back: material where nothing is', pr['back, nothing above'] is True)
    check("the top wall: air where J9's opening is", pr['J9 opening'] is False, str(pr))
    check('the top wall: material beside it', pr['J9 wall beside'] is True)
finally:
    shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if fails else 0)
