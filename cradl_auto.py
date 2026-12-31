#!/usr/bin/env python3
"""cradl_auto.py -- deterministic first-pass case-design synthesis from KiCad board evidence.

This module is deliberately pure: it derives a case configuration and board manifest without
editing the source PCB or user config. The CLI then builds that derived design, sizes configured
loads, rebuilds until the strength sizing stabilizes, and verifies the exported STEP parts.

Automatic feature policy:
- Connector openings: require a classified connector and a referenced 3D model. The case builder
  uses the actual exported model surfaces; the verifier distinguishes shaped cuts from box fallback.
- Button flaps: require a classified top-actuated switch and a 3D model. The case builder checks
  the actual solid intersection under the flap and derives resin strain.
- Antenna pockets: require an actual footprint keep-out or an explicitly named antenna rule area.
  A courtyard-only radio guess is never applied.
- Display windows: never derive from a courtyard. The board must already carry an explicit
  CRADL window area; otherwise the active/viewing area is an unresolved design input.
- Snap closure: only when the user has selected fasten='snap'. An evidence-backed lip starting
  profile may be filled in if absent; the result stays marked for review.

No generic load case or print calibration is invented. A strength loop runs only when the user
has supplied application-specific loads. Physical printer/resin calibration still needs a measured
calibration print.
"""
import copy
import math
import re

import cradl_rules
import cradl_suggest
import cradl_schema
import cradl_access


def _merge(dst, src):
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            _merge(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)
    return dst


def _parse_opening(fp, value):
    words = str(value).split()
    if not words:
        raise ValueError('empty connector opening definition')
    wall = words[0].lower()
    if wall not in ('top', 'bottom', 'left', 'right'):
        raise ValueError('unsupported connector wall %r' % wall)
    result = {
        'ref': fp['ref'],
        'side': fp.get('side', 'front'),
        'wall': wall,
        'size': None,
        'part': None,
        'shape': None,
        'courtyard': list(fp['courtyard']),
        'models': list(fp.get('models', [])),
    }
    for word in words[1:]:
        if word.startswith(':'):
            result['part'] = word[1:]
        elif word.startswith('shape'):
            result['shape'] = float(word[6:]) if word.startswith('shape+') else -1.0
        elif 'x' in word:
            dims = [float(v) for v in word.split('x')]
            if len(dims) != 2 or min(dims) <= 0:
                raise ValueError('invalid connector opening size %r' % word)
            result['size'] = dims
        else:
            raise ValueError('unrecognized connector opening option %r' % word)
    return result


def _confidence(value):
    return {'low': 0, 'medium': 1, 'high': 2}.get(str(value).lower(), -1)


def synthesize(board, config, auto_features=True):
    """Return a derived (board manifest, config, decisions) without mutating either input."""
    source_board = copy.deepcopy(board)
    source_config = copy.deepcopy(config or {})
    if not isinstance(source_config, dict):
        raise TypeError('CRADL configuration must be a JSON object')
    fp_by_ref = {fp.get('ref'): fp for fp in source_board.get('footprints', []) if fp.get('ref')}
    decisions = []
    cfg = copy.deepcopy(source_config)

    # Complete only the rule-defined defaults needed by an explicitly selected snap closure.
    effective = cradl_schema.defaults()
    _merge(effective, cfg)
    if effective.get('fasten') == 'snap':
        snap_defaults = cradl_rules.DESIGN_DEFAULTS['snap_lip.v1']
        lip_values = copy.deepcopy(snap_defaults['lip'])
        existing_lip = cfg.get('lip')
        if not isinstance(existing_lip, dict):
            existing_lip = {}
        filled = copy.deepcopy(existing_lip)
        for key, value in lip_values.items():
            filled.setdefault(key, value)
        if cfg.get('lip') != filled:
            cfg['lip'] = filled
            decisions.append({
                'id': snap_defaults['id'],
                'rule': snap_defaults['id'],
                'kind': 'fastening',
                'status': 'applied_provisional',
                'review_required': True,
                'evidence': [
                    'The user explicitly selected fasten=snap.',
                    'The snap case requires a lip joint and at least two case pieces.',
                    snap_defaults['provenance'],
                ],
                'action': {'lip': filled},
            })
        snap = dict(cfg.get('snap') or {})
        if not snap.get('style'):
            snap['style'] = snap_defaults['snap']['style']
            cfg['snap'] = snap
            decisions.append({
                'id': 'fastening.snap_style.v1',
                'rule': 'fastening.snap_style.v1',
                'kind': 'fastening',
                'status': 'applied',
                'review_required': False,
                'evidence': [
                    'Inside tabs preserve the upper outer wall; wall-slit tongues weakened the GBAGate touch-carrier long wall in the recorded load iteration.',
                ],
                'action': {'snap.style': 'inside'},
            })
        elif snap.get('style') == 'wall':
            decisions.append({
                'id': 'fastening.snap_wall_style.review.v1',
                'rule': 'fastening.snap_wall_style.review.v1',
                'kind': 'fastening',
                'status': 'review',
                'review_required': True,
                'evidence': [
                    'The GBAGate touch-carrier iteration found that wall-slit tongues weakened the long wall; inside tabs preserve the outer wall apart from release windows.',
                ],
                'reason': 'The explicit wall-slit style is retained, not silently overwritten. Review the grip load and local mesh before printing.',
            })
        if len(source_board.get('holes', [])) < 2:
            decisions.append({
                'id': 'fastening.snap_hole_count.v1',
                'rule': 'fastening.snap_hole_count.v1',
                'kind': 'fastening',
                'status': 'review',
                'review_required': True,
                'evidence': ['Detected mounting holes: %d.' % len(source_board.get('holes', []))],
                'reason': 'Snap locating pins need a stable mounting pattern; the automatic builder will not invent hole locations.',
            })

    if not auto_features:
        return {'board': source_board, 'config': cfg, 'decisions': decisions,
                'suggestions': [], 'covered': []}

    suggestions = cradl_suggest.suggest(source_board, cfg)
    for suggestion in suggestions.get('suggestions', []):
        ref = suggestion.get('ref', '')
        fp = fp_by_ref.get(ref, {})
        kind = suggestion.get('kind')
        class_conf = suggestion.get('classification_confidence', suggestion.get('confidence', 'low'))
        geom_conf = suggestion.get('geometry_confidence', 'low')
        model_refs = fp.get('models') or []
        evidence = list(suggestion.get('evidence', []))
        accept = False
        reason = ''
        decision_status = 'review'
        action = None

        if kind == 'opening':
            accept = _confidence(class_conf) >= _confidence('medium') and bool(model_refs) and _confidence(geom_conf) >= _confidence('medium')
            if not model_refs:
                reason = 'No 3D model reference is recorded; there is no physical connector interface to cut against.'
            elif not accept:
                reason = 'Connector classification or model geometry is not sufficiently grounded for automatic cutting.'
            if accept:
                field_change = suggestion.get('change', {}).get('field', {})
                opening = _parse_opening(fp, field_change.get('value', ''))
                source_board['openings'].append(opening)
                fp.setdefault('fields', {})['CRADL_OPENING'] = field_change.get('value', '')
                evidence.append('Opening will be derived from the resolved component STEP geometry; a missing or box-fallback cut is caught by cradl verify.')
                action = {'field': field_change, 'opening': opening}
        elif kind == 'button':
            accept = (_confidence(class_conf) >= _confidence('medium') and bool(model_refs)
                      and _confidence(geom_conf) >= _confidence('medium'))
            if not model_refs:
                reason = 'No 3D switch model is recorded; the actuator and body height cannot be checked.'
            elif not accept:
                reason = 'The switch classification or physical model is not sufficiently grounded for an automatic flap.'
            if accept:
                cfg = cradl_suggest.apply_config(cfg, suggestion)
                entry = suggestion.get('change', {}).get('config', {}).get('buttons', {})
                evidence.append('The builder derives flap clearance from actual intersecting STEP solids, not the courtyard bounding box.')
                evidence.append('Hinge strain, cup height and flap force are recorded in report.json and checked after the build.')
                action = {'buttons': entry}
        elif kind == 'pocket':
            accept = (_confidence(class_conf) >= _confidence('medium')
                      and _confidence(geom_conf) >= _confidence('medium'))
            if not accept:
                reason = 'A courtyard-only antenna guess is not used; supply a footprint keep-out or a named antenna rule area.'
            if accept:
                zone = suggestion.get('change', {}).get('zone', {})
                layer = str(zone.get('layer', 'F.Cu'))
                side = 'back' if layer.startswith('B.') else 'front'
                source_board['pockets'].append({
                    'name': zone.get('name', suggestion.get('title', 'CRADL antenna pocket')),
                    'side': side,
                    'box': list(zone.get('box', suggestion.get('box', []))),
                })
                evidence.append('Pocket boundary comes from a footprint keep-out or a named board antenna rule area, never the footprint courtyard.')
                action = {'pocket': source_board['pockets'][-1]}

        elif kind == 'cable_route':
            request = suggestion.get('change', {}).get('cable_route', {})
            fields = fp.get('fields', {})
            direction = str(request.get('exit_direction') or '').strip().lower()
            profile_id = str(request.get('profile_id') or '').strip()
            if not model_refs:
                reason = 'No connector STEP model is recorded; the cable-exit face cannot be grounded in physical geometry.'
            elif direction not in cradl_access.DIRECTIONS:
                reason = 'Set CRADL_CABLE_EXIT to the physical cable-exit side (left, right, top or bottom) before routing.'
            else:
                clearance_value = (request.get('radial_clearance_mm') or
                                   cfg.get('cable_clearance_mm') or
                                   cradl_rules.DESIGN_DEFAULTS['cable_access.v1']['radial_clearance_mm'])
                try:
                    profile = cradl_rules.resolve_cable_profile(
                        profile_id, clearance_value,
                        cable_diameter_mm=request.get('custom_diameter_mm'),
                        minimum_bend_radius_mm=request.get('custom_bend_radius_mm'))
                    start = cradl_access.cable_exit_point(fp['courtyard'], direction)
                    obstacles = []
                    for other in source_board.get('footprints', []):
                        if other.get('ref') == ref or other.get('side', 'front') != fp.get('side', 'front'):
                            continue
                        if other.get('courtyard'):
                            obstacles.append({'ref': other.get('ref'), 'box': other['courtyard']})
                        obstacles.extend(other.get('keepouts', []))
                    for area in source_board.get('rule_areas', []):
                        if area.get('side') in (fp.get('side', 'front'), 'both'):
                            obstacles.append(area)
                    route = cradl_access.plan_cable_route(
                        source_board['board']['outline'], start, direction, obstacles,
                        profile['cable_diameter_mm'], profile['radial_clearance_mm'],
                        profile['minimum_bend_radius_mm'])
                    if route.get('status') != 'candidate':
                        reason = route.get('reason', 'No feasible cable route was found.')
                    else:
                        route.update({
                            'ref': ref,
                            'side': fp.get('side', 'front'),
                            'profile': profile,
                            'profile_id': profile['profile_id'],
                            'source_exit_direction': direction,
                            'geometry_confidence': 'low',
                            'geometry_basis': 'KiCad footprint courtyard and keep-out bounding boxes; STEP cable-exit and swept-solid verification pending',
                        })
                        source_board.setdefault('cable_routes', []).append(route)
                        accept = True
                        decision_status = 'planned_review'
                        reason = (
                            'A 2D cable centerline candidate was planned. It is not yet cut into either '
                            'conformal skin; resolve the connector STEP exit, sweep the cable solid through '
                            'the assembly, and verify contact/structure before applying the slot.'
                        )
                        evidence.extend([
                            'Cable profile: %s (%s mm OD).' % (profile['profile_id'], profile['cable_diameter_mm']),
                            'Cable passage envelope: %.3f x %.3f mm.' % (route['slot_width_mm'], route['slot_height_mm']),
                            'Minimum bend radius: %s mm.' % profile['minimum_bend_radius_mm'],
                            'Planner route: %s, %s mm, to the %s case edge.'
                            % (route['route_kind'], route['route_length_mm'], route['wall']),
                            'Route obstructions use courtyard/keep-out bounding boxes; exact STEP sweep is mandatory.',
                        ])
                        action = {'cable_route': route}
                except (KeyError, TypeError, ValueError) as exc:
                    reason = 'Cable route inputs are incomplete or invalid: %s' % exc

        elif kind == 'window':
            reason = 'The candidate is only a footprint courtyard; CRADL will not turn it into a screen opening without an explicit active/viewing-area outline.'
            accept = False
        else:
            reason = 'No automatic feature policy is registered for this candidate.'
            accept = False

        decisions.append({
            'id': suggestion.get('id'),
            'rule': suggestion.get('rule'),
            'kind': kind,
            'ref': ref,
            'status': ('planned_review' if kind == 'cable_route' else 'applied') if accept else 'review',
            'review_required': bool(suggestion.get('review_required', True) or
                                    (kind == 'fastening' and accept)),
            'classification_confidence': class_conf,
            'geometry_confidence': geom_conf,
            'evidence': evidence,
            'reason': reason or None,
            'action': action if accept else None,
        })

    


# Do not mutate user files; the derived board manifest/config are written under OUTDIR.
    return {
        'board': source_board,
        'config': cfg,
        'decisions': decisions,
        'suggestions': suggestions.get('suggestions', []),
        'covered': suggestions.get('covered', []),
    }


def strength_mesh_metrics(report):
    """Extract per-load stress/deflection values from cradl_strength.py's JSON result."""
    tables = report.get('resins')
    if not isinstance(tables, list) or not tables or not isinstance(tables[0], dict):
        raise ValueError('strength report has no selected-resin result table')
    rows = tables[0].get('rows')
    if not isinstance(rows, list) or not rows:
        raise ValueError('strength report contains no solved load rows')
    metrics = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('strength report contains a malformed load row')
        load = str(row.get('load') or '').strip()
        governs = str(row.get('governs') or '').strip()
        if not load:
            raise ValueError('strength report contains a load row without a name')
        key = '%s [%s]' % (load, governs) if governs else load
        stress = row.get('stress_mpa')
        deflection = row.get('deflection_mm')
        if (not isinstance(stress, (int, float)) or isinstance(stress, bool) or
                not isinstance(deflection, (int, float)) or isinstance(deflection, bool)):
            raise ValueError('load %r is missing finite stress/deflection values' % key)
        if not all(math.isfinite(float(x)) for x in (stress, deflection)):
            raise ValueError('load %r has non-finite stress/deflection values' % key)
        metrics[key] = {
            'stress_mpa': float(stress),
            'deflection_mm': float(deflection),
        }
        if row.get('tunnel_ref'):
            tunnel_stress = row.get('tunnel_stress_mpa')
            tunnel_count = row.get('tunnel_element_count')
            tunnel_max_edge = row.get('tunnel_max_element_edge_mm')
            tunnel_target = row.get('tunnel_target_element_mm')
            if row.get('tunnel_region_status') != 'sampled_refined':
                raise ValueError('load %r tunnel region is not sampled on a locally refined mesh (%r)'
                                 % (key, row.get('tunnel_region_status')))
            if (not isinstance(tunnel_stress, (int, float)) or isinstance(tunnel_stress, bool)
                    or not math.isfinite(float(tunnel_stress))
                    or not isinstance(tunnel_count, int) or tunnel_count < 1
                    or not isinstance(tunnel_max_edge, (int, float)) or isinstance(tunnel_max_edge, bool)
                    or not math.isfinite(float(tunnel_max_edge)) or tunnel_max_edge <= 0
                    or not isinstance(tunnel_target, (int, float)) or isinstance(tunnel_target, bool)
                    or not math.isfinite(float(tunnel_target)) or tunnel_target <= 0):
                raise ValueError('load %r has incomplete or invalid tunnel-region FEM metrics' % key)
            metrics[key]['tunnel_stress_mpa'] = float(tunnel_stress)
    return metrics


def compare_mesh_metrics(previous, current, tolerance_percent=10.0):
    """Compare identical load cases on fixed geometry across two mesh resolutions."""
    import math
    if not isinstance(previous, dict) or not isinstance(current, dict):
        raise ValueError('mesh metrics must be dictionaries')
    if not math.isfinite(float(tolerance_percent)) or tolerance_percent <= 0:
        raise ValueError('mesh tolerance must be a positive finite percentage')
    old_keys, new_keys = set(previous), set(current)
    if old_keys != new_keys:
        missing = sorted(old_keys - new_keys)
        added = sorted(new_keys - old_keys)
        return {
            'converged': False,
            'worst_delta_percent': None,
            'reason': 'the solved load set changed between mesh levels',
            'missing_loads': missing,
            'added_loads': added,
            'by_load': {},
        }
    by_load = {}
    worst = 0.0
    for key in sorted(old_keys):
        pair = {}
        old_metrics, new_metrics = set(previous[key]), set(current[key])
        if old_metrics != new_metrics:
            return {
                'converged': False, 'worst_delta_percent': None,
                'reason': 'the metric set changed for load %s' % key,
                'missing_metrics': sorted(old_metrics - new_metrics),
                'added_metrics': sorted(new_metrics - old_metrics),
                'by_load': {},
            }
        for metric in sorted(old_metrics):
            old = float(previous[key][metric])
            new = float(current[key][metric])
            if not math.isfinite(old) or not math.isfinite(new):
                raise ValueError('load %r has a non-finite %s result' % (key, metric))
            delta = abs(new - old) / max(abs(old), abs(new), 1e-9) * 100.0
            pair[metric] = round(delta, 4)
            worst = max(worst, delta)
        by_load[key] = pair
    return {
        'converged': worst <= float(tolerance_percent),
        'worst_delta_percent': round(worst, 4),
        'tolerance_percent': float(tolerance_percent),
        'reason': None if worst <= tolerance_percent else 'global or cable-exit corridor stress/deflection changed more than the mesh tolerance',
        'by_load': by_load,
    }
