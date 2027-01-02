#!/usr/bin/env python3
"""cradl_strength.py -- how thick a CRADL case's walls must be, for its resin and the loads it meets.

    python cradl_strength.py CONFIG.json CRADL_OUT [--resin NAME] [--all] [--apply] [--size 1.4]

Each load is solved by finite elements on the printed part it lands on, at the thickness the case
has now (t0). The walls are thin panels that bend, so stress goes as 1/t^2 and deflection as 1/t^3:
the thickness the load needs is

    t = t0 * max(sqrt(stress / allowable), cbrt(deflection / limit)),  at least min_wall

for the wall parameter the load governs (back_wall, top_wall or wall). Each parameter takes the
largest any of its loads needs. The scaling is the plate's, and a wall's ribs, corners and bosses
make it only approximate, so --apply writes the thicknesses into CONFIG (rounded up to 0.1 mm), and
cradl.sh then this again confirm them; repeat until they hold (README.md).

CRADL_OUT is cradl.sh's output directory (board.json, report.json, one STEP per piece). The pieces
are in the board's frame (x = X, y = -Y, z = 0 at the board's front: cradl_case.py moves them so).
CONFIG is the case's cradl.json, read for:

  material   {"catalog": "materials/resins.json", "name": "Blu"}: the resin, a catalog entry whose
             name contains this (first match); the catalog's path is taken from where this runs, else
             from beside this script (CRADL's own catalog); its yield (or tensile) stress over safety_factor is
             the allowable, its modulus gives the deflections
  safety_factor  (3): printed resin is weaker than its coupons (layers, voids, post-cure, creep)
  poisson    (0.38): no sheet gives it; typical of cured acrylates
  min_wall   (0.8): the thinnest wall the printer and resin hold to
  wall_max   {"back_wall": 1.5, ...}: the room each wall parameter has; past it a wall stays at its
             maximum and takes ribs instead, sized so a strip of the wall (the load's patch wide)
             with one rib is as stiff and strong as the thicker wall: under the panel (back), over
             it (front), standing in from a side wall; --apply writes them to the config's 'ribs',
             cradl_case.py builds them into the skin before the reliefs are cut, so a rib steps round
             every part. A rib never takes the case past its own extent.
  rib        {"width": wall's thickness, "max": 4.0}: a rib's width and the most it may stand
  stops      [{"piece": "front", "z": [11.1, 12.7]}]: a board inside the piece, over that height (mm
             above the board's front); each wall's inner face is found where it is, its gap to the
             board's edge measured (or "gap" given): a wall pushed in by more than the gap rests on the board's edge there and goes
             no further (CRADL's direct contact, used as a support). Solved by contact iteration,
             with the chosen resin's modulus (contact is not linear: --all then scales the others
             from it, a fair guide but not a solve each)
  lip        a lip joint (cradl_case.py's 'lip'): the upper piece's rebated wall is a stop on the lip
             of the piece below, at the lip's clearance, over its height (the lip taken as rigid)
  pads       contact pads (cradl_case.py's 'pads'): each is a stop at its own gap, over its own face
  loads[].rib_along  "x" or "y": the rib's direction across a back or front panel (default: the
             board's shorter side, the shorter span)
  loads      a list of {name, piece, governs, at, push, force, radius, limit, z_mm}:
               governs: the config's wall parameter this load sizes (back_wall, top_wall, wall)
               at:     [X, Y] on the board, {"ref": "U1"} (a footprint's position), {"pocket": 0}
                       (a CRADL pocket's centre), {"port": "J10"} (a measured cable exit/mating
                       face from report.json) or {"edge": "+y"} (the middle of that side of the
                       piece, at mid-height)
               push:   "+z", "-z", "+x", "-x", "+y", "-y": the force's direction in the piece's frame;
                       it lands on the outermost faces facing against it, within radius (mm, 4) of at
               force:  N, spread evenly over that patch
               limit:  the deflection allowed at the patch, mm (the config's clear: past it the
                       part touches what it clears)
               z_mm:   optional sidewall patch-centre height in exported case coordinates (z=0 at
                       the board's front face); unset uses resolved port Z for `port REF`,
                       otherwise the piece's mid-height

Supports: each piece is held at its screw and insert holes (every face within the counterbore's
radius of a hole's axis is fixed), and rests, free to slide, on the faces where it meets the board
or the other piece (the board's back at z = -thickness, the parting plane at z = 0, facing it:
only the normal displacement is held, and only pushes towards them are realistic).

Elements: quadratic tetrahedra (scikit-fem) on a gmsh mesh of the piece's STEP. Linear elastic and
isotropic, so stress does not depend on the modulus and deflection goes as 1/E: one solve per load
gives every resin in the catalog, which --all lists. Stresses within 1.5 mm of a hole's axis region
are left out of the maximum (a fully fixed hole is stiffer than a screw is: it raises stress there
falsely).

Needs: gmsh, scikit-fem, meshio, scipy, numpy (pyamg if present). Not a substitute for printing
and breaking one: the sheets give no layer anisotropy, creep or fatigue.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

import numpy as np
from cradl_fem_memory import memory_metrics as read_fem_memory_metrics
import cradl_fem_iterate

AXES = {'x': 0, 'y': 1, 'z': 2}

AMG_MAX_COARSE = 100


def fem_amg_strength_option(mode):
    """Map the supported AMG strength mode to PyAMG's API value."""
    selected = str(mode).strip().lower()
    if selected not in ('symmetric', 'none'):
        raise ValueError('CRADL_FEM_AMG_STRENGTH must be symmetric or none')
    return None if selected == 'none' else 'symmetric'


FEM_AMG_STRENGTH = fem_amg_strength_option(
    os.environ.get('CRADL_FEM_AMG_STRENGTH', 'symmetric'))
FEM_TRUE_RESIDUAL_TOL = 1e-8
FEM_KRYLOV_RTOL = 1e-9
FEM_CORRECTION_RTOL = 1e-2
FEM_KRYLOV_MAX_ITERATIONS = 1500
FEM_GMRES_RESTART = 100
FEM_LGMRES_INNER_M = 30
FEM_LGMRES_OUTER_K = 3
if FEM_KRYLOV_MAX_ITERATIONS % FEM_LGMRES_INNER_M:
    raise ValueError('FEM LGMRES inner_m must divide the shared inner-iteration budget')
FEM_LGMRES_MAX_OUTER = FEM_KRYLOV_MAX_ITERATIONS // FEM_LGMRES_INNER_M
FEM_KRYLOV_FALLBACK_METHOD = os.environ.get('CRADL_FEM_KRYLOV_METHOD', 'gmres').strip().lower()
if FEM_KRYLOV_FALLBACK_METHOD not in ('gmres', 'lgmres'):
    raise ValueError('CRADL_FEM_KRYLOV_METHOD must be gmres or lgmres')


def fem_relative_residual(matrix, rhs, solution):
    """Return ||b - A x|| / ||b||, or infinity when the result is not finite."""
    rhs_norm = float(np.linalg.norm(rhs))
    denominator = rhs_norm if np.isfinite(rhs_norm) and rhs_norm > 0.0 else 1.0
    residual_norm = float(np.linalg.norm(rhs - matrix @ np.asarray(solution)))
    if not np.isfinite(residual_norm):
        return float('inf')
    return residual_norm / denominator


def fem_solver_converged(solve_info, true_relative_residual):
    """Require a successful Krylov status and the independently measured true residual."""
    return (solve_info == 0 and np.isfinite(true_relative_residual)
            and true_relative_residual <= FEM_TRUE_RESIDUAL_TOL)


def fem_krylov_iterations_used(method, solve_info, callback_count):
    """Conservatively account for inner Krylov work under the shared iteration budget."""
    callbacks = max(0, int(callback_count))
    if method == 'lgmres':
        # SciPy calls back at the start of each outer cycle. A successful exit therefore
        # has one final callback for the residual check after its last completed cycle.
        outer_cycles = int(solve_info) if int(solve_info) > 0 else max(0, callbacks - 1)
        return min(FEM_KRYLOV_MAX_ITERATIONS,
                   max(0, outer_cycles) * FEM_LGMRES_INNER_M)
    return min(FEM_KRYLOV_MAX_ITERATIONS, callbacks)


from cradl_resins import flat, lower, modulus_of, resins, snap_length, snap_strain, strength_of  # noqa: E402,F401  (moved; names kept here)


def load_port_step(at, report):
    """Resolve a connector port in the final case STEP coordinate frame used by FEM."""
    if not isinstance(at, dict) or 'port' not in at:
        return None
    ref = str(at['port'])
    candidates = []
    shift = report.get('case_step_translation_mm')
    if shift is not None:
        if (not isinstance(shift, (list, tuple)) or len(shift) != 3
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(float(v))
                           for v in shift)):
            raise ValueError('report.json has an invalid case_step_translation_mm')
        if report.get('case_step_translation_from') not in (None, 'assembly_step_mm'):
            raise ValueError('report.json connector translation does not start in assembly_step_mm')
        if report.get('case_step_translation_to') not in (None, 'case_step_mm'):
            raise ValueError('report.json connector translation does not end in case_step_mm')
        shift = [float(v) for v in shift]

    def finite_point(point, frame_name):
        if (not isinstance(point, (list, tuple)) or len(point) != 3
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(float(v))
                           for v in point)):
            raise ValueError('port %s has invalid %s coordinates' % (ref, frame_name))
        return [float(v) for v in point]

    def point_in_case_step(step_point, source_point, kind, item=None):
        source = None
        if source_point is not None:
            if item and item.get('source_coordinate_frame') not in (None, 'assembly_step_mm'):
                raise ValueError('port %s source point declares unexpected coordinate frame %r'
                                 % (ref, item.get('source_coordinate_frame')))
            source = finite_point(source_point, 'assembly STEP')
        if step_point is not None:
            if item and item.get('coordinate_frame') not in (None, 'case_step_mm'):
                raise ValueError('port %s STEP point declares unexpected coordinate frame %r'
                                 % (ref, item.get('coordinate_frame')))
            point = finite_point(step_point, 'case STEP')
            if source is not None and shift is not None:
                expected = [source[i] + shift[i] for i in range(3)]
                if any(abs(point[i] - expected[i]) > 0.001 for i in range(3)):
                    raise ValueError('port %s source and case STEP points disagree with the recorded translation '
                                     '(source+translation=%s, STEP=%s)' % (ref, expected, point))
        elif source is not None and shift is not None:
            point = [source[i] + shift[i] for i in range(3)]
        else:
            raise ValueError('port %s has source assembly STEP coordinates but no coordinate in the exported case STEP frame'
                             % ref)
        return point

    resolved_ports = report.get('connector_ports', [])
    if isinstance(resolved_ports, list):
        for item in resolved_ports:
            if isinstance(item, dict) and str(item.get('ref')) == ref:
                point = point_in_case_step(item.get('actual_point_step_mm'),
                                           item.get('actual_point_cad_mm'),
                                           item.get('kind', 'connector port'), item)
                candidates.append((item.get('kind', 'connector port'), point))
    # Compatibility with older per-feature records only when their source-to-STEP
    # translation is available; unframed points are never fed to a mesh solver.
    if not candidates:
        for item in report.get('cable_routes', []):
            if isinstance(item, dict) and str(item.get('ref')) == ref:
                point = point_in_case_step(item.get('actual_exit_step_mm'),
                                           item.get('actual_exit_cad_mm'), 'cable exit', item)
                candidates.append(('cable exit', point))
        for item in report.get('mating_envelopes', []):
            if isinstance(item, dict) and str(item.get('ref')) == ref:
                point = point_in_case_step(item.get('actual_face_step_mm'),
                                           item.get('actual_face_cad_mm'), 'mating face', item)
                candidates.append(('mating face', point))
    if len(candidates) != 1:
        raise ValueError('port %s must resolve to exactly one measured connector port in the case STEP frame (found %d)'
                         % (ref, len(candidates)))
    return candidates[0][1]


# Backwards-compatible name: returns final case STEP coordinates, not source CAD coordinates.
load_port_cad = load_port_step


def load_port_axis_step(at, report):
    """Return the measured unit outward normal for a connector in case STEP axes, if recorded."""
    if not isinstance(at, dict) or 'port' not in at:
        return None
    ref = str(at['port'])
    ports = report.get('connector_ports', [])
    if not isinstance(ports, list):
        raise ValueError('report.json connector_ports must be a list')
    candidates = []
    for item in ports:
        if not isinstance(item, dict) or str(item.get('ref')) != ref:
            continue
        axis = item.get('actual_outward_axis_step')
        if axis is None:
            continue
        if item.get('axis_coordinate_frame') not in (None, 'case_step_axes'):
            raise ValueError('port %s outward axis declares unexpected coordinate frame %r'
                             % (ref, item.get('axis_coordinate_frame')))
        if (not isinstance(axis, (list, tuple)) or len(axis) != 3
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(float(v))
                           for v in axis)):
            raise ValueError('port %s has invalid outward axis' % ref)
        values = [float(v) for v in axis]
        length = float(np.linalg.norm(values))
        if abs(length - 1.0) > 1e-4:
            raise ValueError('port %s outward axis is not unit length (%.6f)' % (ref, length))
        candidates.append(values)
    if len(candidates) > 1:
        raise ValueError('port %s has multiple outward-axis records' % ref)
    return candidates[0] if candidates else None


def load_port_source_cad(at, report):
    """Return the connector source assembly-STEP point for provenance, if recorded."""
    if not isinstance(at, dict) or 'port' not in at:
        return None
    ref = str(at['port'])

    def source_point(item, point, kind):
        frame = item.get('source_coordinate_frame')
        if frame not in (None, 'assembly_step_mm'):
            raise ValueError('port %s source point declares unexpected coordinate frame %r'
                             % (ref, frame))
        if (not isinstance(point, (list, tuple)) or len(point) != 3
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(float(v))
                           for v in point)):
            raise ValueError('port %s has invalid %s source coordinates' % (ref, kind))
        return [float(v) for v in point]

    candidates = []
    ports = report.get('connector_ports', [])
    if not isinstance(ports, list):
        raise ValueError('report.json connector_ports must be a list')
    for item in ports:
        if isinstance(item, dict) and str(item.get('ref')) == ref and item.get('actual_point_cad_mm') is not None:
            candidates.append(source_point(item, item['actual_point_cad_mm'], 'connector'))
    if not candidates:
        for key, coord, label in (
            ('cable_routes', 'actual_exit_cad_mm', 'cable exit'),
            ('mating_envelopes', 'actual_face_cad_mm', 'mating face'),
        ):
            records = report.get(key, [])
            if not isinstance(records, list):
                raise ValueError('report.json %s must be a list' % key)
            for item in records:
                if isinstance(item, dict) and str(item.get('ref')) == ref and item.get(coord) is not None:
                    candidates.append(source_point(item, item[coord], label))
    if len(candidates) > 1:
        raise ValueError('port %s has multiple source assembly-STEP points for provenance' % ref)
    return candidates[0] if candidates else None


def load_target_provenance(load, report):
    """Return the configured load target and measured physical port point, if any."""
    target = load.get('at')
    if isinstance(target, dict) and 'port' in target:
        port = load_port_step(target, report)
        source = load_port_source_cad(target, report)
        outward_axis = load_port_axis_step(target, report)
        return {
            'at': dict(target),
            'port_ref': str(target['port']),
            'port_outward_axis_step': [round(float(v), 6) for v in outward_axis] if outward_axis is not None else None,
            'port_outward_axis_frame': 'case_step_axes' if outward_axis is not None else None,
            'port_point_cad_mm': [round(float(v), 4) for v in source] if source is not None else None,
            'port_source_coordinate_frame': 'assembly_step_mm' if source is not None else None,
            'port_point_step_mm': [round(float(v), 4) for v in port],
            'coordinate_frame': 'case_step_mm',
        }
    return {
        'at': target, 'port_ref': None, 'port_point_cad_mm': None,
        'port_source_coordinate_frame': None,
        'port_point_step_mm': None, 'coordinate_frame': None,
        'port_outward_axis_step': None, 'port_outward_axis_frame': None,
    }


def load_at_xy(at, spec, report):
    """Resolve load X/Y to the exported case frame: X, -board-Y."""
    if isinstance(at, list) and len(at) == 2:
        return [float(at[0]), -float(at[1])]
    if isinstance(at, dict):
        if 'ref' in at:
            fp = next((item for item in spec.get('footprints', []) if item.get('ref') == at['ref']), None)
            if fp is None:
                raise ValueError('load references unknown footprint %s' % at['ref'])
            return [float(fp['pos'][0]), -float(fp['pos'][1])]
        if 'pocket' in at:
            pockets = spec.get('pockets', [])
            index = at['pocket']
            if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= len(pockets):
                raise ValueError('load references unknown pocket %r' % index)
            box = pockets[index]['box']
            return [(float(box[0]) + float(box[2])) / 2.0,
                    -(float(box[1]) + float(box[3])) / 2.0]
        if 'port' in at:
            point = load_port_step(at, report)
            return point[:2]
    raise ValueError('load location must be [X,Y], ref, pocket or a resolved port')


def load_patch_z(load, zlo, zhi, push_axis, port_z=None):
    """Resolve an optional sidewall load-patch height in the exported case coordinate frame."""
    value = load.get('z_mm')
    if value is None:
        chosen = port_z if port_z is not None else (float(zlo) + float(zhi)) / 2.0
        if chosen < float(zlo) - 1e-6 or chosen > float(zhi) + 1e-6:
            raise ValueError('resolved port Z %.4f lies outside the case piece Z range %.4f..%.4f'
                             % (chosen, zlo, zhi))
        return float(chosen)
    if push_axis == 2:
        raise ValueError('z_mm is only meaningful for sidewall loads (push +x, -x, +y or -y)')
    if (not isinstance(value, (int, float)) or isinstance(value, bool)
            or not np.isfinite(float(value))):
        raise ValueError('z_mm must be a finite number')
    value = float(value)
    if value < float(zlo) - 1e-6 or value > float(zhi) + 1e-6:
        raise ValueError('z_mm %.4f lies outside the case piece Z range %.4f..%.4f'
                         % (value, zlo, zhi))
    return value


def load_force_direction(load):
    """Resolve the applied force vector in case STEP axes; Push still selects the loaded face."""
    push = load.get('push')
    if not isinstance(push, str) or len(push) != 2 or push[1] not in AXES or push[0] not in ('+', '-'):
        raise ValueError('load push must be one of +x, -x, +y, -y, +z or -z')
    explicit = load.get('force_direction')
    if explicit is None:
        vector = np.zeros(3, dtype=float)
        vector[AXES[push[1]]] = 1.0 if push[0] == '+' else -1.0
        return vector, 'push'
    if (not isinstance(explicit, (list, tuple)) or len(explicit) != 3
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(float(v))
                       for v in explicit)):
        raise ValueError('force_direction must contain three finite case STEP XYZ components')
    vector = np.asarray([float(v) for v in explicit], dtype=float)
    length = float(np.linalg.norm(vector))
    if abs(length - 1.0) > 1e-4:
        raise ValueError('force_direction must be a unit vector (length %.6f)' % length)
    return vector, 'explicit'


def force_projection_deflection(displacement, nodes, direction, modulus=1.0):
    """Maximum patch displacement projected along the applied unit force vector."""
    vector = np.asarray(direction, dtype=float)
    if vector.shape != (3,) or not np.all(np.isfinite(vector)) or abs(float(np.linalg.norm(vector)) - 1.0) > 1e-4:
        raise ValueError('deflection projection requires a finite unit force direction')
    values = np.asarray(displacement, dtype=float)
    if values.ndim != 2 or values.shape[0] != 3:
        raise ValueError('displacement must be a 3 x vertex array')
    indices = np.asarray(nodes, dtype=int)
    if indices.size == 0 or np.any(indices < 0) or np.any(indices >= values.shape[1]):
        raise ValueError('deflection projection requires valid patch nodes')
    return float(np.max(np.abs(vector @ values[:, indices])) * float(modulus))


def needed(t0, stress, allowable, deflection, limit, min_wall):
    """the wall a load needs: a bending panel's stress goes as 1/t^2, its deflection as 1/t^3"""
    ks, kd = (stress / allowable) ** 0.5, (deflection / limit) ** (1 / 3)
    return max(t0 * max(ks, kd), min_wall), ('stress' if ks >= kd else 'deflection')


def tee(t, h, spacing, width):
    """a strip of panel, spacing wide and t thick, with one rib width wide standing h off it: its
    second moment and its section modulus (to the fibre farthest from the neutral axis)"""
    a1, a2 = spacing * t, width * h
    zc = (a1 * t / 2 + a2 * (t + h / 2)) / (a1 + a2)
    i = spacing * t ** 3 / 12 + a1 * (zc - t / 2) ** 2 + width * h ** 3 / 12 + a2 * (t + h / 2 - zc) ** 2
    return i, i / max(zc, t + h - zc)


def rib_height(t, t_need, spacing, width, h_max):
    """the shortest rib (0.1 mm steps) that makes a t-thick strip as stiff and as strong as a
    t_need-thick one, and its width: width first, widened in 0.2 mm steps to 2 t where height alone
    cannot (a tall thin rib is stiff, but its tip is the farthest fibre and over-stressed);
    (None, None) if no rib under h_max does"""
    i_need, z_need = spacing * t_need ** 3 / 12, spacing * t_need ** 2 / 6
    w = width
    while w <= max(width, 2 * t) + 1e-9:
        h = 0.1
        while h <= h_max + 1e-9:
            i, z = tee(t, h, spacing, w)
            if i >= i_need and z >= z_need:
                return round(h, 1), round(w, 1)
            h += 0.1
        w += 0.2
    return None, None


def say(*words):
    """progress, as it goes: a case takes minutes"""
    print(*words, file=sys.stderr, flush=True)


def fem_memory_snapshot(label):
    """Emit process, host-visible and discovered cgroup memory telemetry."""
    metrics = read_fem_memory_metrics()

    def mib(value):
        return 'n/a' if value is None else '%.1f MiB' % (value / (1024.0 * 1024.0))

    parts = [
        'process RSS=%s' % mib(metrics['process_rss_bytes']),
        'process peak RSS=%s' % mib(metrics['process_peak_rss_bytes']),
        'process swap=%s' % mib(metrics['process_swap_bytes']),
        'system available=%s' % mib(metrics['system_available_bytes']),
        'cgroup current=%s' % mib(metrics['cgroup_current_bytes']),
        'cgroup peak=%s' % mib(metrics['cgroup_peak_bytes']),
        'cgroup effective limit=%s' % mib(metrics['cgroup_limit_bytes']),
    ]
    if metrics['cgroup_version'] is not None:
        parts.append('cgroup v%d path=%s mount=%s' %
                     (metrics['cgroup_version'], metrics['cgroup_path'],
                      metrics['cgroup_mountpoint']))
    if metrics['cgroup_events']:
        parts.append('cgroup events=%s' % metrics['cgroup_events'])
    if metrics['cgroup_discovery_error']:
        parts.append('cgroup discovery=%s' % metrics['cgroup_discovery_error'])
    say('  FEM: memory %s: %s' % (label, '; '.join(parts)))
    return metrics


def run_fem_memory_monitored(label, operation, interval_seconds=10.0, activity=None):
    """Run a long FEM stage while emitting periodic RSS/cgroup snapshots and active work."""
    import threading

    if not callable(operation):
        raise TypeError('memory-monitored FEM operation must be callable')
    if (isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float))
            or not np.isfinite(float(interval_seconds)) or interval_seconds <= 0):
        raise ValueError('memory monitor interval must be positive and finite')
    if activity is not None and not callable(activity) and not isinstance(activity, str):
        raise TypeError('memory monitor activity must be a string or callable')
    stop = threading.Event()
    started = time.monotonic()

    def report():
        while not stop.wait(float(interval_seconds)):
            detail = activity() if callable(activity) else activity
            suffix = ' [%s]' % detail if detail else ''
            fem_memory_snapshot('%s%s running for %.0f s' %
                                (label, suffix, time.monotonic() - started))

    worker = threading.Thread(target=report, name='cradl-fem-memory-monitor', daemon=True)
    fem_memory_snapshot('%s starting' % label)
    worker.start()
    try:
        return operation()
    finally:
        stop.set()
        worker.join(timeout=max(1.0, float(interval_seconds) + 1.0))
        fem_memory_snapshot('%s finished after %.1f s' % (label, time.monotonic() - started))


def fem_traced_linear_operator(operator, label, trace, log_interval=5):
    """Wrap a sparse/LinearOperator matvec with low-volume LGMRES timing telemetry."""
    from scipy.sparse.linalg import LinearOperator

    if not isinstance(label, str) or not label.strip():
        raise ValueError('traced FEM operator label must be non-empty')
    if not isinstance(trace, dict):
        raise TypeError('traced FEM operator state must be a dictionary')
    if (isinstance(log_interval, bool) or not isinstance(log_interval, int)
            or log_interval <= 0):
        raise ValueError('FEM operator trace interval must be a positive integer')
    if not hasattr(operator, 'shape') or len(operator.shape) != 2:
        raise ValueError('traced FEM operator must have a two-dimensional shape')
    dtype = getattr(operator, 'dtype', None)
    if dtype is None:
        dtype = np.float64
    operators = trace.setdefault('operators', {})
    if not isinstance(operators, dict):
        raise ValueError('traced FEM operator state has an invalid operators map')
    stats = operators.setdefault(label, {
        'calls': 0, 'total_seconds': 0.0, 'last_seconds': 0.0, 'max_seconds': 0.0,
    })

    def matvec(vector):
        call_number = int(stats['calls']) + 1
        started = time.monotonic()
        previous = trace.get('active')
        trace['active'] = {'label': label, 'call': call_number, 'started': started}
        try:
            return operator @ vector
        finally:
            elapsed = time.monotonic() - started
            stats['calls'] = call_number
            stats['total_seconds'] += elapsed
            stats['last_seconds'] = elapsed
            stats['max_seconds'] = max(stats['max_seconds'], elapsed)
            trace['active'] = previous
            if call_number == 1 or call_number % log_interval == 0:
                say('    FEM: LGMRES %s call %d took %.1f s; total %.1f s; '
                    'mean %.1f s; max %.1f s' %
                    (label, call_number, elapsed, stats['total_seconds'],
                     stats['total_seconds'] / call_number, stats['max_seconds']))

    return LinearOperator(operator.shape, matvec=matvec, dtype=dtype)


def fem_traced_amg_smoothers(ml, trace, log_interval=10):
    """Time each non-coarse AMG pre/post smoother without changing its numerical action."""
    if not isinstance(trace, dict):
        raise TypeError('AMG smoother trace state must be a dictionary')
    if (isinstance(log_interval, bool) or not isinstance(log_interval, int)
            or log_interval <= 0):
        raise ValueError('AMG smoother trace interval must be a positive integer')
    levels = getattr(ml, 'levels', None)
    if levels is None:
        raise ValueError('AMG smoother tracing requires a hierarchy with levels')
    smoothers = trace.setdefault('smoothers', {})
    wrapped = trace.setdefault('wrapped', set())
    if not isinstance(smoothers, dict) or not isinstance(wrapped, set):
        raise ValueError('AMG smoother trace state has an invalid registry')
    for level_index, level in enumerate(levels[:-1]):
        for phase in ('presmoother', 'postsmoother'):
            label = 'AMG level %d %s' % (level_index, phase)
            marker = (id(level), phase)
            original = getattr(level, phase, None)
            if not callable(original):
                # Lightweight solver doubles need not expose PyAMG's level smoother hooks.
                continue
            if marker in wrapped:
                continue
            stats = smoothers.setdefault(label, {
                'calls': 0, 'total_seconds': 0.0, 'last_seconds': 0.0, 'max_seconds': 0.0,
            })

            def timed_smoother(A, x, b, _original=original, _stats=stats,
                               _label=label, _trace=trace):
                call_number = int(_stats['calls']) + 1
                started = time.monotonic()
                previous = _trace.get('active')
                _trace['active'] = {
                    'label': _label, 'call': call_number, 'started': started,
                }
                try:
                    return _original(A, x, b)
                finally:
                    elapsed = time.monotonic() - started
                    _stats['calls'] = call_number
                    _stats['total_seconds'] += elapsed
                    _stats['last_seconds'] = elapsed
                    _stats['max_seconds'] = max(_stats['max_seconds'], elapsed)
                    _trace['active'] = previous
                    if call_number == 1 or call_number % log_interval == 0:
                        say('    FEM: %s call %d took %.1f s; total %.1f s; '
                            'mean %.1f s; max %.1f s' %
                            (_label, call_number, elapsed, _stats['total_seconds'],
                             _stats['total_seconds'] / call_number, _stats['max_seconds']))

            setattr(level, phase, timed_smoother)
            wrapped.add(marker)
    return trace


def fem_traced_amg_cycle_operations(ml, trace, log_interval=10):
    """Time AMG restriction, prolongation and coarsest solve without changing their action."""
    from scipy.sparse.linalg import LinearOperator

    if not isinstance(trace, dict):
        raise TypeError('AMG cycle trace state must be a dictionary')
    if (isinstance(log_interval, bool) or not isinstance(log_interval, int)
            or log_interval <= 0):
        raise ValueError('AMG cycle trace interval must be a positive integer')
    levels = getattr(ml, 'levels', None)
    if levels is None:
        raise ValueError('AMG cycle tracing requires a hierarchy with levels')
    operations = trace.setdefault('amg_cycle_operations', {})
    wrapped = trace.setdefault('amg_cycle_operations_wrapped', set())
    if not isinstance(operations, dict) or not isinstance(wrapped, set):
        raise ValueError('AMG cycle trace state has an invalid registry')

    def record(label, stats, started, call_number, previous_active):
        elapsed = time.monotonic() - started
        stats['calls'] = call_number
        stats['total_seconds'] += elapsed
        stats['last_seconds'] = elapsed
        stats['max_seconds'] = max(stats['max_seconds'], elapsed)
        trace['active'] = previous_active
        if call_number == 1 or call_number % log_interval == 0:
            say('    FEM: %s call %d took %.1f s; total %.1f s; '
                'mean %.1f s; max %.1f s' %
                (label, call_number, elapsed, stats['total_seconds'],
                 stats['total_seconds'] / call_number, stats['max_seconds']))

    for level_index, level in enumerate(levels[:-1]):
        for attribute, phase in (('R', 'restriction'), ('P', 'prolongation')):
            original = getattr(level, attribute, None)
            if original is None:
                continue
            marker = (id(level), attribute)
            if marker in wrapped:
                continue
            if (not hasattr(original, 'shape') or len(original.shape) != 2
                    or not callable(getattr(original, '__matmul__', None))):
                raise ValueError('AMG level %d %s operator is not a two-dimensional matrix' %
                                 (level_index, phase))
            label = 'AMG level %d %s' % (level_index, phase)
            stats = operations.setdefault(label, {
                'calls': 0, 'total_seconds': 0.0, 'last_seconds': 0.0, 'max_seconds': 0.0,
            })
            dtype = getattr(original, 'dtype', None)
            if dtype is None:
                dtype = np.float64

            def timed_matvec(vector, _original=original, _label=label, _stats=stats):
                call_number = int(_stats['calls']) + 1
                started = time.monotonic()
                previous_active = trace.get('active')
                trace['active'] = {'label': _label, 'call': call_number, 'started': started}
                try:
                    return _original @ vector
                finally:
                    record(_label, _stats, started, call_number, previous_active)

            setattr(level, attribute, LinearOperator(original.shape, matvec=timed_matvec, dtype=dtype))
            wrapped.add(marker)

    coarse_solver = getattr(ml, 'coarse_solver', None)
    if callable(coarse_solver) and not trace.get('amg_coarse_solver_wrapped', False):
        label = 'AMG coarse solver'
        stats = operations.setdefault(label, {
            'calls': 0, 'total_seconds': 0.0, 'last_seconds': 0.0, 'max_seconds': 0.0,
        })

        def timed_coarse_solver(A, b, _original=coarse_solver, _label=label, _stats=stats):
            call_number = int(_stats['calls']) + 1
            started = time.monotonic()
            previous_active = trace.get('active')
            trace['active'] = {'label': _label, 'call': call_number, 'started': started}
            try:
                return _original(A, b)
            finally:
                record(_label, _stats, started, call_number, previous_active)

        setattr(ml, 'coarse_solver', timed_coarse_solver)
        trace['amg_coarse_solver_wrapped'] = True
    return trace


def fem_vector_free_dof_profile(free_indices, basis):
    """Count intact and partially constrained 3-component vector DOF groups."""
    split = getattr(basis, 'split_indices', None)
    if not callable(split):
        raise ValueError('FEM vector basis cannot report component DOF indices')
    components = [np.asarray(indices, dtype=np.int64) for indices in split()]
    if len(components) != 3:
        raise ValueError('FEM vector basis must expose exactly three displacement components')
    if any(indices.ndim != 1 for indices in components):
        raise ValueError('FEM vector component DOF maps must be one-dimensional')
    group_count = int(components[0].size)
    if any(indices.size != group_count for indices in components):
        raise ValueError('FEM vector component DOF maps have different scalar-group counts')
    if group_count * 3 != int(basis.N):
        raise ValueError('FEM vector component DOF maps do not cover the full basis')
    if any(indices.size and (indices.min() < 0 or indices.max() >= int(basis.N))
           for indices in components):
        raise ValueError('FEM vector component DOF map contains an out-of-range index')

    free = np.asarray(free_indices, dtype=np.int64).reshape(-1)
    if free.size and (free.min() < 0 or free.max() >= int(basis.N)):
        raise ValueError('condensed FEM free-DOF index is outside the vector basis')
    is_free = np.zeros(int(basis.N), dtype=bool)
    is_free[free] = True
    counts = np.zeros(group_count, dtype=np.uint8)
    for indices in components:
        counts += is_free[indices]
    return {
        'scalar_groups': group_count,
        'free_dofs': int(free.size),
        'complete_triplets': int(np.count_nonzero(counts == 3)),
        'two_component_groups': int(np.count_nonzero(counts == 2)),
        'one_component_groups': int(np.count_nonzero(counts == 1)),
        'fully_constrained_groups': int(np.count_nonzero(counts == 0)),
    }


def cable_tunnel_exit_region(route, piece_bbox, margin_mm=2.5):
    """Clip the verified cable-gauge corridor to a narrow band at its selected case exit wall.

    Coordinates are final case STEP XYZ. The region is a refinement/measurement window,
    not the exact tunnel solid and not a claim about the minimum remaining ligament.
    """
    if not isinstance(route, dict) or route.get('gauge_coordinate_frame') != 'case_step_mm':
        return None
    gauge = route.get('gauge_bounds_case_step_mm')
    if (not isinstance(gauge, (list, tuple)) or len(gauge) != 6
            or not all(isinstance(value, (int, float)) and not isinstance(value, bool)
                       and np.isfinite(float(value)) for value in gauge)):
        return None
    if (not isinstance(piece_bbox, (list, tuple)) or len(piece_bbox) != 6
            or not all(isinstance(value, (int, float)) and np.isfinite(float(value)) for value in piece_bbox)):
        raise ValueError('piece_bbox must contain six finite case STEP coordinates')
    if not isinstance(margin_mm, (int, float)) or not np.isfinite(float(margin_mm)) or margin_mm <= 0:
        raise ValueError('tunnel refinement margin must be a positive finite distance')
    gx0, gy0, gz0, gx1, gy1, gz1 = [float(value) for value in gauge]
    px0, py0, pz0, px1, py1, pz1 = [float(value) for value in piece_bbox]
    if gx0 >= gx1 or gy0 >= gy1 or gz0 >= gz1 or px0 >= px1 or py0 >= py1 or pz0 >= pz1:
        raise ValueError('gauge and piece bounds must have positive dimensions')
    margin = float(margin_mm)
    bounds = [
        max(px0, gx0 - margin), max(py0, gy0 - margin), max(pz0, gz0 - margin),
        min(px1, gx1 + margin), min(py1, gy1 + margin), min(pz1, gz1 + margin),
    ]
    wall = route.get('wall')
    if wall == 'right':
        bounds[0] = max(bounds[0], px1 - margin)
        bounds[3] = px1
    elif wall == 'left':
        bounds[0] = px0
        bounds[3] = min(bounds[3], px0 + margin)
    elif wall == 'top':
        bounds[1] = max(bounds[1], py1 - margin)
        bounds[4] = py1
    elif wall == 'bottom':
        bounds[1] = py0
        bounds[4] = min(bounds[4], py0 + margin)
    else:
        raise ValueError('cable route has an unknown exit wall %r' % wall)
    if any(bounds[index] >= bounds[index + 3] for index in range(3)):
        return None
    return [round(value, 6) for value in bounds]


def mesh_region_max_element_edge(mesh, region_bounds):
    """Return the longest tetra edge for cells whose centroids lie in a case-STEP box."""
    if (not isinstance(region_bounds, (list, tuple)) or len(region_bounds) != 6
            or not all(isinstance(value, (int, float)) and not isinstance(value, bool)
                       and np.isfinite(float(value)) for value in region_bounds)):
        raise ValueError('mesh region bounds must contain six finite case STEP coordinates')
    bounds = [float(value) for value in region_bounds]
    if any(bounds[axis] >= bounds[axis + 3] for axis in range(3)):
        raise ValueError('mesh region bounds must have positive dimensions')
    centroids = mesh.p[:, mesh.t].mean(axis=1)
    selected_mask = np.ones(mesh.t.shape[1], dtype=bool)
    for axis in range(3):
        selected_mask &= ((centroids[axis] >= bounds[axis]) &
                          (centroids[axis] <= bounds[axis + 3]))
    selected = np.flatnonzero(selected_mask)
    if not selected.size:
        return None
    points = mesh.p[:, mesh.t[:, selected]]
    max_edge = 0.0
    for left, right in ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)):
        edge_lengths = np.linalg.norm(points[:, left, :] - points[:, right, :], axis=0)
        if edge_lengths.size:
            max_edge = max(max_edge, float(edge_lengths.max()))
    return max_edge


def adaptive_tunnel_mesh_scale(current_scale, measured_edge_mm, target_edge_mm):
    """Back off the Gmsh Box-field size until the realized maximum tetra edge meets target."""
    values = np.asarray([current_scale, measured_edge_mm, target_edge_mm], dtype=float)
    if not np.all(np.isfinite(values)) or np.any(values <= 0):
        raise ValueError('adaptive tunnel mesh scale, measured edge and target must be positive and finite')
    if measured_edge_mm <= target_edge_mm:
        return float(current_scale)
    # Leave 10% headroom for mesh-generation variability on the next Gmsh pass.
    return float(current_scale) * 0.9 * float(target_edge_mm) / float(measured_edge_mm)


def tunnel_region_mesh_metrics(mesh, von_mises, region_bounds, target_element_mm=None,
                               resolution_bounds=None):
    """Measure corridor stress broadly and tetra-edge resolution in the refined tunnel core.

    The broad analysis window captures the stress context.  The smaller resolution window
    covers the physical gauge/exit-wall intersection and is the region whose mesh size is
    judged against the sampled ligament.
    """
    def checked_bounds(values, label):
        if not isinstance(values, (list, tuple)) or len(values) != 6:
            raise ValueError('%s must contain six case STEP coordinates' % label)
        bounds = [float(value) for value in values]
        if not np.all(np.isfinite(bounds)) or any(bounds[i] >= bounds[i + 3] for i in range(3)):
            raise ValueError('%s are invalid' % label)
        return bounds

    bounds = checked_bounds(region_bounds, 'tunnel analysis bounds')
    resolution = checked_bounds(
        resolution_bounds if resolution_bounds is not None else bounds,
        'tunnel resolution bounds')
    if any(resolution[i] < bounds[i] - 1e-6 or
           resolution[i + 3] > bounds[i + 3] + 1e-6 for i in range(3)):
        raise ValueError('tunnel resolution bounds must be inside the analysis bounds')

    def selected_elements(box):
        centroids = mesh.p[:, mesh.t].mean(axis=1)
        mask = np.ones(mesh.t.shape[1], dtype=bool)
        for axis in range(3):
            mask &= (centroids[axis] >= box[axis]) & (centroids[axis] <= box[axis + 3])
        return np.flatnonzero(mask)

    selected = selected_elements(bounds)
    resolution_selected = selected_elements(resolution)
    values = np.asarray(von_mises, dtype=float)
    if values.ndim != 1 or values.size != mesh.t.shape[1]:
        raise ValueError('tunnel region von Mises values do not match the mesh elements')
    if selected.size == 0:
        return {
            'status': 'no_elements',
            'element_count': 0,
            'resolution_element_count': int(resolution_selected.size),
            'target_element_mm': float(target_element_mm) if target_element_mm is not None else None,
            'analysis_bounds_case_step_mm': [round(value, 6) for value in bounds],
            'resolution_bounds_case_step_mm': [round(value, 6) for value in resolution],
            'analysis_coordinate_frame': 'case_step_mm',
            'max_von_mises_mpa': None,
            'max_element_edge_mm': None,
            'at_case_step_mm': None,
        }
    if not np.all(np.isfinite(values[selected])):
        raise ValueError('tunnel region von Mises values contain non-finite values')
    peak_local = int(np.argmax(values[selected]))
    peak_index = int(selected[peak_local])
    max_edge = mesh_region_max_element_edge(mesh, resolution)
    if target_element_mm is not None and (
            not isinstance(target_element_mm, (int, float)) or isinstance(target_element_mm, bool)
            or not np.isfinite(float(target_element_mm)) or float(target_element_mm) <= 0):
        raise ValueError('tunnel target element size must be positive and finite')
    return {
        'status': 'sampled_refined' if target_element_mm is not None else 'sampled_unrefined',
        'element_count': int(selected.size),
        'resolution_element_count': int(resolution_selected.size),
        'target_element_mm': float(target_element_mm) if target_element_mm is not None else None,
        'analysis_bounds_case_step_mm': [round(value, 6) for value in bounds],
        'resolution_bounds_case_step_mm': [round(value, 6) for value in resolution],
        'analysis_coordinate_frame': 'case_step_mm',
        'max_von_mises_mpa': float(values[peak_index]),
        'max_element_edge_mm': round(max_edge, 6) if max_edge is not None else None,
        'at_case_step_mm': [round(float(value), 6) for value in mesh.p[:, mesh.t].mean(axis=1)[:, peak_index]],
    }

def expand_tunnel_mesh_region(region_bounds, piece_bounds, halo_mm):
    """Expand a measurement corridor for meshing, clipped to the STEP piece bounds.

    Keep the physical analysis window separate: the extra halo gives Gmsh room to transition
    into the target element size before elements intersect the measured corridor.
    """
    def checked_bounds(values, label):
        if (not isinstance(values, (list, tuple)) or len(values) != 6
                or not all(isinstance(value, (int, float)) and not isinstance(value, bool)
                           and np.isfinite(float(value)) for value in values)):
            raise ValueError('%s must contain six finite case STEP coordinates' % label)
        bounds = [float(value) for value in values]
        if any(bounds[axis] >= bounds[axis + 3] for axis in range(3)):
            raise ValueError('%s must have positive dimensions' % label)
        return bounds

    region = checked_bounds(region_bounds, 'tunnel analysis bounds')
    piece = checked_bounds(piece_bounds, 'piece mesh bounds')
    if (not isinstance(halo_mm, (int, float)) or isinstance(halo_mm, bool)
            or not np.isfinite(float(halo_mm)) or float(halo_mm) <= 0):
        raise ValueError('tunnel mesh halo must be positive and finite')
    halo = float(halo_mm)
    expanded = [
        max(piece[0], region[0] - halo),
        max(piece[1], region[1] - halo),
        max(piece[2], region[2] - halo),
        min(piece[3], region[3] + halo),
        min(piece[4], region[4] + halo),
        min(piece[5], region[5] + halo),
    ]
    if any(expanded[axis] >= expanded[axis + 3] for axis in range(3)):
        raise ValueError('expanded tunnel mesh region does not intersect the piece bounds')
    return [round(value, 6) for value in expanded]


def tunnel_mesh_box_region(region_bounds, target_element_mm, transition_mm=None):
    """Convert case STEP bounds to Gmsh order, optionally grading the transition outside the box."""
    if (not isinstance(region_bounds, (list, tuple)) or len(region_bounds) != 6
            or not all(isinstance(value, (int, float)) and not isinstance(value, bool)
                       and np.isfinite(float(value)) for value in region_bounds)):
        raise ValueError('tunnel region bounds must contain six finite case STEP coordinates')
    bounds = [float(value) for value in region_bounds]
    if any(bounds[axis] >= bounds[axis + 3] for axis in range(3)):
        raise ValueError('tunnel region bounds must have positive dimensions')
    if (not isinstance(target_element_mm, (int, float)) or isinstance(target_element_mm, bool)
            or not np.isfinite(float(target_element_mm)) or float(target_element_mm) <= 0):
        raise ValueError('tunnel target element size must be positive and finite')
    x0, y0, z0, x1, y1, z1 = bounds
    region = ('box', x0, x1, y0, y1, z0, z1, float(target_element_mm))
    if transition_mm is None:
        return region
    if (not isinstance(transition_mm, (int, float)) or isinstance(transition_mm, bool)
            or not np.isfinite(float(transition_mm)) or float(transition_mm) <= 0):
        raise ValueError('tunnel mesh transition thickness must be positive and finite')
    return region + (float(transition_mm),)


def mesh_step(path, size, regions_fn=None, fine=None):
    """a piece's tetrahedra: size mm, or fine mm inside the regions regions_fn(bbox) returns
    (('box', x0, x1, y0, y1, z0, z1) or ('ball', x, y, z, r)): small details resolved where the
    stress gathers, coarse elsewhere"""
    import gmsh
    gmsh.initialize(['', '-noenv'])
    gmsh.option.setNumber('General.Terminal', 0)
    gmsh.option.setNumber('General.NumThreads', 4)
    gmsh.model.add('piece')
    gmsh.model.occ.importShapes(path)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber('Mesh.MeshSizeMax', size)
    regions = regions_fn(gmsh.model.getBoundingBox(-1, -1)) if (regions_fn and fine) else []
    if regions:
        ids = []
        minimum_local_size = float(fine)
        for r in regions:
            region_size = float(r[7]) if r[0] == 'box' and len(r) > 7 else float(fine)
            if not np.isfinite(region_size) or region_size <= 0:
                raise ValueError('local mesh region size must be positive and finite')
            minimum_local_size = min(minimum_local_size, region_size)
            if r[0] == 'box':
                f = gmsh.model.mesh.field.add('Box')
                for k_, v_ in zip(('XMin', 'XMax', 'YMin', 'YMax', 'ZMin', 'ZMax'), r[1:7]):
                    gmsh.model.mesh.field.setNumber(f, k_, v_)
            else:
                f = gmsh.model.mesh.field.add('Ball')
                for k_, v_ in zip(('XCenter', 'YCenter', 'ZCenter', 'Radius'), r[1:5]):
                    gmsh.model.mesh.field.setNumber(f, k_, v_)
            gmsh.model.mesh.field.setNumber(f, 'VIn', region_size)
            gmsh.model.mesh.field.setNumber(f, 'VOut', size)
            if r[0] == 'box' and len(r) > 8:
                transition_mm = float(r[8])
                if not np.isfinite(transition_mm) or transition_mm <= 0:
                    raise ValueError('local box-field transition thickness must be positive and finite')
                # A zero-thickness Box field makes a discontinuous size jump at its boundary.
                # Explicitly grade out of the refinement region instead.
                gmsh.model.mesh.field.setNumber(f, 'Thickness', transition_mm)
            ids.append(f)
        mn = gmsh.model.mesh.field.add('Min')
        gmsh.model.mesh.field.setNumbers(mn, 'FieldsList', ids)
        gmsh.model.mesh.field.setAsBackgroundMesh(mn)
        gmsh.option.setNumber('Mesh.MeshSizeExtendFromBoundary', 0)
        gmsh.option.setNumber('Mesh.MeshSizeFromPoints', 0)
        gmsh.option.setNumber('Mesh.MeshSizeFromCurvature', 0)
        gmsh.option.setNumber('Mesh.MeshSizeMin', minimum_local_size / 2)
    else:
        gmsh.option.setNumber('Mesh.MeshSizeMin', size / 5)
        gmsh.option.setNumber('Mesh.MeshSizeFromCurvature', 8)
    gmsh.option.setNumber('Mesh.Algorithm3D', 10)            # HXT
    gmsh.option.setNumber('Mesh.ElementOrder', 1)
    say('  gmsh: generating the 3D tetrahedral mesh')
    gmsh.model.mesh.generate(3)
    _, generated_elements, _ = gmsh.model.mesh.getElements(3)
    generated_count = sum(len(tags) for tags in generated_elements)
    say('  gmsh: generated %d 3D elements; writing the mesh' % generated_count)
    fd, msh = tempfile.mkstemp(suffix='.msh')
    os.close(fd)
    gmsh.option.setNumber('Mesh.MshFileVersion', 2.2)
    gmsh.write(msh)
    gmsh.finalize()
    import meshio
    from skfem import MeshTet
    mio = meshio.read(msh)
    os.unlink(msh)
    tets = np.vstack([c.data for c in mio.cells if c.type == 'tetra'])
    used = np.unique(tets)
    remap = -np.ones(len(mio.points), dtype=int)
    remap[used] = np.arange(len(used))
    return MeshTet(mio.points[used].T.copy(), remap[tets].T.copy())


def facet_geometry(m, facets):
    p = m.p[:, m.facets[:, facets]]                     # 3 x 3 x n
    c = p.mean(axis=1)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0], axis=0)
    n /= np.linalg.norm(n, axis=0) + 1e-30
    return c, n


def rigid_body_support_rank(ib, dofs):
    """Rank the constrained DOFs against the six 3D rigid-body modes.

    A static elasticity solve is not meaningful if translations or rotations remain free.
    Normalize the mode columns before measuring rank so the result is insensitive to the
    absolute STEP origin and length scale.
    """
    constrained = np.asarray(dofs, dtype=int)
    if constrained.size == 0:
        return 0
    components = np.full(ib.N, -1, dtype=int)
    all_dofs = ib.get_dofs()
    for axis, name in enumerate(('u^1', 'u^2', 'u^3')):
        components[all_dofs.all(name)] = axis
    x, y, z = ib.doflocs
    modes = np.zeros((ib.N, 6), dtype=float)
    modes[components == 0, 0] = 1.0
    modes[components == 1, 1] = 1.0
    modes[components == 2, 2] = 1.0
    modes[components == 1, 3] = -z[components == 1]
    modes[components == 2, 3] = y[components == 2]
    modes[components == 0, 4] = z[components == 0]
    modes[components == 2, 4] = -x[components == 2]
    modes[components == 0, 5] = -y[components == 0]
    modes[components == 1, 5] = x[components == 1]
    constrained_modes = modes[constrained]
    norms = np.linalg.norm(constrained_modes, axis=0)
    usable = norms > 1e-12
    if not usable.any():
        return 0
    normalized = constrained_modes[:, usable] / norms[usable]
    return int(np.linalg.matrix_rank(normalized, tol=1e-10))


def tetra_component_data(m, ib):
    """Return connected tetrahedral components and their vector-element DOF maps."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    tets = np.asarray(m.t, dtype=int)
    if tets.ndim != 2 or tets.shape[0] != 4 or tets.shape[1] == 0:
        raise ValueError('FEM mesh has no valid tetrahedral elements')
    edges = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))
    rows = np.concatenate([np.concatenate((tets[a], tets[b])) for a, b in edges])
    cols = np.concatenate([np.concatenate((tets[b], tets[a])) for a, b in edges])
    graph = coo_matrix((np.ones(rows.size, dtype=np.uint8),
                        (rows, cols)), shape=(m.p.shape[1], m.p.shape[1])).tocsr()
    count, labels = connected_components(graph, directed=False, return_labels=True)
    element_component = labels[tets[0]]
    if not np.all(labels[tets] == element_component[np.newaxis, :]):
        raise ValueError('FEM mesh tetrahedra do not map cleanly to connected components')
    # A solve may retain only a one-element basis to avoid storing quadrature fields for
    # the entire mesh.  Dofs.element_dofs is always the global, full-mesh element map.
    element_dofs = np.asarray(ib.dofs.element_dofs, dtype=int)
    if element_dofs.ndim != 2 or element_dofs.shape[1] != tets.shape[1]:
        raise ValueError('FEM vector element DOFs do not match the tetrahedral mesh')
    active_components = np.unique(element_component)
    return {
        'vertex_labels': labels,
        'element_component': element_component,
        'element_dofs': element_dofs,
        'active_components': active_components,
        'component_count': int(active_components.size),
    }


def rigid_body_component_supports(m, ib, dofs, component_data=None):
    """Check six rigid-body modes independently for every disconnected tetrahedral component."""
    component_data = component_data or tetra_component_data(m, ib)
    element_component = component_data['element_component']
    element_dofs = component_data['element_dofs']
    labels = component_data['vertex_labels']
    constrained_all = np.asarray(dofs, dtype=int)
    supports = []
    for component in component_data['active_components']:
        elements = np.flatnonzero(element_component == component)
        component_dofs = np.unique(element_dofs[:, elements])
        constrained = np.intersect1d(constrained_all, component_dofs)
        vertices = np.flatnonzero(labels == component)
        points = m.p[:, vertices]
        bounds = [float(points[axis].min()) for axis in range(3)] + [
            float(points[axis].max()) for axis in range(3)]
        supports.append({
            'component': int(component),
            'tetrahedra': int(elements.size),
            'dofs': int(component_dofs.size),
            'constrained_dofs': int(constrained.size),
            'rigid_body_rank': rigid_body_support_rank(ib, constrained),
            'bounds_case_step_mm': [round(value, 4) for value in bounds],
        })
    return supports


def elasticity_rigid_body_modes(m, ib, component_data=None):
    """Build six independent rigid translations/rotations for each disconnected mesh component.

    A single global six-vector basis is insufficient when the stiffness matrix has disconnected
    components: each component can move rigidly relative to the others before its own supports
    are applied. PyAMG needs those component-local modes in its near-nullspace.
    """
    component_data = component_data or tetra_component_data(m, ib)
    element_component = component_data['element_component']
    element_dofs = component_data['element_dofs']
    labels = component_data['vertex_labels']
    # get_dofs() without a facet selector returns boundary DOFs only.  split_indices()
    # gives the complete vector-component DOF map, including interior P2 edge DOFs.
    split_indices = ib.split_indices()
    if len(split_indices) != 3:
        raise ValueError('FEM vector basis did not split into three displacement components')
    dof_axis = np.full(ib.N, -1, dtype=np.int8)
    for axis, indices in enumerate(split_indices):
        dof_axis[np.asarray(indices, dtype=int)] = axis
    if np.any(dof_axis < 0):
        raise ValueError('FEM vector basis contains DOFs without a displacement component label')

    xyz = np.asarray(ib.doflocs, dtype=float)
    modes = np.zeros((ib.N, 6 * component_data['component_count']), dtype=float)
    for ordinal, component in enumerate(component_data['active_components']):
        elements = np.flatnonzero(element_component == component)
        component_dofs = np.unique(element_dofs[:, elements])
        vertices = np.flatnonzero(labels == component)
        center = m.p[:, vertices].mean(axis=1)
        x, y, z = xyz[:, component_dofs] - center[:, np.newaxis]
        dof0 = component_dofs[dof_axis[component_dofs] == 0]
        dof1 = component_dofs[dof_axis[component_dofs] == 1]
        dof2 = component_dofs[dof_axis[component_dofs] == 2]
        base = ordinal * 6
        modes[dof0, base + 0] = 1.0
        modes[dof1, base + 1] = 1.0
        modes[dof2, base + 2] = 1.0
        # Rotations about the component centroid: omega x (x - center).
        modes[dof1, base + 3] = -z[dof_axis[component_dofs] == 1]
        modes[dof2, base + 3] = y[dof_axis[component_dofs] == 2]
        modes[dof0, base + 4] = z[dof_axis[component_dofs] == 0]
        modes[dof2, base + 4] = -x[dof_axis[component_dofs] == 2]
        modes[dof0, base + 5] = -y[dof_axis[component_dofs] == 0]
        modes[dof1, base + 5] = x[dof_axis[component_dofs] == 1]
        columns = slice(base, base + 6)
        norms = np.linalg.norm(modes[:, columns], axis=0)
        if np.any(norms <= 1e-12) or not np.all(np.isfinite(norms)):
            raise ValueError('FEM component %d has an invalid rigid-body near-nullspace' % int(component))
        modes[:, columns] /= norms
        if np.linalg.matrix_rank(modes[component_dofs, columns], tol=1e-10) < 6:
            raise ValueError('FEM component %d does not span six independent rigid-body modes' % int(component))
    return modes

FEM_ASSEMBLY_CHUNK_ELEMENTS = 8192
FEM_STRESS_CHUNK_ELEMENTS = 8192


def fem_element_basis(basis, elements):
    """Create a bounded basis subset while retaining the original global DOF numbering."""
    from skfem import Basis
    return Basis(
        basis.mesh,
        basis.elem,
        mapping=basis.mapping,
        quadrature=basis.quadrature,
        elements=np.asarray(elements, dtype=np.int32),
        dofs=basis.dofs,
        disable_doflocs=True,
    )


def assemble_fem_stiffness(form, basis, chunk_elements=FEM_ASSEMBLY_CHUNK_ELEMENTS):
    """Assemble one global CSR stiffness matrix without all-element COO staging arrays.

    scikit-fem's normal bilinear-form path materializes every element's local matrix and COO
    coordinates together.  Restricting each temporary basis to a bounded set of elements keeps
    those staging arrays bounded while every chunk still assembles into the same global DOF space.
    """
    if (not isinstance(chunk_elements, int) or isinstance(chunk_elements, bool)
            or chunk_elements <= 0):
        raise ValueError('FEM assembly chunk size must be a positive integer')
    element_count = int(basis.mesh.nelements)
    if element_count <= 0:
        raise ValueError('FEM stiffness assembly requires at least one element')
    chunk_count = (element_count + chunk_elements - 1) // chunk_elements
    matrix = None
    for chunk_index, start in enumerate(range(0, element_count, chunk_elements), 1):
        stop = min(start + chunk_elements, element_count)
        subset = fem_element_basis(basis, np.arange(start, stop, dtype=np.int32))
        partial = form.assemble(subset)
        matrix = partial if matrix is None else matrix + partial
        if chunk_index == 1 or chunk_index % 20 == 0 or chunk_index == chunk_count:
            say('    FEM: assembled stiffness chunk %d/%d (%d/%d elements)' %
                (chunk_index, chunk_count, stop, element_count))
        del partial, subset
    if matrix is None or matrix.shape != (basis.N, basis.N):
        raise RuntimeError('chunked FEM stiffness assembly returned an invalid global matrix')
    return matrix


def fem_von_mises_element_max(basis, displacement, lam, mu,
                              chunk_elements=FEM_STRESS_CHUNK_ELEMENTS):
    """Compute per-element peak von Mises stress using bounded quadrature batches."""
    if (not isinstance(chunk_elements, int) or isinstance(chunk_elements, bool)
            or chunk_elements <= 0):
        raise ValueError('FEM stress chunk size must be a positive integer')
    element_count = int(basis.mesh.nelements)
    values = np.empty(element_count, dtype=float)
    for start in range(0, element_count, chunk_elements):
        stop = min(start + chunk_elements, element_count)
        subset = fem_element_basis(basis, np.arange(start, stop, dtype=np.int32))
        gradient = subset.interpolate(displacement).grad
        strain = 0.5 * (gradient + gradient.transpose(1, 0, 2, 3))
        trace = strain[0, 0] + strain[1, 1] + strain[2, 2]
        stress = 2 * mu * strain
        for axis in range(3):
            stress[axis, axis] += lam * trace
        von_mises = np.sqrt(
            0.5 * ((stress[0, 0] - stress[1, 1]) ** 2
                   + (stress[1, 1] - stress[2, 2]) ** 2
                   + (stress[2, 2] - stress[0, 0]) ** 2)
            + 3 * (stress[0, 1] ** 2 + stress[1, 2] ** 2 + stress[2, 0] ** 2)
        )
        values[start:stop] = von_mises.max(axis=1)
        del gradient, strain, trace, stress, von_mises, subset
    return values


def solve_piece(m, fixed_fn, planes, loads, poisson, modulus=1.0, stops=()):
    """loads: [(facets, direction vector, force)]; returns per load (u, basis, vm per element).
    stops: [(node mask over the mesh's vertices, axis, inward sign, gap)]: those nodes may move
    inward along axis by gap at most (contact with what is behind them), found by iteration"""
    from skfem import Basis, ElementTetP2, ElementVector, FacetBasis, asm, condense, LinearForm
    from skfem.models.elasticity import linear_elasticity, lame_parameters
    from scipy.sparse.linalg import spsolve
    e = ElementVector(ElementTetP2())
    if m.t.shape[1] == 0:
        raise ValueError('FEM mesh contains no tetrahedra')
    # Keep global DOF metadata and a minimal integration basis.  Quadrature basis arrays are
    # instantiated only for bounded element batches in assembly and stress postprocessing.
    ib = Basis(m, e, elements=np.array([0], dtype=np.int32))
    lam, mu = lame_parameters(modulus, poisson)           # E = 1: stresses hold for any E, u scales 1/E
    say('  FEM: assembling P2 stiffness matrix for %d tetrahedra (%d DOFs; batch=%d elements)' %
        (m.t.shape[1], ib.N, FEM_ASSEMBLY_CHUNK_ELEMENTS))
    stiffness_holder = [assemble_fem_stiffness(linear_elasticity(lam, mu), ib)]
    say('  FEM: assembled stiffness matrix (%d x %d, %d nonzeros)' %
        (stiffness_holder[0].shape[0], stiffness_holder[0].shape[1],
         stiffness_holder[0].nnz))
    fem_memory_snapshot('after global P2 stiffness assembly')
    bf = m.boundary_facets()
    c, n = facet_geometry(m, bf)
    fixed = fixed_fn(c, n)
    dofs = [ib.get_dofs(bf[fixed]).all()] if fixed.any() else []
    for z in planes:                                       # rests on: hold the normal displacement
        on = (np.abs(c[2] - z) < 0.02) & (np.abs(n[2]) > 0.95) & ~fixed
        if on.any():
            dofs.append(ib.get_dofs(bf[on]).all('u^3'))
    D = np.unique(np.concatenate(dofs)) if dofs else np.array([], dtype=int)
    component_data = tetra_component_data(m, ib)
    component_supports = rigid_body_component_supports(m, ib, D, component_data)
    support_summary = ', '.join('component %d: %d/6 (%d/%d constrained DOFs), bounds %s' %
                                (item['component'], item['rigid_body_rank'],
                                 item['constrained_dofs'], item['dofs'],
                                 item['bounds_case_step_mm'])
                                for item in component_supports)
    say('  supports: %d fixed boundary facets, %d constrained DOFs; %d mesh component(s): %s' %
        (int(fixed.sum()), len(D), len(component_supports), support_summary))
    unsupported = [item for item in component_supports if item['rigid_body_rank'] < 6]
    if unsupported:
        raise ValueError('FEM boundary conditions leave %d mesh component(s) under-supported (%s); '
                         'each component must constrain all six rigid-body modes' %
                         (len(unsupported), '; '.join(
                             'component %d has rank %d/6' %
                             (item['component'], item['rigid_body_rank']) for item in unsupported)))
    near_nullspace = elasticity_rigid_body_modes(m, ib, component_data)
    say('  FEM: prepared %d component-local rigid-body modes for %d disconnected component(s)' %
        (near_nullspace.shape[1], component_data['component_count']))
    cache = {'near_nullspace': near_nullspace}
    out = []
    loads = list(loads)
    for load_index, (facets, direction, force) in enumerate(loads):
        fb = FacetBasis(m, e, facets=facets)
        area = asm(LinearForm(lambda v, w: v + 0 * w.x[0]), FacetBasis(m, ElementTetP2(), facets=facets)).sum()
        t = np.asarray(direction, dtype=float) * force / area

        @LinearForm
        def traction(v, w):
            return t[0] * v.value[0] + t[1] * v.value[1] + t[2] * v.value[2]
        f = asm(traction, fb)
        say('  a load: %d dofs' % ib.N)
        active = np.zeros(0, dtype=int)
        xfix = np.zeros(ib.N)
        for it in range(8 if stops else 1):              # contact: fix what went through, solve again
            release_stiffness = None
            if not stops and load_index == len(loads) - 1:
                release_stiffness = lambda: stiffness_holder.__setitem__(0, None)
            u = solve_once(stiffness_holder[0], f, np.union1d(D, active), xfix, ib, cache,
                           on_condensed=release_stiffness)
            new = []
            for mask, ax, sign, gap in stops:
                nodes = np.where(mask)[0]
                dofs = ib.nodal_dofs[ax, nodes]
                gap = np.broadcast_to(np.asarray(gap, dtype=float), dofs.shape)
                hit = sign * u[dofs] > gap + 1e-9
                over = dofs[hit]
                xfix[over] = sign * gap[hit]
                new.append(over)
            new = np.setdiff1d(np.concatenate(new) if new else np.zeros(0, dtype=int), active)
            if len(new) == 0:
                break
            active = np.union1d(active, new)
            say('    contact: %d dofs resting' % len(active))
        vm = fem_von_mises_element_max(ib, u, lam, mu)
        out.append((u, ib, vm, area))
    return out, int(fixed.sum()), int(ib.N)


def amg_candidate_diagnostics(B):
    """Measure the rank and conditioning of candidate modes after Dirichlet elimination."""
    values = np.asarray(B, dtype=float)
    if values.ndim != 2 or not np.all(np.isfinite(values)):
        raise ValueError('AMG near-nullspace candidates must be a finite matrix')
    gram = values.T @ values
    gram = 0.5 * (gram + gram.T)
    eigenvalues = np.linalg.eigvalsh(gram)
    largest = float(max(eigenvalues[-1], 0.0)) if eigenvalues.size else 0.0
    tolerance = np.finfo(float).eps * max(values.shape, default=1) * largest
    positive = eigenvalues[eigenvalues > tolerance]
    rank = int(positive.size)
    condition = float(np.sqrt(largest / positive[0])) if rank and largest > 0 else float('inf')
    return {'rows': int(values.shape[0]), 'columns': int(values.shape[1]), 'rank': rank,
            'smallest_gram_eigenvalue': float(eigenvalues[0]) if eigenvalues.size else 0.0,
            'largest_gram_eigenvalue': largest, 'condition': condition}


def amg_coarse_diagnostics(matrix):
    """Measure symmetry and inertia of a small Galerkin coarse operator."""
    dense = np.asarray(matrix.toarray() if hasattr(matrix, 'toarray') else matrix, dtype=float)
    if dense.ndim != 2 or dense.shape[0] != dense.shape[1] or not np.all(np.isfinite(dense)):
        raise ValueError('AMG coarse operator must be a finite square matrix')
    norm = float(np.linalg.norm(dense))
    symmetry_defect = float(np.linalg.norm(dense - dense.T) /
                            max(norm, np.finfo(float).tiny))
    eigenvalues = np.linalg.eigvalsh(0.5 * (dense + dense.T))
    scale = float(np.max(np.abs(eigenvalues))) if eigenvalues.size else 0.0
    tolerance = np.finfo(float).eps * max(dense.shape[0], 1) * scale
    positive = int(np.count_nonzero(eigenvalues > tolerance))
    negative = int(np.count_nonzero(eigenvalues < -tolerance))
    zero = int(eigenvalues.size - positive - negative)
    return {'size': int(dense.shape[0]), 'symmetry_defect': symmetry_defect,
            'minimum_eigenvalue': float(eigenvalues[0]) if eigenvalues.size else 0.0,
            'maximum_eigenvalue': float(eigenvalues[-1]) if eigenvalues.size else 0.0,
            'positive_eigenvalues': positive, 'negative_eigenvalues': negative,
            'near_zero_eigenvalues': zero, 'positive_definite': positive == dense.shape[0]}


def amg_preconditioner_diagnostics(ml, size):
    """Probe the actual V-cycle for symmetry and positive quadratic forms."""
    preconditioner = ml.aspreconditioner(cycle='V')
    rng = np.random.default_rng(0x435241444C)
    first = rng.standard_normal(size)
    second = rng.standard_normal(size)
    first_image = np.asarray(preconditioner @ first, dtype=float)
    second_image = np.asarray(preconditioner @ second, dtype=float)
    first_cross = float(first @ second_image)
    second_cross = float(second @ first_image)
    denominator = max(abs(first_cross), abs(second_cross), np.finfo(float).tiny)
    first_quadratic = float(first @ first_image / (first @ first))
    second_quadratic = float(second @ second_image / (second @ second))
    return {'symmetry_defect': float(abs(first_cross - second_cross) / denominator),
            'minimum_rayleigh_quotient': float(min(first_quadratic, second_quadratic)),
            'finite': bool(np.all(np.isfinite(first_image)) and np.all(np.isfinite(second_image)))}


def select_amg_krylov_method(symmetric_smoothing, candidates, coarse, probe,
                             fallback_method=FEM_KRYLOV_FALLBACK_METHOD):
    """Select CG only for measured SPD compatibility; otherwise use the configured GMRES variant."""
    if fallback_method not in ('gmres', 'lgmres'):
        raise ValueError('FEM Krylov fallback must be gmres or lgmres')
    return 'cg' if (
        bool(symmetric_smoothing)
        and candidates['rank'] == candidates['columns']
        and coarse is not None and coarse['positive_definite']
        and coarse['symmetry_defect'] <= 1e-10
        and probe['finite'] and probe['symmetry_defect'] <= 1e-8
        and probe['minimum_rayleigh_quotient'] > 0.0
    ) else fallback_method


def solve_once(K, f, D, xfix, ib, cache, on_condensed=None):
    """K u = f with u[D] = xfix[D]: algebraic multigrid (pyamg, with elasticity's rigid-body modes
    as its near-nullspace; built once per set of fixed dofs) else a direct solve"""
    from skfem import condense
    from scipy.sparse.linalg import cg, gmres, lgmres, spsolve
    try:
        import pyamg
    except ImportError:
        pyamg = None
    fem_memory_snapshot('before Dirichlet condensation')
    A, b, x, I = condense(K, f, x=xfix, D=D)
    fem_memory_snapshot('after Dirichlet condensation')
    if on_condensed is not None:
        on_condensed()
        K = None
        fem_memory_snapshot('after releasing original stiffness matrix')
    sol = None
    iterate_checkpoint_dir = os.environ.get('CRADL_FEM_ITERATE_CHECKPOINT_DIR')
    iterate_restore_dir = os.environ.get('CRADL_FEM_ITERATE_RESTORE_DIR')
    iterate_metadata = None
    iterate_system_hash = None
    if iterate_checkpoint_dir or iterate_restore_dir:
        try:
            iterate_metadata = json.loads(
                os.environ.get('CRADL_FEM_ITERATE_CHECKPOINT_METADATA', '{}'))
            if not isinstance(iterate_metadata, dict):
                raise ValueError('iterate checkpoint identity metadata must be an object')
            # Canonicalize the condensed matrix once, then reuse this CSR storage for
            # fingerprinting and AMG construction rather than allocating another copy.
            A = A.tocsr(copy=False)
            if not getattr(A, 'has_canonical_format', False):
                A.sum_duplicates()
                A.sort_indices()
            iterate_system_hash = cradl_fem_iterate.system_fingerprint(A, b)
            say('    FEM: restart system fingerprint ready (%s)' % iterate_system_hash[:16])
        except (OSError, TypeError, ValueError) as error:
            say('    FEM: iterate checkpoint disabled; could not fingerprint the condensed system: %s'
                % error)
            iterate_checkpoint_dir = None
            iterate_restore_dir = None
            iterate_metadata = None
            iterate_system_hash = None
    if pyamg is not None:
        block_profile = fem_vector_free_dof_profile(I, ib)
        say('    FEM: condensed vector DOFs: %d complete 3-component groups; '
            '%d partial (%d one-component, %d two-component); %d fully constrained groups' %
            (block_profile['complete_triplets'],
             block_profile['one_component_groups'] + block_profile['two_component_groups'],
             block_profile['one_component_groups'], block_profile['two_component_groups'],
             block_profile['fully_constrained_groups']))
        # Equal numbers of constrained DOFs do not imply equal free-DOF matrices. In particular,
        # contact iterations for different loads can constrain different nodes with the same count.
        # Cache the hierarchy against the exact constrained index set, not just its cardinality.
        key = np.asarray(D, dtype=np.int64).tobytes()
        if cache.get('key') != key:
            B = np.asarray(cache.get('near_nullspace'), dtype=float)
            if B.ndim != 2 or B.shape[0] != ib.N or B.shape[1] < 6:
                raise ValueError('FEM AMG requires component-local rigid-body near-nullspace modes')
            strength_label = ('all nonzero entries strong (no strength graph allocation)'
                              if FEM_AMG_STRENGTH is None else FEM_AMG_STRENGTH)
            say('    FEM: building algebraic multigrid hierarchy for %d free DOFs '
                '(%d near-nullspace modes; strength=%s)' %
                (A.shape[0], B.shape[1], strength_label))
            amg_started = time.monotonic()
            cache['ml'] = run_fem_memory_monitored(
                'AMG hierarchy construction',
                lambda: pyamg.smoothed_aggregation_solver(
                    A.tocsr(), B=B[I], symmetry='symmetric', strength=FEM_AMG_STRENGTH,
                    max_coarse=AMG_MAX_COARSE, coarse_solver='pinv',
                    presmoother=('block_gauss_seidel', {'sweep': 'symmetric'}),
                    postsmoother=('block_gauss_seidel', {'sweep': 'symmetric'}),
                ))
            cache['key'] = key
            cache['lgmres_trace'] = None
            level_sizes = [int(level.A.shape[0])
                           for level in getattr(cache['ml'], 'levels', ())]
            say('    FEM: multigrid hierarchy ready (%.1f s; level sizes=%s; max_coarse=%d)' %
                (time.monotonic() - amg_started, level_sizes, AMG_MAX_COARSE))
            cache['candidates'] = amg_candidate_diagnostics(B[I])
            say('    FEM: constrained AMG candidates rank=%d/%d; Gram eigenvalues %.3e..%.3e; '
                'condition=%.3e' % (
                    cache['candidates']['rank'], cache['candidates']['columns'],
                    cache['candidates']['smallest_gram_eigenvalue'],
                    cache['candidates']['largest_gram_eigenvalue'],
                    cache['candidates']['condition']))
            coarse_matrix = cache['ml'].levels[-1].A
            cache['coarse'] = (amg_coarse_diagnostics(coarse_matrix)
                               if coarse_matrix.shape[0] <= AMG_MAX_COARSE else None)
            if cache['coarse'] is not None:
                say('    FEM: coarse operator n=%d; symmetry defect=%.3e; eigenvalue range '
                    '[%.3e, %.3e]; inertia +%d/-%d/0=%d' % (
                        cache['coarse']['size'], cache['coarse']['symmetry_defect'],
                        cache['coarse']['minimum_eigenvalue'],
                        cache['coarse']['maximum_eigenvalue'],
                        cache['coarse']['positive_eigenvalues'],
                        cache['coarse']['negative_eigenvalues'],
                        cache['coarse']['near_zero_eigenvalues']))
            cache['symmetric_smoothing'] = bool(
                getattr(cache['ml'], 'symmetric_smoothing', False))
            probe_started = time.monotonic()
            cache['preconditioner_probe'] = amg_preconditioner_diagnostics(cache['ml'], A.shape[0])
            say('    FEM: V-cycle probe %.1f s; symmetric_smoothing=%s; symmetry defect=%.3e; '
                'minimum Rayleigh quotient=%.3e; finite=%s' % (
                    time.monotonic() - probe_started, cache['symmetric_smoothing'],
                    cache['preconditioner_probe']['symmetry_defect'],
                    cache['preconditioner_probe']['minimum_rayleigh_quotient'],
                    cache['preconditioner_probe']['finite']))
            cache['krylov_method'] = select_amg_krylov_method(
                cache['symmetric_smoothing'], cache['candidates'],
                cache['coarse'], cache['preconditioner_probe'])
            say('    FEM: selected %s based on candidate rank, coarse inertia and V-cycle probes' %
                cache['krylov_method'].upper())
        resid = []
        solve_started = time.monotonic()
        phase_iteration = [0]
        lgmres_phase_max_outer = [FEM_LGMRES_MAX_OUTER]
        progress_base = np.zeros_like(b)
        solver_phase = ['initial']

        krylov_method = cache.get('krylov_method', 'cg')
        lgmres_outer_v = []
        lgmres_resume_solution = None
        lgmres_resume_cycles = 0
        lgmres_checkpoint_solver = {
            'method': 'lgmres',
            'rtol': float(FEM_KRYLOV_RTOL),
            'atol': 0.0,
            'inner_m': FEM_LGMRES_INNER_M,
            'outer_k': FEM_LGMRES_OUTER_K,
            'max_inner_iterations': FEM_KRYLOV_MAX_ITERATIONS,
        }
        if krylov_method == 'lgmres' and iterate_restore_dir and iterate_metadata:
            try:
                restore_identity = {
                    key: value for key, value in iterate_metadata.items() if key != 'attempt'
                }
                restored_iterate = cradl_fem_iterate.load_checkpoint(
                    iterate_restore_dir, restore_identity, lgmres_checkpoint_solver,
                    iterate_system_hash, attempt_before=int(iterate_metadata['attempt']))
                restored_cycles = int(restored_iterate['completed_outer_cycles'])
                if not 0 < restored_cycles < FEM_LGMRES_MAX_OUTER:
                    raise ValueError('saved LGMRES iteration count leaves no remaining budget')
                restored_residual = fem_relative_residual(A, b, restored_iterate['solution'])
                saved_residual = float(restored_iterate['true_relative_residual'])
                if (not np.isfinite(restored_residual)
                        or abs(restored_residual - saved_residual)
                        > max(1e-12, abs(saved_residual) * 1e-5)):
                    raise ValueError('saved iterate true residual does not match the rebuilt system')
                lgmres_resume_solution = restored_iterate['solution']
                lgmres_outer_v = restored_iterate['outer_v']
                lgmres_resume_cycles = restored_cycles
                say('    FEM: restored LGMRES iterate after %d outer cycles '
                    '(inner work %d/%d; true relative residual %.3e; %d augmentation directions); '
                    'the rebuilt condensed matrix and RHS fingerprint match.' % (
                        lgmres_resume_cycles, lgmres_resume_cycles * FEM_LGMRES_INNER_M,
                        FEM_KRYLOV_MAX_ITERATIONS, restored_residual, len(lgmres_outer_v)))
            except (OSError, ValueError, TypeError, KeyError) as error:
                say('    FEM: prior LGMRES iterate rejected (%s); restarting this level from zero.'
                    % error)
                lgmres_resume_solution = None
                lgmres_resume_cycles = 0
                lgmres_outer_v = []
        elif iterate_restore_dir:
            say('    FEM: prior LGMRES iterate not eligible for the selected solver; starting fresh.')

        def report_krylov_progress(xk):
            phase_iteration[0] += 1
            current_iteration = phase_iteration[0]
            if krylov_method == 'lgmres':
                # SciPy invokes this callback before each outer cycle, not after each
                # inner GMRES step. xk is the complete current solution (including x0).
                if solver_phase[0] == 'initial':
                    completed_cycles = lgmres_resume_cycles + max(0, current_iteration - 1)
                    displayed_limit = FEM_LGMRES_MAX_OUTER
                else:
                    completed_cycles = max(0, current_iteration - 1)
                    displayed_limit = lgmres_phase_max_outer[0]
                report_resume_cycles = (
                    lgmres_resume_cycles if solver_phase[0] == 'initial' else 0)
                if cradl_fem_iterate.should_report_outer_cycle(
                        completed_cycles, report_resume_cycles):
                    work = min(FEM_KRYLOV_MAX_ITERATIONS,
                               completed_cycles * FEM_LGMRES_INNER_M)
                    true_residual = fem_relative_residual(A, b, np.asarray(xk))
                    say('    FEM: LGMRES %s outer cycles %d/%d; inner Krylov work <= %d/%d; '
                        'true relative residual %.3e; elapsed %.1f s' %
                        (solver_phase[0], completed_cycles, displayed_limit,
                         work, FEM_KRYLOV_MAX_ITERATIONS, true_residual,
                         time.monotonic() - solve_started))
                    fem_memory_snapshot(
                        'LGMRES %s outer cycles %d/%d' %
                        (solver_phase[0], completed_cycles, displayed_limit))
                    if (solver_phase[0] == 'initial' and iterate_checkpoint_dir
                            and iterate_metadata and completed_cycles > lgmres_resume_cycles
                            and completed_cycles < FEM_LGMRES_MAX_OUTER
                            and cradl_fem_iterate.should_checkpoint_outer_cycle(
                                completed_cycles, lgmres_resume_cycles)
                            and np.isfinite(true_residual)
                            and true_residual > FEM_KRYLOV_RTOL):
                        try:
                            manifest = cradl_fem_iterate.write_checkpoint(
                                iterate_checkpoint_dir, np.asarray(xk), lgmres_outer_v,
                                iterate_metadata, lgmres_checkpoint_solver,
                                iterate_system_hash, completed_cycles, true_residual)
                            say('    FEM: LGMRES iterate snapshot saved at outer cycle %d '
                                '(%.3e residual; %d augmentation directions; payload %s).' % (
                                    completed_cycles, true_residual,
                                    manifest['outer_v_count'], manifest['checkpoint_file']))
                        except (OSError, TypeError, ValueError) as error:
                            say('    FEM: LGMRES iterate snapshot could not be saved: %s' % error)
            elif current_iteration == 1 or current_iteration % 10 == 0:
                if np.isscalar(xk):
                    # SciPy GMRES callback_type='legacy' reports the preconditioned residual norm.
                    say('    FEM: %s %s iteration %d/%d; preconditioned relative residual %.3e; elapsed %.1f s'
                        % (krylov_method.upper(), solver_phase[0], current_iteration,
                           FEM_KRYLOV_MAX_ITERATIONS, float(xk),
                           time.monotonic() - solve_started))
                else:
                    true_residual = fem_relative_residual(A, b, progress_base + np.asarray(xk))
                    say('    FEM: %s %s iteration %d/%d; true relative residual %.3e; elapsed %.1f s'
                        % (krylov_method.upper(), solver_phase[0], current_iteration,
                           FEM_KRYLOV_MAX_ITERATIONS, true_residual,
                           time.monotonic() - solve_started))

        preconditioner = cache['ml'].aspreconditioner(cycle='V')
        if krylov_method == 'lgmres':
            lgmres_trace = cache.get('lgmres_trace')
            if lgmres_trace is None:
                lgmres_trace = {
                    'operators': {}, 'smoothers': {}, 'wrapped': set(),
                    'amg_cycle_operations': {}, 'amg_cycle_operations_wrapped': set(),
                    'active': None,
                }
                cache['lgmres_trace'] = lgmres_trace
            else:
                lgmres_trace['operators'] = {}
                lgmres_trace['active'] = None
                for stats in lgmres_trace['smoothers'].values():
                    stats.update({'calls': 0, 'total_seconds': 0.0,
                                  'last_seconds': 0.0, 'max_seconds': 0.0})
                for stats in lgmres_trace.setdefault('amg_cycle_operations', {}).values():
                    stats.update({'calls': 0, 'total_seconds': 0.0,
                                  'last_seconds': 0.0, 'max_seconds': 0.0})
            fem_traced_amg_smoothers(cache['ml'], lgmres_trace)
            fem_traced_amg_cycle_operations(cache['ml'], lgmres_trace)

            def lgmres_activity():
                active = lgmres_trace.get('active')
                if active:
                    return '%s call %d active %.1f s' % (
                        active['label'], active['call'], time.monotonic() - active['started'])
                return 'SciPy inner GMRES / orthogonalization'

            lgmres_matrix = fem_traced_linear_operator(A, 'A matvec', lgmres_trace)
            lgmres_preconditioner = fem_traced_linear_operator(
                preconditioner, 'AMG V-cycle', lgmres_trace)
            remaining_outer = FEM_LGMRES_MAX_OUTER - lgmres_resume_cycles
            say('    FEM: starting LGMRES (rtol=%.0e, true residual gate=%.0e, '
                'inner budget=%d, inner_m=%d, outer cycles remaining=%d/%d, outer_k=%d, '
                'resume cycles=%d)' %
                (FEM_KRYLOV_RTOL, FEM_TRUE_RESIDUAL_TOL,
                 FEM_KRYLOV_MAX_ITERATIONS, FEM_LGMRES_INNER_M,
                 remaining_outer, FEM_LGMRES_MAX_OUTER, FEM_LGMRES_OUTER_K,
                 lgmres_resume_cycles))
            s1, solve_info = run_fem_memory_monitored(
                'LGMRES initial solve',
                lambda: lgmres(
                    lgmres_matrix, b, x0=lgmres_resume_solution, M=lgmres_preconditioner,
                    rtol=FEM_KRYLOV_RTOL, atol=0.0,
                    maxiter=remaining_outer,
                    inner_m=FEM_LGMRES_INNER_M, outer_k=FEM_LGMRES_OUTER_K,
                    outer_v=lgmres_outer_v, callback=report_krylov_progress),
                activity=lgmres_activity)
            additional_iterations = fem_krylov_iterations_used(
                'lgmres', solve_info, phase_iteration[0])
            iterations_used = min(
                FEM_KRYLOV_MAX_ITERATIONS,
                lgmres_resume_cycles * FEM_LGMRES_INNER_M + additional_iterations)
            say('    FEM: LGMRES initial solve returned (outer cycles=%d, inner Krylov work <= %d/%d, '
                'info=%s, true relative residual=%.3e, required <= %.1e, elapsed %.1f s)' %
                (iterations_used // FEM_LGMRES_INNER_M, iterations_used,
                 FEM_KRYLOV_MAX_ITERATIONS, solve_info, fem_relative_residual(A, b, s1),
                 FEM_TRUE_RESIDUAL_TOL, time.monotonic() - solve_started))
            for label, stats in lgmres_trace['operators'].items():
                if stats['calls']:
                    say('    FEM: LGMRES %s summary: %d calls; %.1f s total; %.1f s mean; %.1f s max' %
                        (label, stats['calls'], stats['total_seconds'],
                         stats['total_seconds'] / stats['calls'], stats['max_seconds']))
            for label, stats in lgmres_trace['smoothers'].items():
                if stats['calls']:
                    say('    FEM: %s summary: %d calls; %.1f s total; %.1f s mean; %.1f s max' %
                        (label, stats['calls'], stats['total_seconds'],
                         stats['total_seconds'] / stats['calls'], stats['max_seconds']))
            for label, stats in lgmres_trace['amg_cycle_operations'].items():
                if stats['calls']:
                    say('    FEM: %s summary: %d calls; %.1f s total; %.1f s mean; %.1f s max' %
                        (label, stats['calls'], stats['total_seconds'],
                         stats['total_seconds'] / stats['calls'], stats['max_seconds']))
        else:
            iterative_solver = cg if krylov_method == 'cg' else gmres
            solver_options = ({'callback_type': 'legacy', 'restart': FEM_GMRES_RESTART}
                             if krylov_method == 'gmres' else {})
            say('    FEM: starting %s solve (rtol=%.0e, true residual gate=%.0e, '
                'maxiter=%d, restart=%s)' %
                (krylov_method.upper(), FEM_KRYLOV_RTOL, FEM_TRUE_RESIDUAL_TOL,
                 FEM_KRYLOV_MAX_ITERATIONS,
                 FEM_GMRES_RESTART if krylov_method == 'gmres' else 'n/a'))
            s1, solve_info = iterative_solver(
                A, b, M=preconditioner, rtol=FEM_KRYLOV_RTOL, atol=0.0,
                maxiter=FEM_KRYLOV_MAX_ITERATIONS,
                callback=report_krylov_progress, **solver_options)
            iterations_used = fem_krylov_iterations_used(
                krylov_method, solve_info, phase_iteration[0])
            say('    FEM: %s initial solve returned (iterations=%d, info=%s, '
                'true relative residual=%.3e, required <= %.1e, elapsed %.1f s)' %
                (krylov_method.upper(), iterations_used, solve_info,
                 fem_relative_residual(A, b, s1), FEM_TRUE_RESIDUAL_TOL,
                 time.monotonic() - solve_started))
        true_relative_residual = fem_relative_residual(A, b, s1)

        # Krylov recurrences can drift slightly from a freshly recomputed b - A x.
        # A correction always shares the original global inner-iteration budget.
        if solve_info == 0 and np.isfinite(true_relative_residual) and (
                true_relative_residual > FEM_TRUE_RESIDUAL_TOL
                and iterations_used < FEM_KRYLOV_MAX_ITERATIONS):
            remaining_iterations = FEM_KRYLOV_MAX_ITERATIONS - iterations_used
            phase_iteration[0] = 0
            solver_phase[0] = 'residual-correction'
            say('    FEM: true residual %.3e remains above %.1e; solving residual correction '
                '(rtol=%.0e, remaining inner-iteration budget=%d)' %
                (true_relative_residual, FEM_TRUE_RESIDUAL_TOL,
                 FEM_CORRECTION_RTOL, remaining_iterations))
            if krylov_method == 'lgmres':
                remaining_outer = remaining_iterations // FEM_LGMRES_INNER_M
                if remaining_outer:
                    lgmres_phase_max_outer[0] = remaining_outer
                    correction, correction_info = run_fem_memory_monitored(
                        'LGMRES residual correction',
                        lambda: lgmres(
                            lgmres_matrix, b, x0=s1, M=lgmres_preconditioner,
                            rtol=FEM_CORRECTION_RTOL, atol=0.0,
                            maxiter=remaining_outer,
                            inner_m=FEM_LGMRES_INNER_M, outer_k=FEM_LGMRES_OUTER_K,
                            outer_v=lgmres_outer_v, callback=report_krylov_progress),
                        activity=lgmres_activity)
                    correction_iterations = fem_krylov_iterations_used(
                        'lgmres', correction_info, phase_iteration[0])
                    s1 = correction
                    iterations_used += correction_iterations
                    solve_info = correction_info
            else:
                residual_rhs = b - A @ s1
                progress_base = np.asarray(s1, dtype=float)
                correction, correction_info = iterative_solver(
                    A, residual_rhs, M=preconditioner, rtol=FEM_CORRECTION_RTOL, atol=0.0,
                    maxiter=remaining_iterations, callback=report_krylov_progress,
                    **solver_options)
                correction_iterations = fem_krylov_iterations_used(
                    krylov_method, correction_info, phase_iteration[0])
                s1 = s1 + correction
                iterations_used += correction_iterations
                solve_info = correction_info
            true_relative_residual = fem_relative_residual(A, b, s1)
            say('    FEM: %s residual correction returned (total inner iterations=%d, info=%s, '
                'true relative residual=%.3e, required <= %.1e, elapsed %.1f s)' %
                (krylov_method.upper(), iterations_used, solve_info,
                 true_relative_residual, FEM_TRUE_RESIDUAL_TOL,
                 time.monotonic() - solve_started))

        if not fem_solver_converged(solve_info, true_relative_residual):
            raise RuntimeError('FEM Krylov solve failed true relative residual gate or solver status '
                               '(info=%s, residual=%.3e, required <= %.1e); refusing to compute '
                               'displacement/stress from an unconverged solution' %
                               (solve_info, true_relative_residual, FEM_TRUE_RESIDUAL_TOL))
        sol = s1
    else:
        say('    FEM: PyAMG unavailable; using verified sparse direct solve')
        sol = spsolve(A.tocsc(), b)
        direct_true_relative_residual = fem_relative_residual(A, b, sol)
        say('    FEM: direct solver true relative residual %.3e (required <= %.1e)' %
            (direct_true_relative_residual, FEM_TRUE_RESIDUAL_TOL))
        if not fem_solver_converged(0, direct_true_relative_residual):
            raise RuntimeError('FEM direct solve failed true relative residual gate: %.3e > %.1e' %
                               (direct_true_relative_residual, FEM_TRUE_RESIDUAL_TOL))
    u = x.copy()
    u[I] = sol
    return u


def patch(m, point, push, radius):
    sign = 1 if push[0] == '+' else -1
    ax = AXES[push[1]]
    bf = m.boundary_facets()
    c, n = facet_geometry(m, bf)
    others = [i for i in range(3) if i != ax]
    near = np.ones(bf.shape[0], dtype=bool)
    for i in others:
        if point[i] is not None:
            near &= np.abs(c[i] - point[i]) < radius
    near &= np.hypot(*[c[i] - point[i] for i in others if point[i] is not None]) < radius \
        if all(point[i] is not None for i in others) else near
    near &= np.abs(n[ax]) > 0.9
    if not near.any():
        return None
    # the outermost faces against the push: a push +z lands on the lowest faces
    coord = c[ax][near]
    edge = coord.min() if sign > 0 else coord.max()
    pick = near.copy()
    pick[near] = np.abs(coord - edge) < 0.3
    return bf[pick]


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('config')
    ap.add_argument('out')
    ap.add_argument('--resin')
    ap.add_argument('--catalog')
    ap.add_argument('--size', type=float, default=1.4)
    ap.add_argument('--fine', type=float, help='element size (mm) in load patches and lip regions')
    ap.add_argument('--tunnel-fine', type=float,
                    help='element size (mm) in the selected cable-exit wall corridor; defaults to --fine')
    ap.add_argument('--all', action='store_true', help='every resin in the catalog')
    ap.add_argument('--apply', action='store_true', help="write the chosen resin's thicknesses into CONFIG")
    a = ap.parse_args(argv[1:])
    if a.tunnel_fine is not None and (not np.isfinite(a.tunnel_fine) or a.tunnel_fine <= 0):
        ap.error('--tunnel-fine must be positive and finite')
    if a.tunnel_fine is not None and a.fine is None:
        ap.error('--tunnel-fine requires --fine so that local mesh regions are enabled')
    tunnel_fine = a.tunnel_fine if a.tunnel_fine is not None else a.fine
    cfg = json.load(open(a.config))
    here = os.path.dirname(os.path.abspath(__file__))
    mat = cfg.get('material', {})
    catalog = a.catalog or mat.get('catalog', 'materials/resins.json')
    if not os.path.exists(catalog):                    # relative to CRADL itself (as a submodule too)
        catalog = os.path.join(here, catalog)
    want = a.resin or mat.get('name', 'Blu')
    cat = resins(catalog)
    chosen = next((r for r in cat if want.lower() in r['name'].lower()), None)
    if chosen is None:
        raise SystemExit('cradl_strength.py: no resin matching %r with strength and modulus in %s' % (want, catalog))
    sf = cfg.get('safety_factor', 3.0)
    nu = cfg.get('poisson', 0.38)
    spec = json.load(open(os.path.join(a.out, 'board.json')))
    report = json.load(open(os.path.join(a.out, 'report.json')))
    t = spec['board']['thickness']
    holes = [(h['x'], -h['y']) for h in spec['holes']]
    screw = cfg.get('screw', [3.4, 6.2, 2.2])
    insert = cfg.get('insert', [4.0, 4.6])
    hole_r = max(screw[1], insert[0]) / 2
    if cfg.get('fasten') == 'snap':
        # snapped together: each piece is held at its pins and their sockets only (the pin's radius), not
        # a screw's counterbore round the hole, which takes in the walls near a corner and clamps them
        pg = cfg.get('peg', {})
        drill = min((h['drill'] for h in spec['holes']), default=3.2)
        hole_r = (drill - 2 * pg.get('clear', 0.1)) / 2
    clear = cfg.get('clear', 0.25)
    by_piece = {}
    for ld in cfg.get('loads', []):
        by_piece.setdefault(ld['piece'], []).append(ld)
    results = []
    cable_routes = report.get('cable_routes', [])
    routes_by_ref = {str(route.get('ref')): route for route in cable_routes
                     if isinstance(route, dict) and route.get('ref')}
    for piece in report['files']:
        lds = by_piece.get(piece, [])
        if not lds:
            continue
        piece_index = report['files'].index(piece)
        tunnel_routes_for_piece = {}
        for load in lds:
            target = load.get('at')
            ref = target.get('port') if isinstance(target, dict) else None
            route = routes_by_ref.get(str(ref)) if ref is not None else None
            if route and piece_index in route.get('affected_case_layers', []):
                tunnel_routes_for_piece[str(ref)] = route
        tunnel_analysis_regions = {}
        tunnel_resolution_regions = {}
        tunnel_refinement_margins = {}
        tunnel_refined_regions = set()
        tunnel_mesh_scales = {}
        tunnel_margin = cfg.get('tunnel_refine_margin_mm', cfg.get('refine_band', 2.5))
        if not isinstance(tunnel_margin, (int, float)) or not np.isfinite(float(tunnel_margin)) or tunnel_margin <= 0:
            raise SystemExit('cradl_strength.py: tunnel_refine_margin_mm must be positive and finite')
        def regions_fn(bb, lds=lds):
            xmn, ymn, zmn, xmx, ymx, zmx = bb
            ec_ = cfg.get('edge_clear', 0.3)
            w_ = cfg.get('wall', 1.6)
            band = cfg.get('refine_band', 2.5)
            out = []
            if cfg.get('lip'):                              # the lip joint, all round, over its height
                lh_ = cfg['lip']['height']
                z0_, z1_ = -0.5, lh_ + cfg['lip'].get('clear', 0.1) + 1.5
                x0w, x1w = spec['board']['outline'][0] - ec_, spec['board']['outline'][2] + ec_
                y0w, y1w = -(spec['board']['outline'][3] + ec_), -(spec['board']['outline'][1] - ec_)
                out += [('box', x0w - w_ - 0.5, x0w + band, y0w - w_ - 0.5, y1w + w_ + 0.5, z0_, z1_),
                        ('box', x1w - band, x1w + w_ + 0.5, y0w - w_ - 0.5, y1w + w_ + 0.5, z0_, z1_),
                        ('box', x0w - w_ - 0.5, x1w + w_ + 0.5, y0w - w_ - 0.5, y0w + band, z0_, z1_),
                        ('box', x0w - w_ - 0.5, x1w + w_ + 0.5, y1w - band, y1w + w_ + 0.5, z0_, z1_)]
            for ld in lds:                                  # round each load, generously
                at = ld['at']
                if isinstance(at, dict) and 'edge' in at:
                    e_ = at['edge']
                    cx_, cy_ = (xmn + xmx) / 2, (ymn + ymx) / 2
                    if e_[1] == 'x':
                        cx_ = xmx if e_[0] == '+' else xmn
                    else:
                        cy_ = ymx if e_[0] == '+' else ymn
                else:
                    cx_, cy_ = load_at_xy(at, spec, report)
                port = load_port_step(at, report) if isinstance(at, dict) and 'port' in at else None
                patch_z = load_patch_z(ld, zmn, zmx, AXES[ld['push'][1]],
                                       port_z=port[2] if port and AXES[ld['push'][1]] != 2 else None)
                out.append(('ball', cx_, cy_, patch_z, ld.get('radius', 4.0) + 6.0))
            if a.fine:
                for ref, route in tunnel_routes_for_piece.items():
                    region = cable_tunnel_exit_region(route, bb, float(tunnel_margin))
                    tunnel_analysis_regions[ref] = region
                    if region is not None:
                        # Keep broad stress context at the configured margin, but refine only
                        # the gauge/exit-wall core.  This avoids applying a sub-mm target to the
                        # entire surrounding wall while retaining its full stress measurement.
                        refinement_margin = max(0.75, 2.0 * float(tunnel_fine))
                        refinement_region = cable_tunnel_exit_region(route, bb, refinement_margin)
                        tunnel_resolution_regions[ref] = refinement_region
                        tunnel_refinement_margins[ref] = refinement_margin
                        # Pad the constant-size field around the stricter edge-acceptance core.
                        # Tetrahedra with centroids in the core can still have vertices outside
                        # it; a core-only field lets those boundary-straddling cells see the
                        # coarser exterior size and can make edge feedback shrink VIn without
                        # reducing the measured maximum edge. Padding controls sizing only:
                        # acceptance and provenance remain tied to refinement_region.
                        mesh_halo = max(0.5, 2.0 * float(tunnel_fine))
                        mesh_region = expand_tunnel_mesh_region(refinement_region, bb, mesh_halo)
                        tunnel_mesh_scales.setdefault(ref, 1.0)
                        field_size = float(tunnel_fine) * tunnel_mesh_scales[ref]
                        out.append(tunnel_mesh_box_region(mesh_region, field_size, mesh_halo))
                        tunnel_refined_regions.add(ref)
            return out
        say('%s: meshing (%.1f mm%s%s)' % (
            piece, a.size, ', %.2f mm at the lip and load patches' % a.fine if a.fine else '',
            ', %.2f mm at the cable-exit corridor' % tunnel_fine if tunnel_routes_for_piece and a.fine else ''))
        mesh_path = os.path.join(a.out, piece + '.step')
        m = mesh_step(mesh_path, a.size, regions_fn, a.fine)
        if tunnel_refined_regions:
            # A nominal Gmsh characteristic size is not the acceptance metric: measure the
            # longest realized tetra edge in the exact same resolution core used by provenance.
            # Reduce only the affected Box field and regenerate; leave global/load-patch sizing intact.
            for attempt in range(3):
                adjusted = []
                for ref in sorted(tunnel_refined_regions):
                    resolution = tunnel_resolution_regions.get(ref)
                    measured = mesh_region_max_element_edge(m, resolution) if resolution else None
                    if measured is None:
                        raise RuntimeError('%s/%s tunnel resolution window contains no tetrahedra' %
                                           (piece, ref))
                    target_edge = float(tunnel_fine)
                    if measured > target_edge:
                        old_scale = tunnel_mesh_scales[ref]
                        new_scale = adaptive_tunnel_mesh_scale(old_scale, measured, target_edge)
                        tunnel_mesh_scales[ref] = new_scale
                        adjusted.append((ref, measured, target_edge, new_scale))
                if not adjusted:
                    break
                say('%s: tunnel mesh feedback %d: %s' % (
                    piece, attempt + 1,
                    '; '.join('%s edge %.6f mm > %.6f mm; Box VIn scale %.6f' %
                              (ref, measured, target, scale)
                              for ref, measured, target, scale in adjusted)))
                m = mesh_step(mesh_path, a.size, regions_fn, a.fine)
            remaining = []
            for ref in sorted(tunnel_refined_regions):
                resolution = tunnel_resolution_regions.get(ref)
                measured = mesh_region_max_element_edge(m, resolution) if resolution else None
                if measured is None or measured > float(tunnel_fine) * (1.0 + 1e-6):
                    remaining.append((ref, measured, float(tunnel_fine)))
            if remaining:
                raise RuntimeError('%s tunnel mesh did not meet its realized maximum-edge target '
                                   'after three local remesh attempts: %s' % (piece, remaining))
            say('%s: tunnel resolution edges meet %.6f mm target; effective Box VIn: %s' % (
                piece, float(tunnel_fine),
                {ref: round(float(tunnel_fine) * tunnel_mesh_scales[ref], 6)
                 for ref in sorted(tunnel_refined_regions)}))
        say('%s: %d tets; solving %d load(s)' % (piece, m.t.shape[1], len(lds)))
        zlo, zhi = m.p[2].min(), m.p[2].max()
        planes = [z for z in (-t, 0.0) if zlo - 1e-6 <= z <= zhi + 1e-6]
        wanted = []
        for ld in lds:
            at, push = ld['at'], ld['push']
            ax = AXES[push[1]]
            if isinstance(at, dict) and 'edge' in at:
                e = at['edge']
                pt = [(m.p[0].min() + m.p[0].max()) / 2, (m.p[1].min() + m.p[1].max()) / 2, None]
                i = AXES[e[1]]
                pt[i] = m.p[i].max() if e[0] == '+' else m.p[i].min()
            else:
                pt = load_at_xy(at, spec, report) + [None]
            port = load_port_step(at, report) if isinstance(at, dict) and 'port' in at else None
            if ax != 2:
                pt[2] = load_patch_z(ld, zlo, zhi, ax,
                                     port_z=port[2] if port is not None else None)
            pt_b = list(pt)
            pt[ax] = None
            fac = patch(m, pt, push, ld.get('radius', 4.0))
            if fac is None or len(fac) == 0:
                raise SystemExit('cradl_strength.py: load %r: no face found there' % ld['name'])
            d, direction_source = load_force_direction(ld)
            wanted.append((ld, fac, d, pt_b, direction_source))
        def at_holes(c, n):
            fixed = np.zeros(c.shape[1], dtype=bool)
            for hx, hy in holes:
                fixed |= np.hypot(c[0] - hx, c[1] - hy) < hole_r + 0.3
            return fixed
        stops = []
        ox0, oy0, ox1, oy1 = spec['board']['outline']
        ec = cfg.get('edge_clear', 0.3)
        bverts = np.zeros(m.p.shape[1], dtype=bool)
        bverts[np.unique(m.facets[:, m.boundary_facets()])] = True
        stop_list = list(cfg.get('stops', []))
        if cfg.get('lip') and piece != report['files'][0] and zlo > -1e-6:
            # a lip joint: this piece's rebated wall rests on the lip of the piece below, its clearance away
            stop_list.append({'piece': piece, 'z': [zlo + 0.05, zlo + cfg['lip']['height']],
                              'gap': cfg['lip'].get('clear', 0.1), 'lip': True,
                              # the rebate's face: half a wall out from the walls' inner face (a rounded
                              # rebate corner leans nearer the board, and must not be taken for it)
                              'at_d': ec + ((cfg['lip']['thickness'] + cfg['lip'].get('clear', 0.1))
                                            if cfg['lip'].get('thickness') else cfg.get('wall', 1.6) / 2)})
        reach = max(1.0, ec + cfg.get('wall', 1.6) + 0.3)
        for st in stop_list:
            if st['piece'] != piece:
                continue
            inz = bverts & (m.p[2] >= st['z'][0] - 1e-6) & (m.p[2] <= st['z'][1] + 1e-6)
            # each wall's inner face round the board, found where it is (not assumed): the faces
            # nearest the board's edge from outside, within 1 mm; each node's gap is its distance to
            # the edge (the outline), or the config's 'gap' if given
            for ax, edge, sign in ((0, ox0, +1), (0, ox1, -1), (1, -oy1, +1), (1, -oy0, -1)):
                d = (edge - m.p[ax]) * sign                # > 0: outside the board on this side
                other = 1 - ax
                lo, hi = (ox0, ox1) if other == 0 else (-oy1, -oy0)
                side = inz & (d > -1e-6) & (d < reach) & (m.p[other] > lo + 3) & (m.p[other] < hi - 3)
                if not side.any():
                    continue
                near = st['at_d'] if 'at_d' in st else d[side].min()
                mask = side & (np.abs(d - near) <= 0.05) if 'at_d' in st else side & (d <= near + 0.05)
                gaps = np.where(mask, d, 0.0)[mask] if 'gap' not in st else np.full(int(mask.sum()), st['gap'])
                stops.append((mask, ax, sign, gaps))
        for pd in cfg.get('pads', []):                     # contact pads: a stop at their own gap
            if pd['piece'] != piece:
                continue
            g, hw, at, e = pd['gap'], pd['width'] / 2, pd['at'], pd['edge']
            inz = bverts & (m.p[2] >= pd['z'][0] - 1e-6) & (m.p[2] <= pd['z'][1] + 1e-6)
            if e in ('top', 'bottom'):                     # along X; the face at Y = edge -/+ gap (case y = -Y)
                ax, face, sign = 1, (-(oy0 - g), -1) if e == 'top' else (-(oy1 + g), +1), None
                along = np.abs(m.p[0] - at) <= hw + 1e-6
            else:
                ax, face, sign = 0, (ox0 - g, +1) if e == 'left' else (ox1 + g, -1), None
                along = np.abs(-m.p[1] - at) <= hw + 1e-6
            mask = inz & along & (np.abs(m.p[ax] - face[0]) < 0.05)
            if mask.any():
                stops.append((mask, ax, face[1], g))
        E = chosen['modulus'] if stops else 1.0
        if stops:
            say('%s: %d stop faces, gaps %s mm; solved at E %.0f MPa'
                % (piece, len(stops), ', '.join('%.2f' % float(np.min(st[3])) for st in stops), E))
        sols, nfixed, ndof = solve_piece(m, at_holes, planes, [(f, d, ld['force']) for ld, f, d, _, _ in wanted], nu,
                                         modulus=E, stops=stops)
        cen = m.p[:, m.t].mean(axis=1)
        away = np.ones(m.t.shape[1], dtype=bool)
        for hx, hy in holes:
            away &= np.hypot(cen[0] - hx, cen[1] - hy) > hole_r + 1.5
        mesh_bbox = [float(m.p[0].min()), float(m.p[1].min()), float(m.p[2].min()),
                     float(m.p[0].max()), float(m.p[1].max()), float(m.p[2].max())]
        for (ld, fac, d, pt_b, direction_source), (u, ib, vm, area) in zip(wanted, sols):
            nodes = np.unique(m.facets[:, fac])
            ux = u[ib.nodal_dofs]                          # 3 x vertices (E = 1)
            defl1 = force_projection_deflection(ux, nodes, d, E)   # projected along the applied force
            k = int(np.argmax(np.where(away, vm, 0)))
            target = ld.get('at')
            port_ref = target.get('port') if isinstance(target, dict) else None
            tunnel_route = routes_by_ref.get(str(port_ref)) if port_ref is not None else None
            tunnel_region = None
            if tunnel_route and piece_index in tunnel_route.get('affected_case_layers', []):
                tunnel_bounds = tunnel_analysis_regions.get(str(port_ref))
                if tunnel_bounds is None:
                    tunnel_bounds = cable_tunnel_exit_region(tunnel_route, mesh_bbox, float(tunnel_margin))
                if tunnel_bounds is None:
                    tunnel_region = {
                        'status': 'no_exit_wall_region', 'ref': str(port_ref),
                        'reason': 'The exported cable gauge does not overlap a measurable strip of this case piece exit wall.',
                        'gauge_bounds_case_step_mm': tunnel_route.get('gauge_bounds_case_step_mm'),
                        'gauge_coordinate_frame': tunnel_route.get('gauge_coordinate_frame'),
                    }
                else:
                    local_target = float(tunnel_fine) if str(port_ref) in tunnel_refined_regions else None
                    resolution_bounds = tunnel_resolution_regions.get(str(port_ref))
                    tunnel_region = tunnel_region_mesh_metrics(
                        m, vm, tunnel_bounds, local_target, resolution_bounds)
                    tunnel_region.update({
                        'resolution_margin_mm': tunnel_refinement_margins.get(str(port_ref)),
                        'mesh_field_vin_mm': (float(tunnel_fine) *
                                              tunnel_mesh_scales.get(str(port_ref), 1.0)
                                              if str(port_ref) in tunnel_refined_regions else None),
                        'ref': str(port_ref), 'wall': tunnel_route.get('wall'),
                        'gauge_file': tunnel_route.get('gauge_file'),
                        'gauge_bounds_case_step_mm': tunnel_route.get('gauge_bounds_case_step_mm'),
                        'gauge_coordinate_frame': tunnel_route.get('gauge_coordinate_frame'),
                        'margin_mm': float(tunnel_margin),
                        'piece_mesh_bounds_case_step_mm': [round(value, 6) for value in mesh_bbox],
                    })
            res = {'load': ld['name'], 'piece': piece, 'governs': ld['governs'], 't0_mm': cfg[ld['governs']],
                   'push': ld['push'],
                   'force_direction_step': [round(float(v), 6) for v in d],
                   'force_direction_frame': 'case_step_axes',
                   'force_direction_source': direction_source,
                   **load_target_provenance(ld, report),
                   'tunnel_ref': str(port_ref) if tunnel_region is not None else None,
                   'tunnel_region': tunnel_region,
                   'at_board': [round(float(pt_b[0]), 2), round(float(-pt_b[1]), 2)],
                   'patch_z_mm': round(float(pt_b[2]), 3) if pt_b[2] is not None else None,
                   'z_mm': [round(float(zlo), 2), round(float(zhi), 2)], 'radius': ld.get('radius', 4.0),
                   'rib_along': ld.get('rib_along'),
                   'force_n': ld['force'], 'patch_mm2': round(float(area), 1),
                   'max_von_mises_mpa': round(float(vm[away].max()), 2),
                   'at_mm': [round(float(v), 1) for v in (cen[0, k], -cen[1, k], cen[2, k])],
                   'deflection_e1': float(defl1), 'limit_mm': ld.get('limit', clear),
                   'mesh': {'tets': int(m.t.shape[1]), 'dofs': ndof, 'fixed_faces': nfixed},
                   'contact': bool(stops)}
            results.append(res)
    min_wall = cfg.get('min_wall', 0.8)
    wall_max = cfg.get('wall_max', {})
    rib_cfg = cfg.get('rib', {})
    ox0, oy0, ox1, oy1 = spec['board']['outline']
    ec = cfg.get('edge_clear', 0.3)

    def place(res, h, width):
        """a rib for a load: across the panel through the load's point, or in from the side wall"""
        x, y = res['at_board']
        p = res['push']
        if p[1] == 'z':
            along = res['rib_along'] or ('y' if (oy1 - oy0) <= (ox1 - ox0) else 'x')
            fr, to = ([x, oy0 - ec], [x, oy1 + ec]) if along == 'y' else ([ox0 - ec, y], [ox1 + ec, y])
            return {'piece': res['piece'], 'from': fr, 'to': to, 'width': width, 'height': h, 'load': res['load']}
        # a side wall: a rib standing in from its inner face (board frame: case y = -Y)
        if p[1] == 'y':
            wall_y = oy0 - ec if p[0] == '-' else oy1 + ec      # a push -y lands on the case's +y side: board Y min
            inward = 1 if p[0] == '-' else -1
            fr, to = [x, wall_y], [x, wall_y + inward * h]
        else:
            wall_x = ox1 + ec if p[0] == '-' else ox0 - ec
            inward = -1 if p[0] == '-' else 1
            fr, to = [wall_x, y], [wall_x + inward * h, y]
        return {'piece': res['piece'], 'from': fr, 'to': to, 'width': width, 'z': res['z_mm'], 'load': res['load']}
    table = []
    for r in (cat if a.all else [chosen]):
        allow = r['strength'] / sf
        rows, need, ribs = [], {}, []
        for res in results:
            d = res['deflection_e1'] / r['modulus']
            t0 = res['t0_mm']
            t, by = needed(t0, res['max_von_mises_mpa'], allow, d, res['limit_mm'], min_wall)
            row = {'load': res['load'], 'governs': res['governs'], 't0_mm': t0,
                   'stress_mpa': res['max_von_mises_mpa'], 'allowable_mpa': round(allow, 1),
                   'deflection_mm': round(d, 3), 'limit_mm': res['limit_mm'],
                   'set_by': by, 'needs_mm': round(t, 2)}
            if res.get('tunnel_ref'):
                tunnel = res.get('tunnel_region') or {}
                row.update({
                    'tunnel_ref': res['tunnel_ref'],
                    'tunnel_region_status': tunnel.get('status'),
                    'tunnel_stress_mpa': tunnel.get('max_von_mises_mpa'),
                    'tunnel_element_count': tunnel.get('element_count'),
                    'tunnel_max_element_edge_mm': tunnel.get('max_element_edge_mm'),
                    'tunnel_target_element_mm': tunnel.get('target_element_mm'),
                })
            tmax = wall_max.get(res['governs'])
            if tmax is not None and t > tmax:              # no room: the wall at its most, and a rib
                width = rib_cfg.get('width', tmax)
                spacing = 2 * res['radius']
                h, width = rib_height(tmax, t, spacing, width, rib_cfg.get('max', 4.0))
                row['rib'] = place(res, h, width) if h else 'no room: a rib would stand over %.1f mm' % rib_cfg.get('max', 4.0)
                if h:
                    ribs.append(row['rib'])
                t = tmax
            rows.append(row)
            need[res['governs']] = max(need.get(res['governs'], 0), t)
        table.append({'resin': r['name'], 'strength_mpa': r['strength'], 'strength_from': r['strength_key'],
                      'modulus_mpa': r['modulus'], 'hdt_c': r['hdt'], 'rows': rows,
                      'walls_mm': {k: round(v, 2) for k, v in need.items()}, 'ribs': ribs})
    out = {'material': chosen['name'], 'safety_factor': sf, 'poisson': nu, 'mesh_size_mm': a.size, 'fine_mm': a.fine,
           'loads': results, 'resins': table}
    for res in results:
        res.pop('deflection_e1')
    json.dump(out, open(os.path.join(a.out, 'strength.json'), 'w'), indent=1)
    for tb in table:
        print('%s (allowable %.1f MPa = %s %.0f / %.1f; E %.0f MPa; HDT %s C): %s'
              % (tb['resin'], tb['strength_mpa'] / sf, tb['strength_from'], tb['strength_mpa'], sf, tb['modulus_mpa'],
                 tb['hdt_c'], ', '.join('%s %.2f mm' % kv for kv in sorted(tb['walls_mm'].items()))))
        if not a.all or tb['resin'] == chosen['name']:
            for x in tb['rows']:
                print('    %-50s %-9s at %.2f: %6.2f MPa (allow %.1f), %.3f mm (limit %.2f) -> %.2f mm, by %s%s'
                      % (x['load'][:50], x['governs'], x['t0_mm'], x['stress_mpa'], x['allowable_mpa'],
                         x['deflection_mm'], x['limit_mm'], x['needs_mm'], x['set_by'],
                         '' if 'rib' not in x else ('; ' + x['rib'] if isinstance(x['rib'], str) else
                                                    '; past its room: a rib %.1f wide, %.1f mm'
                                                    % (x['rib']['width'], x['rib'].get('height') or
                                                       abs((x['rib']['to'][0] - x['rib']['from'][0]) + (x['rib']['to'][1] - x['rib']['from'][1]))))))
    if a.apply:
        import cradl_verdict                               # the same fix the window's Apply makes
        mine = next(tb for tb in table if tb['resin'] == chosen['name'])
        cfg = cradl_verdict.apply_walls(cfg, out, chosen['name'])
        json.dump(cfg, open(a.config, 'w'), indent=1)
        open(a.config, 'a').write('\n')
        print('wrote %s: %s; %d ribs' % (a.config, ', '.join('%s %.1f' % (k, cfg[k]) for k in sorted(mine['walls_mm'])),
                                         len(mine['ribs'])))
    for res in results:
        print('  %s: %s, peak at %s (board X, Y, z), %d tets' % (res['piece'], res['load'], res['at_mm'], res['mesh']['tets']))


if __name__ == '__main__':
    main(sys.argv)
