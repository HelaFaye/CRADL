#!/usr/bin/env python3
"""cradl_assess.py -- read-only design readiness assessment before building a case.

    python3 cradl_assess.py BOARD.kicad_pcb [CRADL.json] [--json] [--strict]

This is a design-gate report, not a CAD solver. It distinguishes invalid or contradictory inputs
(blockers), feature decisions that need an engineer (review), and checks that cannot be established
until geometry, FEM or print calibration exists (unverified). It never edits the board or config.
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import cradl_kicad  # noqa: E402
import cradl_plan  # noqa: E402
import cradl_resins  # noqa: E402
import cradl_schema  # noqa: E402
import cradl_suggest  # noqa: E402

ASSESSMENT_VERSION = 1


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _catalog_path(value, base_dir):
    if not value:
        return os.path.join(HERE, 'materials', 'resins.json')
    if not isinstance(value, str):
        raise ValueError('material catalog path must be a string')
    if os.path.isabs(value):
        return value
    candidates = [os.path.join(base_dir, value), os.path.join(HERE, value)]
    return next((p for p in candidates if os.path.isfile(p)), candidates[0])


def assess(board, cfg=None, base_dir=None, catalog_path=None):
    """Assess the board/config pair without running CAD or changing either input."""
    cfg = {} if cfg is None else cfg
    base_dir = os.path.abspath(base_dir or os.getcwd())
    checks = []

    def add(check_id, status, summary, evidence=None, next_step=None, refs=None, gate='build'):
        checks.append({
            'id': check_id,
            'status': status,
            'gate': gate,
            'summary': summary,
            'evidence': list(evidence or []),
            'next_step': next_step,
            'refs': list(refs or []),
        })

    if not isinstance(cfg, dict):
        add('config_type', 'blocker', 'The case configuration must be a JSON object.',
            ['Received %s.' % type(cfg).__name__], 'Replace the configuration with an object.')
        cfg = {}
    schema_problems = cradl_schema.check(cfg)
    if schema_problems:
        add('config_schema', 'blocker', 'The configuration contains invalid or unknown settings.',
            schema_problems, 'Correct each named setting before building.')
    else:
        add('config_schema', 'pass', 'Explicit configuration settings match the current schema.')

    effective = cradl_schema.defaults()
    def merge_effective(dst, src):
        for key, value in src.items():
            if isinstance(value, dict) and isinstance(dst.get(key), dict):
                merge_effective(dst[key], value)
            else:
                dst[key] = value
        return dst
    merge_effective(effective, cfg)
    outline = board.get('board', {}).get('outline')
    thickness = board.get('board', {}).get('thickness')
    valid_outline = (isinstance(outline, list) and len(outline) == 4 and
                     all(_is_number(v) for v in outline) and outline[2] > outline[0] and outline[3] > outline[1])
    if valid_outline:
        width, height = outline[2] - outline[0], outline[3] - outline[1]
        add('board_outline', 'pass', 'A positive-area board outline was read.',
            ['Board envelope: %.3f x %.3f mm.' % (width, height)])
    else:
        add('board_outline', 'blocker', 'The board outline is missing or invalid.',
            ['Parsed outline: %r.' % outline], 'Repair the Edge.Cuts geometry in KiCad.')
    if _is_number(thickness) and thickness > 0:
        add('board_thickness', 'pass', 'The board has a positive thickness.',
            ['Parsed board thickness: %.3f mm.' % thickness])
    else:
        add('board_thickness', 'blocker', 'The board thickness is missing or invalid.',
            ['Parsed board thickness: %r.' % thickness], 'Set the physical board thickness in KiCad.')

    positive = ('wall', 'back_wall', 'top_wall')
    nonnegative = ('clear', 'edge_clear', 'plug_margin', 'shape_margin')
    bad_dimensions = []
    for key in positive:
        value = effective.get(key)
        if not _is_number(value) or value <= 0:
            bad_dimensions.append('%s must be a positive finite number (got %r)' % (key, value))
    for key in nonnegative:
        value = effective.get(key)
        if not _is_number(value) or value < 0:
            bad_dimensions.append('%s must be a non-negative finite number (got %r)' % (key, value))
    splits = effective.get('splits') or [effective.get('split', 0.0)]
    if (not isinstance(splits, list) or not splits or
            not all(_is_number(v) for v in splits) or splits != sorted(splits) or
            len(set(splits)) != len(splits)):
        bad_dimensions.append('splits must be a non-empty, ascending list of unique finite numbers')
    if bad_dimensions:
        add('case_dimensions', 'blocker', 'One or more core case dimensions are invalid.',
            bad_dimensions, 'Correct the case dimensions before generating geometry.')
    else:
        add('case_dimensions', 'pass', 'Core case dimensions and parting planes are numerically valid.',
            ['Side/back/front walls: %s mm.' % ', '.join(str(effective[k]) for k in positive),
             'Parting planes: %s mm above the board front.' % ', '.join(str(v) for v in splits)])

    holes = board.get('holes', [])
    fasten = effective.get('fasten', 'screws')
    if fasten in ('screws', 'snap') and not holes:
        add('fastening', 'blocker', 'The selected fastening method needs board mounting holes, but none were detected.',
            ['Selected fastening: %s.' % fasten],
            'Add mounting holes or choose a fastening method that does not rely on holes.')
    elif fasten in ('screws', 'snap'):
        add('fastening', 'pass', 'The board has mounting holes for the selected fastening method.',
            ['Detected mounting holes: %d.' % len(holes), 'Selected fastening: %s.' % fasten])
    else:
        add('fastening', 'review', 'The selected fastening method is not recognized by the design assessment.',
            ['Selected fastening: %r.' % fasten], 'Confirm that the case builder supports this method.')

    material = effective.get('material') or {}
    if not isinstance(material, dict):
        material = {}
    chosen_name = material.get('name')
    source = catalog_path
    resin = None
    catalog_error = None
    try:
        if source is None:
            source = _catalog_path(material.get('catalog'), base_dir)
        available = cradl_resins.resins(source)
        chosen_key = str(chosen_name or '').strip().casefold()
        matches = [r for r in available
                   if chosen_key and chosen_key in r['name'].strip().casefold()]
        if len(matches) == 1:
            resin = matches[0]
        elif len(matches) > 1:
            catalog_error = 'resin name %r matches multiple catalog entries: %s' % (
                chosen_name, ', '.join(r['name'] for r in matches))
    except (OSError, ValueError, KeyError, TypeError) as ex:
        catalog_error = '%s: %s' % (source, ex)
    if catalog_error:
        add('material_catalog', 'blocker', 'The resin catalog could not be read or the selected name is ambiguous.',
            [catalog_error], 'Use a distinctive material name; a partial name is accepted only when it matches exactly one catalog entry.')
    elif resin is None:
        add('material', 'blocker', 'The selected resin has no unambiguous strength and stiffness entry in the catalog.',
            ['Selected resin: %r.' % chosen_name, 'Catalog: %s.' % source],
            'Choose a catalogued resin name with mechanical properties before sizing walls or flexures.')
    else:
        add('material', 'pass', 'The selected resin has mechanical properties available for calculation.',
            ['Matched: %s.' % resin['name'],
             'Strength: %.3f MPa (%s).' % (resin['strength'], resin['strength_key']),
             'Modulus: %.3f MPa (%s).' % (resin['modulus'], resin['modulus_key']),
             'HDT: %s.' % (('%g C' % resin['hdt']) if resin['hdt'] is not None else 'not published')])

    footprints = [fp for fp in board.get('footprints', []) if fp.get('ref')]
    missing_models = [fp['ref'] for fp in footprints if not fp.get('models')]
    if missing_models:
        add('component_models', 'review', 'Some footprints have no 3D model reference; their physical envelope is not represented in the board-derived model.',
            ['Missing model references: %s.' % ', '.join(missing_models[:40])],
            'Add or explicitly account for each missing component model before trusting its recess and clearance.',
            missing_models, gate='print')
    else:
        add('component_models', 'pass', 'Every parsed footprint has at least one 3D model reference.',
            ['Footprints checked: %d.' % len(footprints)])
    add('model_resolution', 'unverified', 'Model references have not yet been resolved by KiCad and checked in the exported board STEP.',
        ['The board parser records model references, not proof that each path exists or that the exported solid is valid.'],
        'Resolve every model through KiCad and inspect the exported board STEP before trusting relief geometry.',
        gate='print')

    analysis_error = None
    try:
        suggestions = cradl_suggest.suggest(board, cfg)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as ex:
        suggestions = {'suggestions': [], 'covered': []}
        analysis_error = '%s: %s' % (type(ex).__name__, ex)
    proposed = suggestions.get('suggestions', [])
    role_errors = [c for c in suggestions.get('covered', [])
                   if c.get('kind') == 'classification' and 'unsupported CRADL_ROLE' in c.get('what', '')]
    access_intent_errors = [
        c for c in suggestions.get('covered', [])
        if c.get('kind') == 'connector_access' and 'unsupported CRADL_ACCESS_INTENT' in c.get('what', '')
    ]
    if analysis_error:
        add('feature_analysis', 'blocker', 'CRADL could not safely analyze the board/config feature candidates.',
            [analysis_error], 'Correct the named board metadata or config issue before generating the case.')
    if role_errors:
        add('component_roles', 'blocker', 'One or more footprints have an unrecognized CRADL_ROLE value.',
            [c['ref'] + ': ' + c['what'] for c in role_errors],
            'Select a supported role or clear the field to return to automatic inference.',
            [c['ref'] for c in role_errors])
    if access_intent_errors:
        add('connector_access_intent', 'blocker', 'One or more connectors have an unsupported CRADL_ACCESS_INTENT value.',
            [c['ref'] + ': ' + c['what'] for c in access_intent_errors],
            'Use external or internal, or clear the field to return to unspecified access intent.',
            [c['ref'] for c in access_intent_errors])
    if proposed:
        low_geometry = [s for s in proposed if s.get('geometry_confidence', s.get('confidence')) == 'low']
        evidence = ['Feature candidates: %d.' % len(proposed)]
        evidence.extend('%s: classification %s, geometry %s.' %
                        (s.get('id'), s.get('classification_confidence', s.get('confidence')),
                         s.get('geometry_confidence', 'unrated')) for s in proposed[:24])
        add('feature_review', 'review', 'Feature suggestions need explicit review before their geometry is applied.',
            evidence + (['Low-geometry-confidence candidates: %d.' % len(low_geometry)] if low_geometry else []),
            'Review each candidate against the connector interface, actuator, antenna region or active display area.',
            [s.get('id', '') for s in proposed], gate='print')
    else:
        add('feature_review', 'pass', 'No unapplied automatic feature suggestions remain.',
            ['The current board/config pair produced no new connector, button, radio or display suggestions.'])

    if effective.get('loads'):
        add('load_cases', 'pass', 'The configuration contains load cases for mechanical analysis.',
            ['Configured load cases: %d.' % len(effective['loads'])])
    else:
        add('load_cases', 'unverified', 'No mechanical load cases are configured; case strength is unknown.',
            ['No loads are present in the effective configuration.'],
            'Define application-appropriate loads and supports before claiming mechanical adequacy.', gate='print')
    add('fem_results', 'unverified', 'No finite-element result has been supplied to this assessment.',
        ['Configured loads are not a substitute for solving stress, deflection, contact and flexure strain.'],
        'Run the strength analysis, review every verdict, apply deterministic sizing changes, rebuild and re-check.',
        gate='print')

    scale = effective.get('print_scale')
    if scale is None:
        add('print_calibration', 'unverified', 'No measured print scale is configured; dimensional fit is not calibrated.',
            ['The unscaled CAD dimensions do not account for the selected printer/resin/cure process.'],
            'Print and measure the CRADL calibration coupon with the intended printer, resin and cure settings.',
            gate='print')
    elif (not isinstance(scale, list) or len(scale) != 3 or
          not all(_is_number(v) and v > 0 for v in scale)):
        add('print_calibration', 'blocker', 'print_scale must contain three positive finite axis scales.',
            ['Configured print_scale: %r.' % scale], 'Re-measure the calibration coupon and correct print_scale.',
            gate='print')
    elif not isinstance(cfg.get('calibration'), dict):
        add('print_calibration', 'review', 'A print scale is present without a calibration record.',
            ['Configured print_scale: %r.' % scale],
            'Record the calibration measurements and verify the scale was measured for the intended process.',
            gate='print')
    else:
        record = cfg['calibration']
        recorded_scale = record.get('print_scale')
        shrink = record.get('shrink_pct')
        complete_record = (
            isinstance(recorded_scale, list) and len(recorded_scale) == 3
            and all(_is_number(v) and v > 0 for v in recorded_scale)
            and isinstance(shrink, dict)
            and all(axis in shrink and _is_number(shrink[axis]) for axis in 'xyz')
        )
        scale_matches = (complete_record and all(
            math.isclose(float(scale[i]), float(recorded_scale[i]), rel_tol=1e-6, abs_tol=1e-6)
            for i in range(3)))
        if not complete_record or not scale_matches:
            add('print_calibration', 'review', 'The print calibration record is incomplete or does not match print_scale.',
                ['Configured print_scale: %r.' % scale,
                 'Recorded print_scale: %r.' % recorded_scale,
                 'Recorded shrinkage axes: %s.' % (', '.join(sorted(shrink)) if isinstance(shrink, dict) else 'none')],
                'Re-run calibration for all three axes and apply the resulting record and scale together.',
                gate='print')
        else:
            add('print_calibration', 'pass', 'The three-axis print scale matches a complete calibration record.',
                ['Configured print_scale: %r.' % scale,
                 'Measured shrinkage: %s.' % ', '.join('%s %.3f%%' % (axis, shrink[axis]) for axis in 'xyz')],
                gate='print')

    add('postbuild_geometry', 'unverified', 'Final case geometry has not been checked by this pre-build assessment.',
        ['Solid validity, intersections, minimum wall thickness, cutout placement, assembly/removal paths and access require the built STEP parts.'],
        'After building, run the geometry quality gate against every STEP part before calling the case printable.',
        gate='postbuild')

    statuses = [c['status'] for c in checks]
    blockers = sum(s == 'blocker' for s in statuses)
    review_count = sum(s == 'review' for s in statuses)
    unverified = sum(s == 'unverified' for s in statuses)
    if blockers:
        status = 'blocked'
    elif review_count:
        status = 'review'
    elif unverified:
        status = 'unverified'
    else:
        status = 'ready'
    build_checks = [check for check in checks if check['gate'] == 'build']
    build_gates_clear = all(check['status'] == 'pass' for check in build_checks)
    print_checks = [check for check in checks if check['gate'] in ('build', 'print', 'postbuild')]
    print_gates_clear = all(check['status'] == 'pass' for check in print_checks)
    build_blockers = sum(check['status'] == 'blocker' for check in build_checks)
    build_reviews = sum(check['status'] == 'review' for check in build_checks)
    return {
        'assessment_version': ASSESSMENT_VERSION,
        'status': status,
        'ready_to_build': build_blockers == 0 and build_reviews == 0 and build_gates_clear,
        'ready_to_print': print_gates_clear,
        'counts': {'blockers': blockers, 'review': review_count, 'unverified': unverified,
                   'passed': sum(s == 'pass' for s in statuses)},
        'board': {'footprints': len(footprints), 'mounting_holes': len(holes),
                  'outline_mm': outline, 'thickness_mm': thickness},
        'suggestions': proposed,
        'covered': suggestions.get('covered', []),
        'checks': checks,
    }


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('board', help='KiCad .kicad_pcb file')
    ap.add_argument('config', nargs='?', help='CRADL JSON config (defaults to the board sidecar if present)')
    ap.add_argument('--json', action='store_true', help='emit the complete assessment as JSON')
    ap.add_argument('--strict', action='store_true', help='return non-zero unless build inputs are cleared')
    args = ap.parse_args(argv)
    board_path = os.path.abspath(args.board)
    config_path = args.config or os.path.splitext(board_path)[0] + '.cradl.json'
    config_path = os.path.abspath(config_path)
    if args.config and not os.path.isfile(config_path):
        ap.error('configuration does not exist: %s' % config_path)
    cfg = json.load(open(config_path, encoding='utf-8')) if os.path.isfile(config_path) else {}
    board = cradl_kicad.read_board(board_path)
    report = assess(board, cfg, os.path.dirname(config_path))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print('CRADL design assessment v%d: %s' % (report['assessment_version'], report['status'].upper()))
        print('Inputs cleared to start a build: %s' % ('yes' if report['ready_to_build'] else 'no'))
        print('Ready to print: %s' % ('yes' if report['ready_to_print'] else 'no'))
        print('Counts: %d blockers, %d review items, %d unverified gates, %d passed checks' %
              tuple(report['counts'][k] for k in ('blockers', 'review', 'unverified', 'passed')))
        for check in report['checks']:
            if check['status'] == 'pass':
                continue
            print('\n[%s] %s' % (check['status'].upper(), check['summary']))
            for line in check['evidence']:
                print('  - %s' % line)
            if check['next_step']:
                print('  Next: %s' % check['next_step'])
        print('\nFeature candidates:')
        for item in report['suggestions']:
            print('  %s — classification %s, geometry %s; review required' %
                  (item['id'], item.get('classification_confidence', item.get('confidence', 'unrated')),
                   item.get('geometry_confidence', 'unrated')))
    return 1 if args.strict and not report['ready_to_build'] else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
