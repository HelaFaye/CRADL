#!/usr/bin/env python3
"""test_cradl_strength.py -- cradl_strength.py against beam theory, and its reading of
the resin catalog.

A cantilever 40 x 10 x 1 mm, its root fixed, 1 N down on its tip face: Euler-Bernoulli gives a tip
deflection of P L^3 / (3 E I) and a root stress of P L c / I (I = b t^3 / 12). Quadratic
tetrahedra with about one element through the thickness should land within 10 % of both. Skips
(exit 0, says so) without gmsh and scikit-fem.

    python3 test/test_cradl_strength.py
"""
import os
import sys
import tempfile
import weakref
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import cradl_strength as cs   # noqa: E402
import cradl_schema as schema  # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok



# the catalog: strength and modulus from each sheet's own keys, the lower end of a range
cat = {r['name']: r for r in cs.resins(os.path.join(HERE, '..', 'materials', 'resins.json'))}
blu = next(v for k, v in cat.items() if 'Blu' in k)
check('Blu: yield, not break', blu['strength'] == 51 and blu['strength_key'] == 'tensile_yield_mpa', str(blu))
check('Blu: modulus 1800', blu['modulus'] == 1800)
grey = next(v for k, v in cat.items() if 'Grey (V5)' in k)
check('Formlabs Grey V5: the most-cured column', grey['strength'] == 62 and grey['modulus'] == 2675, str(grey))
tough = next(v for k, v in cat.items() if 'Tough 2.0' in k)
check('a range: its lower end', tough['strength'] == 30, str(tough))

# the rules, without a mesh: the thickness a load needs, and a rib in its place
tn, by = cs.needed(1.0, 4.0, 1.0, 0.1, 1.0, 0.8)
check('four times the allowable stress: twice the wall, set by stress', abs(tn - 2.0) < 1e-9 and by == 'stress', '%.2f %s' % (tn, by))
tn, by = cs.needed(1.0, 1.0, 10.0, 8.0, 1.0, 0.8)
check('eight times the deflection allowed: twice the wall, set by deflection', abs(tn - 2.0) < 1e-9 and by == 'deflection')
check('never under min_wall', cs.needed(1.0, 0.01, 10.0, 0.001, 1.0, 0.8)[0] == 0.8)
i0, z0 = cs.tee(1.0, 0.0, 10.0, 1.0)
check('no rib: the plate itself', abs(i0 - 10 / 12) < 1e-9 and abs(z0 - 10 / 6) < 1e-9, '%.4f %.4f' % (i0, z0))
i1, z1 = cs.tee(1.0, 2.0, 10.0, 1.0)
check('a rib 2 x 1 on a 10 x 1 strip: I 5.25, Z 2.333 (centroid 0.75, by hand)', abs(i1 - 5.25) < 1e-9 and abs(z1 - 7 / 3) < 1e-9, '%.4f %.4f' % (i1, z1))
check('a rib in place of twice the wall: 3.8 x 1.2 mm', cs.rib_height(1.0, 2.0, 10.0, 1.0, 4.0) == (3.8, 1.2))
check('no rib when it would stand too tall', cs.rib_height(1.0, 3.0, 10.0, 1.0, 2.0) == (None, None))
load_columns = {row[0]: row[1] for row in schema.TABLES['loads'][2]}
check('load schema exposes optional explicit Z height', load_columns.get('z_mm') == 'optional_mm')
check('sidewall load Z defaults to the piece midpoint', cs.load_patch_z({}, -2.0, 10.0, 0) == 4.0)
check('explicit sidewall load Z is retained in the exported case frame', cs.load_patch_z({'z_mm': 7.25}, -2.0, 10.0, 0) == 7.25)
for invalid_z in (float('nan'), float('inf'), True, -2.01, 10.01):
    try:
        cs.load_patch_z({'z_mm': invalid_z}, -2.0, 10.0, 0)
        bad_z_rejected = False
    except ValueError:
        bad_z_rejected = True
    check('invalid or out-of-piece sidewall Z is rejected: %r' % (invalid_z,), bad_z_rejected)
try:
    cs.load_patch_z({'z_mm': 1.0}, -2.0, 10.0, 2)
    vertical_z_rejected = False
except ValueError:
    vertical_z_rejected = True
check('z_mm is not accepted for vertical +/-z patch loads', vertical_z_rejected)


port_report = {
    'connector_ports': [
        {'ref': 'J10', 'kind': 'cable_exit', 'actual_point_cad_mm': [23.4, -10.25, 6.7],
         'actual_point_step_mm': [20.4, -8.25, 5.7],
         'actual_outward_axis_step': [1.0, 0.0, 0.0], 'axis_coordinate_frame': 'case_step_axes'},
        {'ref': 'J11', 'kind': 'mating_face', 'actual_point_cad_mm': [57.1, -9.5, 3.2],
         'actual_point_step_mm': [54.1, -7.5, 2.2],
         'actual_outward_axis_step': [0.0, -1.0, 0.0], 'axis_coordinate_frame': 'case_step_axes'},
        {'ref': 'J12', 'kind': 'mating_face', 'actual_point_cad_mm': [30.0, -4.0, 1.5],
         'actual_point_step_mm': [27.0, -2.0, 0.5], 'plug_insertion_gauge': 'not supplied'},
    ],
    'case_step_translation_mm': [-3.0, 2.0, -1.0],
}
port_spec = {'footprints': [{'ref': 'J10', 'pos': [20.0, 12.0]}],
             'pockets': [{'box': [5.0, 6.0, 15.0, 16.0]}]}
check('load location parser round-trips a resolved physical port',
      schema.parse('at', 'port J10') == {'port': 'J10'}
      and schema.show('at', {'port': 'J10'}) == 'port J10')
check('cable port target uses translated case STEP exit X/Y',
      cs.load_at_xy({'port': 'J10'}, port_spec, port_report) == [20.4, -8.25])
check('mating port target uses transformed case STEP mating-face X/Y',
      cs.load_at_xy({'port': 'J11'}, port_spec, port_report) == [54.1, -7.5])
check('direct mating face remains loadable when no plug insertion gauge was supplied',
      cs.load_port_step({'port': 'J12'}, port_report) == [27.0, -2.0, 0.5])
check('cable port returns measured outward normal in final case STEP axes',
      cs.load_port_axis_step({'port': 'J10'}, port_report) == [1.0, 0.0, 0.0])
check('mating port returns its independently measured outward normal',
      cs.load_port_axis_step({'port': 'J11'}, port_report) == [0.0, -1.0, 0.0])
check('port without a measured normal remains loadable without inventing one',
      cs.load_port_axis_step({'port': 'J12'}, port_report) is None)
check('load_port_cad compatibility alias returns the case STEP coordinate contract',
      cs.load_port_cad({'port': 'J10'}, port_report) == cs.load_port_step({'port': 'J10'}, port_report))
port_provenance = cs.load_target_provenance({'at': {'port': 'J10'}}, port_report)
check('FEM load provenance retains the connector reference and exact measured case STEP XYZ',
      port_provenance == {'at': {'port': 'J10'}, 'port_ref': 'J10',
                          'port_point_cad_mm': [23.4, -10.25, 6.7],
                           'port_source_coordinate_frame': 'assembly_step_mm',
                          'port_point_step_mm': [20.4, -8.25, 5.7],
                          'coordinate_frame': 'case_step_mm',
                           'port_outward_axis_step': [1.0, 0.0, 0.0],
                           'port_outward_axis_frame': 'case_step_axes'})
check('resolved cable port automatically supplies the FE patch Z if no override is given',
      cs.load_patch_z({}, -2.0, 12.0, 0, port_z=6.7) == 6.7)
check('an explicit load Z overrides the resolved port Z',
      cs.load_patch_z({'z_mm': 8.1}, -2.0, 12.0, 0, port_z=6.7) == 8.1)
try:
    cs.load_at_xy({'port': 'J99'}, port_spec, port_report)
    unknown_port_rejected = False
except ValueError:
    unknown_port_rejected = True
check('unresolved physical port targets fail closed', unknown_port_rejected)
legacy_port_report = {
    'case_step_translation_mm': [-3.0, 2.0, -1.0],
    'cable_routes': [{'ref': 'J10', 'actual_exit_cad_mm': [23.4, -10.25, 6.7]}],
}
check('legacy per-feature CAD coordinates are transformed when case STEP offset is recorded',
      cs.load_port_step({'port': 'J10'}, legacy_port_report) == [20.4, -8.25, 5.7])
try:
    cs.load_port_step({'port': 'J10'}, {'cable_routes': legacy_port_report['cable_routes']})
    legacy_without_frame_rejected = False
except ValueError:
    legacy_without_frame_rejected = True
check('legacy source CAD coordinates without a recorded STEP transform fail closed', legacy_without_frame_rejected)

# The builder may store both frames; their relationship must be internally consistent.
bad_point_report = {
    'case_step_translation_mm': [-3.0, 2.0, -1.0],
    'connector_ports': [{
        'ref': 'J10', 'kind': 'cable_exit',
        'source_coordinate_frame': 'assembly_step_mm',
        'actual_point_cad_mm': [23.4, -10.25, 6.7],
        'coordinate_frame': 'case_step_mm',
        'actual_point_step_mm': [99.0, 99.0, 99.0],
    }],
}
try:
    cs.load_port_step({'port': 'J10'}, bad_point_report)
    inconsistent_coordinates_rejected = False
except ValueError:
    inconsistent_coordinates_rejected = True
check('source and final STEP coordinates cannot contradict the recorded translation',
      inconsistent_coordinates_rejected)
for bad_shift in ([1.0, 2.0], [1.0, float('nan'), 3.0], [1.0, True, 3.0], '0,0,0'):
    try:
        cs.load_port_step({'port': 'J10'}, {
            'case_step_translation_mm': bad_shift,
            'connector_ports': [{
                'ref': 'J10', 'actual_point_cad_mm': [1.0, 2.0, 3.0],
            }],
        })
        invalid_translation_rejected = False
    except ValueError:
        invalid_translation_rejected = True
    check('malformed case STEP translation is rejected: %r' % (bad_shift,), invalid_translation_rejected)
try:
    cs.load_port_step({'port': 'J10'}, {
        'case_step_translation_mm': [-3.0, 2.0, -1.0],
        'case_step_translation_from': 'board_mm',
        'case_step_translation_to': 'case_step_mm',
        'connector_ports': [{'ref': 'J10', 'actual_point_cad_mm': [23.4, -10.25, 6.7]}],
    })
    wrong_translation_source_rejected = False
except ValueError:
    wrong_translation_source_rejected = True
check('unexpected translation source frame is rejected', wrong_translation_source_rejected)
try:
    cs.load_port_step({'port': 'J10'}, {
        'connector_ports': [{
            'ref': 'J10', 'coordinate_frame': 'assembly_step_mm',
            'actual_point_step_mm': [20.4, -8.25, 5.7],
        }],
    })
    wrong_point_frame_rejected = False
except ValueError:
    wrong_point_frame_rejected = True
check('STEP points mislabeled with the assembly frame are rejected', wrong_point_frame_rejected)
source_missing_report = {
    'connector_ports': [{
        'ref': 'J13', 'kind': 'mating_face',
        'coordinate_frame': 'case_step_mm',
        'actual_point_step_mm': [12.0, -4.0, 2.0],
    }],
}
check('a valid final STEP port remains loadable when source-frame provenance is unavailable',
      cs.load_port_step({'port': 'J13'}, source_missing_report) == [12.0, -4.0, 2.0]
      and cs.load_port_source_cad({'port': 'J13'}, source_missing_report) is None
      and cs.load_target_provenance({'at': {'port': 'J13'}}, source_missing_report).get('port_point_cad_mm') is None)
try:
    cs.load_port_source_cad({'port': 'J10'}, {
        'connector_ports': [{
            'ref': 'J10', 'source_coordinate_frame': 'board_mm',
            'actual_point_cad_mm': [23.4, -10.25, 6.7],
        }],
    })
    bad_source_frame_rejected = False
except ValueError:
    bad_source_frame_rejected = True
check('source CAD provenance with an unexpected frame label is rejected', bad_source_frame_rejected)
try:
    cs.load_port_axis_step({'port': 'J10'}, {'connector_ports': [{
        'ref': 'J10', 'axis_coordinate_frame': 'assembly_step_mm',
        'actual_outward_axis_step': [1.0, 0.0, 0.0],
    }]})
    bad_axis_frame_rejected = False
except ValueError:
    bad_axis_frame_rejected = True
check('outward normal with the wrong coordinate frame is rejected', bad_axis_frame_rejected)
try:
    cs.load_port_axis_step({'port': 'J10'}, {'connector_ports': [{
        'ref': 'J10', 'actual_outward_axis_step': [2.0, 0.0, 0.0],
    }]})
    non_unit_axis_rejected = False
except ValueError:
    non_unit_axis_rejected = True
check('non-unit connector outward normal is rejected', non_unit_axis_rejected)
try:
    cs.load_port_source_cad({'port': 'J10'}, {'connector_ports': 'not-a-list'})
    malformed_ports_rejected = False
except ValueError:
    malformed_ports_rejected = True
check('malformed connector_ports report is rejected by provenance resolver', malformed_ports_rejected)

# snap fits: the strain they may bend to, and the length that keeps them to it
eps = cs.snap_strain(51.0, 1800.0, 0.6)
check('a snap may bend to 0.6 of the yield strain (Blu: 1.70 %)', abs(eps - 0.6 * 51 / 1800) < 1e-12, '%.4f' % eps)
L = cs.snap_length(1.8, 0.4, eps)
check('its length puts exactly that strain at the root (1.5 t y / L^2)', abs(1.5 * 1.8 * 0.4 / L ** 2 - eps) < 1e-12, '%.2f mm' % L)
check('a deeper hook needs a longer tongue (sqrt)', abs(cs.snap_length(1.8, 1.6, eps) / L - 2.0) < 1e-9)

try:
    import gmsh  # noqa: F401
    import skfem  # noqa: F401
except ImportError:
    print('skip: the cantilever needs gmsh and scikit-fem')
    sys.exit(1 if fails else 0)

import gmsh  # noqa: E402
import numpy as np  # noqa: E402
from types import SimpleNamespace  # noqa: E402

synthetic_route = {
    'wall': 'right', 'gauge_coordinate_frame': 'case_step_mm',
    'gauge_bounds_case_step_mm': [-5.0, -3.0, -2.0, 18.0, 3.0, 2.0],
}
tunnel_bounds = cs.cable_tunnel_exit_region(
    synthetic_route, [-10.0, -10.0, -5.0, 20.0, 10.0, 5.0], 2.5)
check('cable exit refinement clips to a narrow band at the selected right wall',
      tunnel_bounds == [17.5, -5.5, -4.5, 20.0, 5.5, 4.5], str(tunnel_bounds))
tunnel_resolution_bounds = cs.cable_tunnel_exit_region(
    synthetic_route, [-10.0, -10.0, -5.0, 20.0, 10.0, 5.0], 0.75)
check('tunnel resolution window stays close to the physical gauge/exit-wall intersection',
      tunnel_resolution_bounds == [19.25, -3.75, -2.75, 20.0, 3.75, 2.75],
      str(tunnel_resolution_bounds))
check('tunnel Gmsh region conversion reorders XYZ bounds to XMin/XMax/YMin/YMax/ZMin/ZMax',
      cs.tunnel_mesh_box_region(tunnel_bounds, 0.15) ==
      ('box', 17.5, 20.0, -5.5, 5.5, -4.5, 4.5, 0.15),
      str(cs.tunnel_mesh_box_region(tunnel_bounds, 0.15)))
expanded_tunnel_mesh_bounds = cs.expand_tunnel_mesh_region(
    tunnel_bounds, [-10.0, -10.0, -5.0, 20.0, 10.0, 5.0], 1.0)
check('tunnel meshing halo expands the field box but clips it to the STEP piece',
      expanded_tunnel_mesh_bounds == [16.5, -6.5, -5.0, 20.0, 6.5, 5.0],
      str(expanded_tunnel_mesh_bounds))
graded_tunnel_field = cs.tunnel_mesh_box_region(expanded_tunnel_mesh_bounds, 0.15, 1.0)
check('graded tunnel Box field records a nonzero transition thickness separately from the analysis box',
      graded_tunnel_field == ('box', 16.5, 20.0, -6.5, 6.5, -5.0, 5.0, 0.15, 1.0),
      str(graded_tunnel_field))
mesh_halo = max(0.5, 2.0 * 0.4)
padded_tunnel_mesh_bounds = cs.expand_tunnel_mesh_region(
    tunnel_resolution_bounds, [-10.0, -10.0, -5.0, 20.0, 10.0, 5.0], mesh_halo)
check('tunnel size field pads the edge-acceptance core by two target edges',
      padded_tunnel_mesh_bounds == [18.45, -4.55, -3.55, 20.0, 4.55, 3.55],
      str(padded_tunnel_mesh_bounds))
padded_tunnel_field = cs.tunnel_mesh_box_region(
    padded_tunnel_mesh_bounds, 0.4, mesh_halo)
check('graded tunnel field uses the padded size box while edge acceptance stays on the core',
      padded_tunnel_field == ('box', 18.45, 20.0, -4.55, 4.55, -3.55, 3.55, 0.4, 0.8)
      and tunnel_resolution_bounds == [19.25, -3.75, -2.75, 20.0, 3.75, 2.75],
      str(padded_tunnel_field))
try:
    cs.expand_tunnel_mesh_region(tunnel_bounds, [-10, -10, -5, 20, 10, 5], 0.0)
    invalid_halo_rejected = False
except ValueError:
    invalid_halo_rejected = True
check('zero-width tunnel mesh halo is rejected', invalid_halo_rejected)
check('unframed gauge bounds cannot define a tunnel refinement region',
      cs.cable_tunnel_exit_region(dict(synthetic_route, gauge_coordinate_frame='assembly_step_mm'),
                                  [-10.0, -10.0, -5.0, 20.0, 10.0, 5.0], 2.5) is None)
mock_mesh = SimpleNamespace(
    p=np.array([[0.0, 1.0, 0.0, 0.0, 1.0],
                [0.0, 0.0, 1.0, 0.0, 1.0],
                [0.0, 0.0, 0.0, 1.0, 1.0]]),
    t=np.array([[0, 1], [1, 2], [2, 3], [3, 4]], dtype=int),
)
measured_core_edge = cs.mesh_region_max_element_edge(
    mock_mesh, [0.0, 0.0, 0.0, 0.4, 0.6, 0.6])
check('local edge feedback measures only tetrahedra centred in the resolution core',
      measured_core_edge is not None and abs(measured_core_edge - np.sqrt(2.0)) < 1e-9,
      str(measured_core_edge))
scaled_field = cs.adaptive_tunnel_mesh_scale(1.0, 0.25, 0.10)
check('adaptive tunnel sizing reduces the Gmsh field from the realized longest edge',
      abs(scaled_field - 0.36) < 1e-9, str(scaled_field))
check('adaptive tunnel sizing leaves a mesh unchanged once its realized edge meets target',
      cs.adaptive_tunnel_mesh_scale(scaled_field, 0.08, 0.10) == scaled_field)
tunnel_metrics = cs.tunnel_region_mesh_metrics(
    mock_mesh, np.array([5.0, 7.0]), [-1, -1, -1, 2, 2, 2], 0.15)
check('tunnel corridor metric records local peak stress and actual tetra edge size',
      tunnel_metrics['status'] == 'sampled_refined' and tunnel_metrics['element_count'] == 2
      and tunnel_metrics['resolution_element_count'] == 2
      and tunnel_metrics['max_von_mises_mpa'] == 7.0
      and tunnel_metrics['max_element_edge_mm'] > 0
      and tunnel_metrics['target_element_mm'] == 0.15, str(tunnel_metrics))
core_tunnel_metrics = cs.tunnel_region_mesh_metrics(
    mock_mesh, np.array([5.0, 7.0]), [-1, -1, -1, 2, 2, 2], 0.15,
    [0.4, -1, -1, 2, 2, 2])
check('tunnel stress uses broad context while mesh-edge acceptance uses the refined core',
      core_tunnel_metrics['element_count'] == 2
      and core_tunnel_metrics['resolution_element_count'] == 1
      and core_tunnel_metrics['max_von_mises_mpa'] == 7.0
      and core_tunnel_metrics['max_element_edge_mm'] is not None
      and core_tunnel_metrics['resolution_bounds_case_step_mm'] == [0.4, -1.0, -1.0, 2.0, 2.0, 2.0],
      str(core_tunnel_metrics))
try:
    cs.tunnel_region_mesh_metrics(
        mock_mesh, np.array([5.0, 7.0]), [-1, -1, -1, 2, 2, 2], 0.15,
        [0.4, -1, -1, 3, 2, 2])
    outside_resolution_rejected = False
except ValueError:
    outside_resolution_rejected = True
check('tunnel resolution window cannot extend beyond the stress-analysis bounds',
      outside_resolution_rejected)
coarse_tunnel_metrics = cs.tunnel_region_mesh_metrics(
    mock_mesh, np.array([5.0, 7.0]), [-1, -1, -1, 2, 2, 2], None)
check('unrefined tunnel mesh stays labelled unrefined',
      coarse_tunnel_metrics['status'] == 'sampled_unrefined')

L, b, t, P, E = 40.0, 10.0, 1.0, 1.0, 1800.0


def cantilever(t):
    gmsh.initialize(['', '-noenv'])
    gmsh.option.setNumber('General.Terminal', 0)
    gmsh.model.occ.addBox(0, 0, 0, L, b, t)
    gmsh.model.occ.synchronize()
    fd, step = tempfile.mkstemp(suffix='.step')
    os.close(fd)
    gmsh.write(step)
    gmsh.finalize()
    m = cs.mesh_step(step, 1.0)
    os.unlink(step)
    from skfem import Basis, ElementTetP2, ElementVector, asm
    from skfem.models.elasticity import linear_elasticity, lame_parameters
    vector_element = ElementVector(ElementTetP2())
    reference_basis = Basis(m, vector_element)
    batch_basis = Basis(m, vector_element, elements=np.array([0], dtype=np.int32))
    lam_probe, mu_probe = lame_parameters(1.0, 0.38)
    elasticity_form = linear_elasticity(lam_probe, mu_probe)
    reference_matrix = asm(elasticity_form, reference_basis)
    batch_matrix = cs.assemble_fem_stiffness(
        elasticity_form, batch_basis, chunk_elements=128)
    matrix_delta = (reference_matrix - batch_matrix).tocsr()
    matrix_relative_error = (
        np.linalg.norm(matrix_delta.data)
        / max(np.linalg.norm(reference_matrix.data), np.finfo(float).tiny))
    check('bounded P2 assembly matches the all-at-once global stiffness matrix',
          batch_matrix.shape == reference_matrix.shape and matrix_relative_error <= 1e-12,
          'relative matrix difference %.3e' % matrix_relative_error)
    probe_displacement = np.random.default_rng(0x435241444C).standard_normal(batch_basis.N)
    reference_gradient = reference_basis.interpolate(probe_displacement).grad
    reference_strain = 0.5 * (reference_gradient + reference_gradient.transpose(1, 0, 2, 3))
    reference_trace = reference_strain[0, 0] + reference_strain[1, 1] + reference_strain[2, 2]
    reference_stress = 2 * mu_probe * reference_strain
    for axis in range(3):
        reference_stress[axis, axis] += lam_probe * reference_trace
    reference_vm = np.sqrt(
        0.5 * ((reference_stress[0, 0] - reference_stress[1, 1]) ** 2
               + (reference_stress[1, 1] - reference_stress[2, 2]) ** 2
               + (reference_stress[2, 2] - reference_stress[0, 0]) ** 2)
        + 3 * (reference_stress[0, 1] ** 2
               + reference_stress[1, 2] ** 2 + reference_stress[2, 0] ** 2))
    batch_vm = cs.fem_von_mises_element_max(
        batch_basis, probe_displacement, lam_probe, mu_probe, chunk_elements=128)
    check('bounded P2 stress postprocessing matches the full-basis quadrature result',
          np.allclose(batch_vm, reference_vm.max(axis=1), rtol=1e-12, atol=1e-12),
          'peak error %.3e' % np.max(np.abs(batch_vm - reference_vm.max(axis=1))))
    bf = m.boundary_facets()
    c, n = cs.facet_geometry(m, bf)
    end = bf[np.abs(c[0] - L) < 1e-6]
    sols = cs.solve_piece(m, lambda c, n: np.abs(c[0]) < 1e-6, [], [(end, [0, 0, -1], P)], 0.38)[0]
    u, ib, vm, area = sols[0]
    cen = m.p[:, m.t].mean(axis=1)
    root = (cen[0] > 2) & (cen[0] < 6)
    return m, end, sols, np.abs(u[ib.nodal_dofs][2, np.unique(m.facets[:, end])]).mean() / E, vm[root].max()


# The production PyAMG callback must emit live iteration/residual diagnostics even when
# a long solve is still running. Use a tiny deterministic fake hierarchy to keep this fast.
import scipy.sparse as scipy_sparse  # noqa: E402
import scipy.sparse.linalg as scipy_linalg  # noqa: E402
import skfem  # noqa: E402

# A disconnected pair of tetrahedra must expose six independent near-nullspace modes per body.
_component_probe_mesh = skfem.MeshTet(
    np.array([[0, 1, 0, 0, 10, 11, 10, 10],
              [0, 0, 1, 0, 0, 0, 1, 0],
              [0, 0, 0, 1, 0, 0, 0, 1]], dtype=float),
    np.array([[0, 4], [1, 5], [2, 6], [3, 7]], dtype=int)).refined(1)
_component_probe_basis = skfem.Basis(
    _component_probe_mesh,
    skfem.ElementVector(skfem.ElementTetP2()))
_component_probe_data = cs.tetra_component_data(_component_probe_mesh, _component_probe_basis)
_component_probe_modes = cs.elasticity_rigid_body_modes(
    _component_probe_mesh, _component_probe_basis, _component_probe_data)
_component_probe_ids = _component_probe_data['active_components']
_component_probe_dofs = [
    np.unique(_component_probe_data['element_dofs'][:, _component_probe_data['element_component'] == c])
    for c in _component_probe_ids
]
check('AMG near-nullspace includes six independent rigid-body modes per disconnected component',
      _component_probe_data['component_count'] == 2
      and _component_probe_modes.shape == (_component_probe_basis.N, 12)
      and np.linalg.matrix_rank(_component_probe_modes[_component_probe_dofs[0], :6], tol=1e-10) == 6
      and np.linalg.matrix_rank(_component_probe_modes[_component_probe_dofs[1], 6:12], tol=1e-10) == 6
      and not np.any(_component_probe_modes[_component_probe_dofs[0], 6:12])
      and not np.any(_component_probe_modes[_component_probe_dofs[1], :6]),
      'components=%d modes=%s' % (_component_probe_data['component_count'],
                                 _component_probe_modes.shape))

class _ProbeBasis:
    N = 3
    doflocs = np.zeros((3, 3))

    def get_dofs(self):
        return self

    def split_indices(self):
        return [np.array([0]), np.array([1]), np.array([2])]

    def all(self, name):
        return {'u^1': np.array([0]), 'u^2': np.array([1]), 'u^3': np.array([2])}[name]


class _ProbePreconditioner:
    def __init__(self, matrix):
        self.matrix = np.asarray(matrix, dtype=float)

    def __matmul__(self, vector):
        return self.matrix @ vector


class _ProbeAMG:
    symmetric_smoothing = True

    def __init__(self, solution=None):
        self.solution = solution
        self.levels = [
            SimpleNamespace(A=_probe_matrix),
            SimpleNamespace(A=scipy_sparse.eye(2, format='csr')),
        ]

    def aspreconditioner(self, cycle='V'):
        return scipy_sparse.eye(2, format='csr')

    def solve(self, rhs, **kwargs):
        residuals = kwargs['residuals']
        callback = kwargs['callback']
        norm = float(np.linalg.norm(rhs))
        residuals[:] = [norm]
        first = np.array([0.1, 0.2])
        residuals.append(norm * 0.8)
        callback(first)
        exact = np.array([0.5, 1.0])
        result = exact if self.solution is None else np.asarray(self.solution, dtype=float)
        residuals.append(0.0)
        callback(result)
        return result, 0


_candidate_full = cs.amg_candidate_diagnostics(np.eye(4))
_candidate_rank_deficient = cs.amg_candidate_diagnostics(np.array([[1.0, 1.0], [0.0, 0.0]]))
_coarse_spd = cs.amg_coarse_diagnostics(np.diag([1.0, 2.0, 3.0]))
_coarse_indefinite = cs.amg_coarse_diagnostics(np.diag([1.0, -2.0, 3.0]))
_probe_spd = cs.amg_preconditioner_diagnostics(
    SimpleNamespace(aspreconditioner=lambda cycle='V': _ProbePreconditioner(np.diag([1.0, 2.0]))),
    2)
_probe_indefinite = cs.amg_preconditioner_diagnostics(
    SimpleNamespace(aspreconditioner=lambda cycle='V': _ProbePreconditioner(np.diag([1.0, -2.0]))),
    2)
check('constrained near-nullspace diagnostic recognizes independent columns',
      _candidate_full['rank'] == 4 and _candidate_full['columns'] == 4,
      str(_candidate_full))
check('constrained near-nullspace diagnostic detects dependent columns',
      _candidate_rank_deficient['rank'] == 1,
      str(_candidate_rank_deficient))
check('coarse-operator diagnostic recognizes symmetric positive definiteness',
      _coarse_spd['positive_definite'] and _coarse_spd['symmetry_defect'] == 0.0,
      str(_coarse_spd))
check('coarse-operator diagnostic detects indefiniteness',
      not _coarse_indefinite['positive_definite']
      and _coarse_indefinite['negative_eigenvalues'] == 1,
      str(_coarse_indefinite))
check('V-cycle probe recognizes a symmetric positive preconditioner',
      _probe_spd['finite'] and _probe_spd['symmetry_defect'] < 1e-12
      and _probe_spd['minimum_rayleigh_quotient'] > 0,
      str(_probe_spd))
check('V-cycle probe detects a negative preconditioner quadratic form',
      _probe_indefinite['minimum_rayleigh_quotient'] < 0,
      str(_probe_indefinite))
check('CG selection requires full-rank candidates and SPD coarse/V-cycle probes',
      cs.select_amg_krylov_method(True, _candidate_full, _coarse_spd, _probe_spd) == 'cg'
      and cs.select_amg_krylov_method(True, _candidate_rank_deficient, _coarse_spd, _probe_spd) == 'gmres'
      and cs.select_amg_krylov_method(True, _candidate_full, _coarse_indefinite, _probe_spd) == 'gmres'
      and cs.select_amg_krylov_method(False, _candidate_full, _coarse_spd, _probe_spd) == 'gmres'
      and cs.select_amg_krylov_method(False, _candidate_full, _coarse_spd, _probe_spd,
                                       fallback_method='lgmres') == 'lgmres',
      'CG only for measured SPD-compatible preconditioner; configurable GMRES/LGMRES fallback')

check('PyAMG strength mode defaults to symmetric and supports the no-copy all-nonzero graph',
      cs.fem_amg_strength_option('symmetric') == 'symmetric'
      and cs.fem_amg_strength_option('none') is None
      and cs.FEM_AMG_STRENGTH == cs.fem_amg_strength_option('symmetric'),
      'normal application default stays symmetric; CI can opt into PyAMG strength=None')
try:
    cs.fem_amg_strength_option('unsupported')
    _bad_amg_strength_rejected = False
except ValueError:
    _bad_amg_strength_rejected = True
check('invalid PyAMG strength mode is rejected', _bad_amg_strength_rejected)

check('LGMRES outer-cycle accounting never exceeds the shared inner iteration budget',
      cs.fem_krylov_iterations_used('lgmres', 0, 1) == 0
      and cs.fem_krylov_iterations_used('lgmres', 0, 4) == 90
      and cs.fem_krylov_iterations_used('lgmres', 0, 6) == 150
      and cs.fem_krylov_iterations_used('lgmres', 50, 50) == 1500
      and cs.fem_krylov_iterations_used('gmres', 0, 341) == 341,
      '50 outer cycles x 30 inner steps = 1500 maximum inner steps')

check('FEM solver acceptance requires a successful status and true relative residual <= 1e-8',
      cs.fem_solver_converged(0, 9e-9)
      and not cs.fem_solver_converged(0, 7.743e-5)
      and not cs.fem_solver_converged(1, 0.0)
      and not cs.fem_solver_converged(0, float('nan'))
      and not cs.fem_solver_converged(0, float('inf')),
      'Krylov solves more tightly than the independent true-residual acceptance gate')

_lgmres_trace_messages = []
_lgmres_trace_state = {'operators': {}, 'active': None}
_lgmres_trace_result = None
_lgmres_trace_error = None
_lgmres_trace_say = cs.say
try:
    cs.say = lambda *words: _lgmres_trace_messages.append(' '.join(str(word) for word in words))
    _lgmres_trace_operator = cs.fem_traced_linear_operator(
        scipy_sparse.diags([2.0, 3.0], format='csr'), 'A matvec',
        _lgmres_trace_state, log_interval=1)
    _lgmres_trace_result = _lgmres_trace_operator @ np.array([2.0, 1.0])
except Exception as error:
    _lgmres_trace_error = str(error)
finally:
    cs.say = _lgmres_trace_say
_lgmres_trace_stats = _lgmres_trace_state['operators'].get('A matvec', {})
check('LGMRES operator tracer preserves matvec results and records per-call timing',
      _lgmres_trace_error is None and _lgmres_trace_result is not None
      and np.allclose(_lgmres_trace_result, [4.0, 3.0])
      and _lgmres_trace_stats.get('calls') == 1
      and _lgmres_trace_stats.get('total_seconds', -1.0) >= 0.0
      and _lgmres_trace_stats.get('max_seconds', -1.0) >= 0.0
      and _lgmres_trace_state.get('active') is None
      and any('A matvec call 1 took' in line for line in _lgmres_trace_messages),
      str({'error': _lgmres_trace_error,
           'result': None if _lgmres_trace_result is None else _lgmres_trace_result.tolist(),
           'stats': _lgmres_trace_stats, 'messages': _lgmres_trace_messages}))


class _ProbeBlockBasis:
    N = 12

    def split_indices(self):
        return [
            np.array([0, 3, 6, 9]),
            np.array([1, 4, 7, 10]),
            np.array([2, 5, 8, 11]),
        ]


_block_profile = cs.fem_vector_free_dof_profile(
    np.array([0, 1, 2, 3, 4, 6]), _ProbeBlockBasis())
check('condensed vector DOF profile distinguishes complete, partial and constrained component groups',
      _block_profile == {
          'scalar_groups': 4, 'free_dofs': 6, 'complete_triplets': 1,
          'two_component_groups': 1, 'one_component_groups': 1,
          'fully_constrained_groups': 1,
      },
      str(_block_profile))

_smoother_trace_messages = []
_smoother_trace_calls = []
_smoother_trace_state = {'operators': {}, 'active': None}


def _probe_timed_smoother(label):
    def smoother(A, x, b):
        _smoother_trace_calls.append(label)
        x[0] += b[0]
        return label
    return smoother


_probe_amg_levels = [
    SimpleNamespace(
        presmoother=_probe_timed_smoother('pre'),
        postsmoother=_probe_timed_smoother('post')),
    SimpleNamespace(A=scipy_sparse.eye(1, format='csr')),
]
_probe_amg_hierarchy = SimpleNamespace(levels=_probe_amg_levels)
_smoother_trace_say = cs.say
try:
    cs.say = lambda *words: _smoother_trace_messages.append(' '.join(str(word) for word in words))
    cs.fem_traced_amg_smoothers(_probe_amg_hierarchy, _smoother_trace_state, log_interval=1)
    _original_probe_pre = _probe_amg_levels[0].presmoother
    _probe_values = np.array([0.0])
    _probe_rhs = np.array([2.0])
    _pre_result = _probe_amg_levels[0].presmoother(None, _probe_values, _probe_rhs)
    cs.fem_traced_amg_smoothers(_probe_amg_hierarchy, _smoother_trace_state, log_interval=1)
    _post_result = _probe_amg_levels[0].postsmoother(None, _probe_values, _probe_rhs)
    _pre_calls_preserved = _probe_amg_levels[0].presmoother is _original_probe_pre
except Exception as error:
    _smoother_trace_error = str(error)
else:
    _smoother_trace_error = None
finally:
    cs.say = _smoother_trace_say
_smoother_stats = _smoother_trace_state.get('smoothers', {})
check('AMG smoother tracer preserves callbacks, times pre/post phases and avoids nested wrapping',
      _smoother_trace_error is None
      and _pre_result == 'pre' and _post_result == 'post'
      and _probe_values[0] == 4.0
      and _smoother_trace_calls == ['pre', 'post']
      and _pre_calls_preserved
      and _smoother_stats.get('AMG level 0 presmoother', {}).get('calls') == 1
      and _smoother_stats.get('AMG level 0 postsmoother', {}).get('calls') == 1
      and _smoother_trace_state.get('active') is None
      and any('AMG level 0 presmoother call 1 took' in line for line in _smoother_trace_messages)
      and any('AMG level 0 postsmoother call 1 took' in line for line in _smoother_trace_messages),
      str({'error': _smoother_trace_error, 'values': _probe_values.tolist(),
           'calls': _smoother_trace_calls, 'stats': _smoother_stats,
           'messages': _smoother_trace_messages}))


_missing_smoother_trace = {'operators': {}, 'active': None}
_missing_smoother_error = None
try:
    cs.fem_traced_amg_smoothers(
        SimpleNamespace(levels=[SimpleNamespace(A=scipy_sparse.eye(1)),
                                SimpleNamespace(A=scipy_sparse.eye(1))]),
        _missing_smoother_trace)
except Exception as error:
    _missing_smoother_error = str(error)
check('AMG smoother tracer tolerates lightweight hierarchy levels without smoother hooks',
      _missing_smoother_error is None
      and _missing_smoother_trace.get('smoothers') == {}
      and _missing_smoother_trace.get('wrapped') == set(),
      str({'error': _missing_smoother_error, 'trace': _missing_smoother_trace}))

_cycle_trace_messages = []
_cycle_trace_state = {'operators': {}, 'active': None}
_cycle_restriction = scipy_sparse.csr_matrix([[1.0, 2.0, 0.0],
                                                [0.0, 1.0, 1.0]])
_cycle_prolongation = scipy_sparse.csr_matrix([[1.0, 0.0],
                                                 [0.5, 0.5],
                                                 [0.0, 1.0]])
_cycle_coarse_calls = []


def _probe_coarse_solver(A, b):
    _cycle_coarse_calls.append((A, b.copy()))
    return 2.0 * b


_cycle_hierarchy = SimpleNamespace(
    levels=[SimpleNamespace(R=_cycle_restriction.copy(),
                             P=_cycle_prolongation.copy()),
            SimpleNamespace(A=scipy_sparse.eye(2, format='csr'))],
    coarse_solver=_probe_coarse_solver)
_cycle_r_input = np.array([2.0, 3.0, 4.0])
_cycle_p_input = np.array([5.0, 7.0])
_cycle_coarse_input = np.array([11.0, 13.0])
_cycle_expected_r = _cycle_restriction @ _cycle_r_input
_cycle_expected_p = _cycle_prolongation @ _cycle_p_input
_cycle_trace_say = cs.say
_cycle_wrappers_stable = False
try:
    cs.say = lambda *words: _cycle_trace_messages.append(' '.join(str(word) for word in words))
    cs.fem_traced_amg_cycle_operations(_cycle_hierarchy, _cycle_trace_state, log_interval=1)
    _cycle_r_wrapper = _cycle_hierarchy.levels[0].R
    _cycle_p_wrapper = _cycle_hierarchy.levels[0].P
    _cycle_coarse_wrapper = _cycle_hierarchy.coarse_solver
    _cycle_r_actual = _cycle_r_wrapper @ _cycle_r_input
    _cycle_p_actual = _cycle_p_wrapper @ _cycle_p_input
    _cycle_coarse_actual = _cycle_hierarchy.coarse_solver(None, _cycle_coarse_input)
    cs.fem_traced_amg_cycle_operations(_cycle_hierarchy, _cycle_trace_state, log_interval=1)
    _cycle_wrappers_stable = (
        _cycle_hierarchy.levels[0].R is _cycle_r_wrapper
        and _cycle_hierarchy.levels[0].P is _cycle_p_wrapper
        and _cycle_hierarchy.coarse_solver is _cycle_coarse_wrapper)
except Exception as error:
    _cycle_trace_error = str(error)
else:
    _cycle_trace_error = None
finally:
    cs.say = _cycle_trace_say
_cycle_operation_stats = _cycle_trace_state.get('amg_cycle_operations', {})
check('AMG cycle tracer preserves restriction/prolongation/coarse actions and avoids nested wrapping',
      _cycle_trace_error is None
      and np.allclose(_cycle_r_actual, _cycle_expected_r)
      and np.allclose(_cycle_p_actual, _cycle_expected_p)
      and np.allclose(_cycle_coarse_actual, 2.0 * _cycle_coarse_input)
      and len(_cycle_coarse_calls) == 1
      and _cycle_wrappers_stable
      and _cycle_operation_stats.get('AMG level 0 restriction', {}).get('calls') == 1
      and _cycle_operation_stats.get('AMG level 0 prolongation', {}).get('calls') == 1
      and _cycle_operation_stats.get('AMG coarse solver', {}).get('calls') == 1
      and _cycle_trace_state.get('active') is None
      and any('AMG level 0 restriction call 1 took' in line for line in _cycle_trace_messages)
      and any('AMG level 0 prolongation call 1 took' in line for line in _cycle_trace_messages)
      and any('AMG coarse solver call 1 took' in line for line in _cycle_trace_messages),
      str({'error': _cycle_trace_error, 'stats': _cycle_operation_stats,
           'messages': _cycle_trace_messages, 'wrappers_stable': _cycle_wrappers_stable}))



_original_condense = skfem.condense
_original_pyamg = sys.modules.get('pyamg')
_original_say = cs.say
_original_fem_memory_snapshot = cs.fem_memory_snapshot
_original_amg_strength = cs.FEM_AMG_STRENGTH
_original_gmres = scipy_linalg.gmres
_original_lgmres = scipy_linalg.lgmres
_original_spsolve = scipy_linalg.spsolve
_probe_matrix = scipy_sparse.csr_matrix([[2.0, 0.0], [0.0, 2.0]])
_probe_rhs = np.array([1.0, 2.0])
_progress_messages = []
_amg_builds = []
_probe_cache = {'near_nullspace': np.ones((3, 6), dtype=float)}
_release_events = []
_release_was_freed_before_amg = []
_probe_stiffness_holder = [scipy_sparse.eye(3, format='csr')]
_probe_stiffness_ref = weakref.ref(_probe_stiffness_holder[0])

def _probe_condense(*args, **kwargs):
    _release_events.append('condense')
    return _probe_matrix, _probe_rhs, np.zeros(3), np.array([1, 2])

skfem.condense = _probe_condense

def _probe_amg_builder(*args, **kwargs):
    _release_events.append('amg')
    _release_was_freed_before_amg.append(_probe_stiffness_ref() is None)
    _amg_builds.append(dict(kwargs))
    return _ProbeAMG()

sys.modules['pyamg'] = SimpleNamespace(smoothed_aggregation_solver=_probe_amg_builder)
cs.FEM_AMG_STRENGTH = None
cs.say = lambda *words: _progress_messages.append(' '.join(str(word) for word in words))
try:
    _probe_solution = cs.solve_once(
        _probe_stiffness_holder[0], np.ones(3), np.array([0]),
        np.zeros(3), _ProbeBasis(), _probe_cache,
        on_condensed=lambda: (
            _release_events.append('released'),
            _probe_stiffness_holder.__setitem__(0, None)))
    _probe_solution_other_support = cs.solve_once(
        scipy_sparse.eye(3, format='csr'), np.ones(3), np.array([1]),
        np.zeros(3), _ProbeBasis(), _probe_cache)
    _bad_progress_messages = []
    _bad_solver_calls = []
    _bad_direct_solver_calls = []
    _probe_bad_solver_error = None
    _lgmres_calls = []
    _lgmres_solution = None
    _probe_lgmres_error = None
    sys.modules['pyamg'] = SimpleNamespace(
        smoothed_aggregation_solver=lambda *args, **kwargs: _ProbeAMG())
    cs.say = lambda *words: _bad_progress_messages.append(' '.join(str(word) for word in words))

    def misleading_gmres(matrix, rhs, **kwargs):
        _bad_solver_calls.append(kwargs)
        callback = kwargs.get('callback')
        if callback is not None:
            callback(1e-12)
        return np.array([0.5, 0.9998]), 0

    def forbidden_direct_solver(matrix, rhs):
        _bad_direct_solver_calls.append((matrix.shape, rhs.shape))
        raise AssertionError('direct fallback must not run after an unconverged Krylov result')

    scipy_linalg.gmres = misleading_gmres
    scipy_linalg.spsolve = forbidden_direct_solver
    try:
        cs.solve_once(
            scipy_sparse.eye(3, format='csr'), np.ones(3), np.array([0]),
            np.zeros(3), _ProbeBasis(), {'near_nullspace': np.ones((3, 6), dtype=float)})
    except RuntimeError as error:
        _probe_bad_solver_error = str(error)

    _lgmres_memory_snapshots = []
    cs.fem_memory_snapshot = lambda label: _lgmres_memory_snapshots.append(label)

    def staged_lgmres(matrix, rhs, **kwargs):
        _lgmres_calls.append(dict(kwargs))
        callback = kwargs.get('callback')
        if kwargs.get('x0') is None:
            if callback is not None:
                callback(np.zeros_like(rhs))
                for _ in range(5):
                    callback(np.array([0.5, 0.9998]))
            return np.array([0.5, 0.9998]), 0
        if callback is not None:
            callback(np.asarray(kwargs['x0']))
            callback(np.array([0.5, 1.0]))
        return np.array([0.5, 1.0]), 0

    scipy_linalg.lgmres = staged_lgmres
    _lgmres_dofs = np.array([0], dtype=np.int64)
    _lgmres_progress_messages = []
    cs.say = lambda *words: _lgmres_progress_messages.append(' '.join(str(word) for word in words))
    _lgmres_cache = {
        'key': _lgmres_dofs.tobytes(),
        'krylov_method': 'lgmres',
        'ml': _ProbeAMG(),
    }
    try:
        _lgmres_solution = cs.solve_once(
            scipy_sparse.eye(3, format='csr'), np.ones(3), _lgmres_dofs,
            np.zeros(3), _ProbeBasis(), _lgmres_cache)
    except RuntimeError as error:
        _probe_lgmres_error = str(error)
finally:
    skfem.condense = _original_condense
    if _original_pyamg is None:
        sys.modules.pop('pyamg', None)
    else:
        sys.modules['pyamg'] = _original_pyamg
    cs.say = _original_say
    cs.fem_memory_snapshot = _original_fem_memory_snapshot
    cs.FEM_AMG_STRENGTH = _original_amg_strength
    scipy_linalg.gmres = _original_gmres
    scipy_linalg.lgmres = _original_lgmres
    scipy_linalg.spsolve = _original_spsolve
check('LGMRES uses bounded inner/outer settings and corrects residual from the full solution',
      _probe_lgmres_error is None and _lgmres_solution is not None
      and _lgmres_solution.shape == (3,)
      and len(_lgmres_calls) == 2
      and _lgmres_calls[0].get('x0') is None
      and _lgmres_calls[0].get('maxiter') == cs.FEM_LGMRES_MAX_OUTER
      and _lgmres_calls[0].get('inner_m') == cs.FEM_LGMRES_INNER_M
      and _lgmres_calls[0].get('outer_k') == cs.FEM_LGMRES_OUTER_K
      and _lgmres_calls[0].get('rtol') == cs.FEM_KRYLOV_RTOL
      and _lgmres_calls[0].get('atol') == 0.0
      and _lgmres_calls[1].get('maxiter') == cs.FEM_LGMRES_MAX_OUTER - 5
      and _lgmres_calls[1].get('rtol') == cs.FEM_CORRECTION_RTOL
      and np.allclose(_lgmres_calls[1].get('x0'), [0.5, 0.9998])
      and _lgmres_calls[0].get('outer_v') is _lgmres_calls[1].get('outer_v')
      and np.allclose(_lgmres_solution[1:], [0.5, 1.0])
      and any('inner Krylov work <= 0/1500' in line for line in _lgmres_progress_messages)
      and any('outer cycles 5/50' in line for line in _lgmres_progress_messages)
      and any(label == 'LGMRES initial outer cycles 0/50' for label in _lgmres_memory_snapshots)
      and any(label == 'LGMRES initial outer cycles 5/50' for label in _lgmres_memory_snapshots)
      and any(label == 'LGMRES residual-correction outer cycles 0/45'
              for label in _lgmres_memory_snapshots)
      and not _bad_direct_solver_calls,
      str({'error': _probe_lgmres_error, 'calls': _lgmres_calls,
           'solution': None if _lgmres_solution is None else _lgmres_solution.tolist(),
           'progress': _lgmres_progress_messages}))

check('Krylov callback reports live CG true residual and GMRES preconditioned residual',
      _probe_solution.shape == (3,) and _probe_solution_other_support.shape == (3,)
      and any(('initial iteration 1/1500' in line or 'residual-correction iteration 1/1500' in line)
              and ('true relative residual' in line or 'preconditioned relative residual' in line)
              for line in _progress_messages),
      str(_progress_messages))
check('condensed global stiffness matrix is freed before AMG allocation',
      _release_events[:3] == ['condense', 'released', 'amg']
      and bool(_release_was_freed_before_amg) and _release_was_freed_before_amg[0] is True,
      str({'events': _release_events[:3], 'freed_before_amg': _release_was_freed_before_amg}))

check('AMG hierarchy is rebuilt when equal-count constrained DOF sets differ',
      len(_amg_builds) == 2
      and all(build.get('strength', 'missing') is None for build in _amg_builds),
      'hierarchy builds=%d for constrained sets [0] and [1]' % len(_amg_builds))
check('SciPy GMRES result with a misleading success status is rejected without a costly direct fallback',
      _probe_bad_solver_error is not None
      and 'true relative residual gate' in _probe_bad_solver_error
      and len(_bad_solver_calls) == 2
       and _bad_solver_calls[0].get('rtol') == cs.FEM_KRYLOV_RTOL
      and _bad_solver_calls[0].get('atol') == 0.0
      and _bad_solver_calls[0].get('maxiter') == 1500
       and _bad_solver_calls[1].get('rtol') == cs.FEM_CORRECTION_RTOL
       and _bad_solver_calls[1].get('maxiter') == 1499
      and _bad_solver_calls[0].get('callback_type') == 'legacy'
      and _bad_solver_calls[0].get('restart') == cs.FEM_GMRES_RESTART
      and _bad_solver_calls[1].get('restart') == cs.FEM_GMRES_RESTART
      and not _bad_direct_solver_calls
      and any('true relative residual' in line for line in _bad_progress_messages),
      str({'error': _probe_bad_solver_error, 'solver_kwargs': _bad_solver_calls,
           'direct_calls': _bad_direct_solver_calls, 'diagnostics': _bad_progress_messages}))

check('AMG bounds the coarse grid, disables the CI strength copy, and keeps symmetric smoothers',
      len(_amg_builds) == 2 and all(
          options.get('max_coarse') == cs.AMG_MAX_COARSE
          and options.get('coarse_solver') == 'pinv'
          and options.get('symmetry') == 'symmetric'
          and options.get('strength') is None
          and options.get('presmoother') == ('block_gauss_seidel', {'sweep': 'symmetric'})
          and options.get('postsmoother') == ('block_gauss_seidel', {'sweep': 'symmetric'})
          for options in _amg_builds)
      and any('level sizes=' in line and 'max_coarse=100' in line
              for line in _progress_messages)
      and any('selected GMRES' in line for line in _progress_messages),
      repr(_amg_builds) + '; ' + repr(_progress_messages))


m, end_face, _, _, _ = cantilever(t)
try:
    cs.solve_piece(m, lambda c, n: np.zeros(c.shape[1], dtype=bool), [],
                   [(end_face, [0, 0, -1], P)], 0.38)
    unsupported_model_rejected = False
except ValueError as ex:
    unsupported_model_rejected = 'rigid-body modes' in str(ex)
check('a free FE body is rejected before a singular static solve', unsupported_model_rejected)
try:
    cs.solve_piece(m, lambda c, n: np.zeros(c.shape[1], dtype=bool), [0.0],
                   [(end_face, [0, 0, -1], P)], 0.38)
    partial_support_rejected = False
except ValueError as ex:
    partial_support_rejected = 'rigid-body modes' in str(ex)
check('parting-plane normal contact alone cannot hide free in-plane rigid-body modes', partial_support_rejected)

# A supported solid must not conceal a second, disconnected, floating STEP solid.
gmsh.initialize(['', '-noenv'])
gmsh.option.setNumber('General.Terminal', 0)
gmsh.model.occ.addBox(0, 0, 0, 5, 5, 1)
gmsh.model.occ.addBox(10, 0, 0, 5, 5, 1)
gmsh.model.occ.synchronize()
fd, disconnected_step = tempfile.mkstemp(suffix='.step')
os.close(fd)
gmsh.write(disconnected_step)
gmsh.finalize()
disconnected_mesh = cs.mesh_step(disconnected_step, 1.5)
os.unlink(disconnected_step)
disconnected_bf = disconnected_mesh.boundary_facets()
disconnected_centres, _ = cs.facet_geometry(disconnected_mesh, disconnected_bf)
first_body_load = disconnected_bf[np.abs(disconnected_centres[0] - 5.0) < 1e-6]
try:
    cs.solve_piece(disconnected_mesh,
                   lambda c, n: np.abs(c[0]) < 1e-6, [],
                   [(first_body_load, [1, 0, 0], 1.0)], 0.38)
    disconnected_body_rejected = False
except ValueError as ex:
    disconnected_body_rejected = 'mesh component(s) under-supported' in str(ex)
check('a supported STEP body cannot conceal a disconnected unsupported body', disconnected_body_rejected)

oblique_vector, oblique_source = cs.load_force_direction(
    {'push': '+x', 'force_direction': [0.6, 0.0, -0.8]})
oblique_solution = cs.solve_piece(
    m, lambda p, n: np.abs(p[0]) < 1e-6, [], [(end_face, oblique_vector, 1.0)], 0.38)[0][0]
oblique_u, oblique_ib, _, _ = oblique_solution
oblique_nodes = np.unique(m.facets[:, end_face])
oblique_displacement = oblique_u[oblique_ib.nodal_dofs]
check('FE solve applies oblique X and Z force components independently of the +x patch face',
      oblique_source == 'explicit'
      and np.max(np.abs(oblique_displacement[0, oblique_nodes])) > 0
      and np.max(np.abs(oblique_displacement[2, oblique_nodes])) > 0,
      str([float(np.max(np.abs(oblique_displacement[i, oblique_nodes]))) for i in range(3)]))

# A tall sidewall gives the same -X load two distinct Z bands. The selected FE facets
# must follow the explicit z_mm coordinate rather than always using the piece midpoint.
gmsh.initialize(['', '-noenv'])
gmsh.option.setNumber('General.Terminal', 0)
gmsh.model.occ.addBox(0, 0, 0, 20, 10, 12)
gmsh.model.occ.synchronize()
fd, sidewall_step = tempfile.mkstemp(suffix='.step')
os.close(fd)
gmsh.write(sidewall_step)
gmsh.finalize()
sidewall_mesh = cs.mesh_step(sidewall_step, 1.0)
os.unlink(sidewall_step)
sidewall_bf = sidewall_mesh.boundary_facets()
sidewall_centres, _ = cs.facet_geometry(sidewall_mesh, sidewall_bf)
low_z_facets = cs.patch(sidewall_mesh, [20.0, 5.0, cs.load_patch_z({'z_mm': 2.0}, 0.0, 12.0, 0)],
                        '-x', 1.6)
high_z_facets = cs.patch(sidewall_mesh, [20.0, 5.0, cs.load_patch_z({'z_mm': 10.0}, 0.0, 12.0, 0)],
                         '-x', 1.6)
low_z_centres = sidewall_centres[2][np.isin(sidewall_bf, low_z_facets)]
high_z_centres = sidewall_centres[2][np.isin(sidewall_bf, high_z_facets)]
# Exercise the complete measured-port path against the same synthetic sidewall:
# resolve the physical port point, inherit its Z, and select only nearby load facets.
test_port_report = {
    'connector_ports': [
        {'ref': 'J10', 'kind': 'cable_exit', 'actual_point_cad_mm': [23.0, 7.0, 7.7],
         'actual_point_step_mm': [20.0, 5.0, 6.7]},
    ],
    'case_step_translation_mm': [-3.0, -2.0, -1.0],
}
test_port_spec = {'footprints': [], 'pockets': []}
port_point = cs.load_port_step({'port': 'J10'}, test_port_report)
port_xy = cs.load_at_xy({'port': 'J10'}, test_port_spec, test_port_report)
port_patch_z = cs.load_patch_z({}, 0.0, 12.0, 0, port_z=port_point[2])
port_facets = cs.patch(sidewall_mesh, port_xy + [port_patch_z], '-x', 1.6)
port_centres = sidewall_centres[2][np.isin(sidewall_bf, port_facets)]
override_z = cs.load_patch_z({'z_mm': 11.0}, 0.0, 12.0, 0, port_z=port_point[2])
override_facets = cs.patch(sidewall_mesh, port_xy + [override_z], '-x', 1.6)
override_centres = sidewall_centres[2][np.isin(sidewall_bf, override_facets)]
check('resolved port J10 selects an actual sidewall FE patch centred at its transformed STEP Z',
      port_point == [20.0, 5.0, 6.7]
      and len(port_facets) > 0 and len(port_centres) > 0
      and np.abs(port_centres - 6.7).max() < 1.6,
      str({'port': port_point, 'selected_z': port_centres}))
check('explicit z_mm moves a port-targeted FE patch away from the measured port height',
      len(override_facets) > 0 and len(override_centres) > 0
      and np.abs(override_centres - 11.0).max() < 1.6
      and not np.intersect1d(port_facets, override_facets).size,
      str({'port_z': port_centres, 'override_z': override_centres}))
check('sidewall FE patch at low explicit Z selects the lower port band',
      low_z_facets is not None and len(low_z_facets) > 0
      and len(low_z_centres) > 0 and np.abs(low_z_centres - 2.0).max() < 1.6,
      str(low_z_centres))
check('same sidewall load at high explicit Z selects a distinct upper port band',
      high_z_facets is not None and len(high_z_facets) > 0
      and len(high_z_centres) > 0 and np.abs(high_z_centres - 10.0).max() < 1.6
      and not np.intersect1d(low_z_facets, high_z_facets).size,
      str(high_z_centres))
tip = cs.patch(m, [L, b / 2, t / 2], '-x', 20.0)     # the tip's end face (a -x push lands on +x faces)
# load down (-z) on the tip face: patch picks faces by the push axis, so pick the end face directly
bf = m.boundary_facets()
c, n = cs.facet_geometry(m, bf)
end = bf[np.abs(c[0] - L) < 1e-6]
sols, nfixed, ndof = cs.solve_piece(m, lambda c, n: np.abs(c[0]) < 1e-6, [], [(end, [0, 0, -1], P)], 0.38)
u, ib, vm, area = sols[0]
ux = u[ib.nodal_dofs]
defl = np.abs(ux[2, np.unique(m.facets[:, end])]).mean() / E
I = b * t ** 3 / 12
want_d = P * L ** 3 / (3 * E * I)
cen = m.p[:, m.t].mean(axis=1)
root = (cen[0] > 2) & (cen[0] < 6)                   # past the fixed face's singular corner
s_fe = vm[root].max()
want_s = P * (L - 2) * (t / 2) / I                   # at x = 2 mm
check('tip deflection within 10 %', abs(defl - want_d) / want_d < 0.10, '%.2f mm, theory %.2f' % (defl, want_d))
check('root stress within 10 %', abs(s_fe - want_s) / want_s < 0.10, '%.1f MPa, theory %.1f' % (s_fe, want_s))
check('area of the tip face', abs(area - b * t) < 1e-6, '%.3f' % area)
check('the patch finder finds the tip face', tip is not None and len(tip) == len(end))

# the thickness rule: what it assumes (stress 1/t^2, deflection 1/t^3) and what it gives
_, _, _, d2, s2 = cantilever(2 * t)
check('twice as thick: a quarter the stress', abs(s_fe / s2 - 4) < 0.4, '%.2f x' % (s_fe / s2))
check('twice as thick: an eighth the deflection', abs(defl / d2 - 8) < 0.8, '%.2f x' % (defl / d2))

# a rib in place of thickness: the 1 mm plate with the rib rib_height() sizes for a 2 mm wall,
# under the same load, should bend no more and stress no more than the 2 mm plate
h, rw = cs.rib_height(1.0, 2.0, b, 1.0, 4.0)
check('a rib for twice the wall', h is not None and 0 < h <= 4.0, 'h %s mm, width %s' % (h, rw))
gmsh.initialize(['', '-noenv'])
gmsh.option.setNumber('General.Terminal', 0)
plate = gmsh.model.occ.addBox(0, 0, 0, L, b, t)
rib = gmsh.model.occ.addBox(0, b / 2 - rw / 2, -h, L, rw, h)
gmsh.model.occ.fuse([(3, plate)], [(3, rib)])
gmsh.model.occ.synchronize()
fd, step = tempfile.mkstemp(suffix='.step')
os.close(fd)
gmsh.write(step)
gmsh.finalize()
m = cs.mesh_step(step, 0.7)
os.unlink(step)
bf = m.boundary_facets()
c, n = cs.facet_geometry(m, bf)
end = bf[(np.abs(c[0] - L) < 1e-6) & (c[2] > 0)]          # the load on the plate's end, as before
sols = cs.solve_piece(m, lambda c, n: np.abs(c[0]) < 1e-6, [], [(end, [0, 0, -1], P)], 0.38)[0]
u, ib, vm, _ = sols[0]
dr = np.abs(u[ib.nodal_dofs][2, np.unique(m.facets[:, end])]).mean() / E
cen = m.p[:, m.t].mean(axis=1)
sr = vm[(cen[0] > 2) & (cen[0] < 6)].max()
check('ribbed: no more deflection than the thicker wall (10 %)', dr <= d2 * 1.10, '%.3f mm, 2 mm plate %.3f' % (dr, d2))
check('ribbed: no more stress than the thicker wall (15 %)', sr <= s2 * 1.15, '%.2f MPa, 2 mm plate %.2f' % (sr, s2))

# a stop: the cantilever with something 1 mm under its tip (its last 2 mm, the bottom face):
# free it falls 13.7 mm; stopped, its tip rests at 1 mm and its root carries far less
m, end, _, _, _ = cantilever(t)
under = (m.p[0] > L - 2 - 1e-6) & (np.abs(m.p[2]) < 1e-6)
sols = cs.solve_piece(m, lambda c, n: np.abs(c[0]) < 1e-6, [], [(end, [0, 0, -1], P)], 0.38,
                      modulus=E, stops=[(under, 2, -1, 1.0)])[0]
u, ib, vm, _ = sols[0]
uz = u[ib.nodal_dofs][2]
cen = m.p[:, m.t].mean(axis=1)
check('stopped: the tip rests on the stop (1 mm)', abs(-uz[under].min() - 1.0) < 1e-6, '%.4f mm' % -uz[under].min())
check('stopped: nothing goes through it', (-uz[under] <= 1.0 + 1e-6).all())
sr = vm[(cen[0] > 2) & (cen[0] < 6)].max()
check('stopped: the root carries a fraction of the free stress', sr < 0.25 * s_fe, '%.2f MPa, free %.2f' % (sr, s_fe))
sys.exit(1 if fails else 0)
