#!/usr/bin/env python3
"""test_cradl_assess.py -- conservative, read-only design assessment before the CAD build.

    python3 test/test_cradl_assess.py
"""
import copy
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import cradl_assess as ca  # noqa: E402
import cradl_kicad as ck  # noqa: E402
from window_fixtures import BOARD  # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail), flush=True)
    fails += not ok


catalog = os.path.join(ROOT, 'materials', 'resins.json')
board = ck.read_board_text(BOARD)
cfg = {
    'fasten': 'snap',
    'material': {'catalog': catalog, 'name': 'Blu'},
}
before_board = copy.deepcopy(board)
before_cfg = copy.deepcopy(cfg)
report = ca.assess(board, cfg, ROOT)
by_id = {c['id']: c for c in report['checks']}

default_report = ca.assess(board, {}, ROOT)
default_by_id = {c['id']: c for c in default_report['checks']}
check('empty config resolves documented schema defaults including a unique Blu material',
      default_by_id['material']['status'] == 'pass'
      and default_by_id['case_dimensions']['status'] == 'pass'
      and default_report['ready_to_build'] is True,
      str((default_by_id['material']['evidence'], default_report['counts'])))

check('assessment is versioned and returns a structured status',
      report['assessment_version'] == 1 and report['status'] in ('blocked', 'review', 'unverified', 'ready'))
check('known resin and mounting-hole fastening pass their input checks',
      by_id['material']['status'] == 'pass' and by_id['fastening']['status'] == 'pass',
      str((by_id['material']['status'], by_id['fastening']['status'])))
check('missing component models and heuristic features require review',
      by_id['component_models']['status'] == 'review'
      and by_id['feature_review']['status'] == 'review')
check('model resolution is a post-export gate and does not block a first build',
      by_id['model_resolution']['status'] == 'unverified'
      and by_id['model_resolution']['gate'] == 'print'
      and report['ready_to_build'] is True)
check('FEM, print calibration and final STEP validation remain print gates',
      by_id['fem_results']['gate'] == 'print'
      and by_id['print_calibration']['gate'] == 'print'
      and by_id['postbuild_geometry']['gate'] == 'postbuild'
      and report['ready_to_print'] is False)
check('assessment does not mutate board or configuration',
      board == before_board and cfg == before_cfg)

cleared_board = copy.deepcopy(board)
for footprint in cleared_board['footprints']:
    footprint['models'] = ['verified-by-test.step']
    footprint['role'] = 'ignore'
cleared_report = ca.assess(cleared_board, cfg, ROOT)
cleared_by_id = {c['id']: c for c in cleared_report['checks']}
check('build may start after inputs and feature decisions clear, while model/FEM/print gates remain',
      cleared_report['ready_to_build'] is True
      and cleared_report['ready_to_print'] is False
      and cleared_by_id['model_resolution']['status'] == 'unverified'
      and cleared_by_id['fem_results']['status'] == 'unverified',
      str(cleared_report['counts']))

no_holes = dict(board)
no_holes['holes'] = []
without_holes = ca.assess(no_holes, cfg, ROOT)
fastening = next(c for c in without_holes['checks'] if c['id'] == 'fastening')
check('screw/snap fastening without mounting holes is a hard blocker',
      fastening['status'] == 'blocker' and without_holes['status'] == 'blocked',
      str(fastening))

bad_dimensions = ca.assess(board, dict(cfg, wall=-1), ROOT)
dimension_check = next(c for c in bad_dimensions['checks'] if c['id'] == 'case_dimensions')
check('negative wall thickness is a hard blocker',
      dimension_check['status'] == 'blocker' and any('wall must be a positive' in e for e in dimension_check['evidence']),
      str(dimension_check['evidence']))

bad_material = ca.assess(board, {
    'fasten': 'snap',
    'material': {'catalog': catalog, 'name': 'No Such Resin'},
}, ROOT)
material_check = next(c for c in bad_material['checks'] if c['id'] == 'material')
check('unknown material is a hard blocker, not a guessed substitution',
      material_check['status'] == 'blocker' and bad_material['status'] == 'blocked',
      str(material_check['evidence']))

ambiguous_material = ca.assess(board, {
    'fasten': 'snap',
    'material': {'catalog': catalog, 'name': 'Siraya Tech'},
}, ROOT)
ambiguous_check = next(c for c in ambiguous_material['checks'] if c['id'] == 'material_catalog')
check('ambiguous partial material names are rejected rather than taking the first match',
      ambiguous_check['status'] == 'blocker'
      and 'matches multiple catalog entries' in ambiguous_check['evidence'][0],
      str(ambiguous_check['evidence']))

bad_catalog = ca.assess(board, {
    'fasten': 'snap',
    'material': {'catalog': 42, 'name': 'Blu'},
}, ROOT)
catalog_check = next(c for c in bad_catalog['checks'] if c['id'] == 'material_catalog')
check('malformed material catalog path is reported as a blocker',
      catalog_check['status'] == 'blocker' and 'string' in catalog_check['evidence'][0],
      str(catalog_check['evidence']))

invalid_role_text = BOARD.replace(
    '(property "Reference" "U1")',
    '(property "Reference" "U1")\n    (property "CRADL_ROLE" "radIo_module")',
    1,
)
invalid_role_board = ck.read_board_text(invalid_role_text)
invalid_role = ca.assess(invalid_role_board, cfg, ROOT)
role_check = next(c for c in invalid_role['checks'] if c['id'] == 'component_roles')
check('unknown CRADL_ROLE fails closed as a hard blocker',
      role_check['status'] == 'blocker' and invalid_role['status'] == 'blocked'
      and any('U1:' in e for e in role_check['evidence']),
      str(role_check['evidence']))

invalid_access_board = copy.deepcopy(board)
connector_fp = next(fp for fp in invalid_access_board['footprints'] if fp['ref'] == 'J1')
connector_fp.setdefault('fields', {})['CRADL_ACCESS_INTENT'] = 'outside-ish'
invalid_access_report = ca.assess(invalid_access_board, cfg, ROOT)
access_intent_check = next(c for c in invalid_access_report['checks']
                           if c['id'] == 'connector_access_intent')
check('unknown CRADL_ACCESS_INTENT fails closed as a hard blocker',
      access_intent_check['status'] == 'blocker'
      and invalid_access_report['status'] == 'blocked'
      and any('J1:' in e for e in access_intent_check['evidence']),
      str(access_intent_check['evidence']))


calibrated = dict(cfg, print_scale=[1.0183, 1.0163, 1.0101],
                  calibration={'shrink_pct': {'x': 1.8, 'y': 1.6, 'z': 1.0},
                               'print_scale': [1.0183, 1.0163, 1.0101]})
calibrated_report = ca.assess(board, calibrated, ROOT)
calibrated_by_id = {c['id']: c for c in calibrated_report['checks']}
check('calibration metadata written by calibrate --apply is accepted by the config schema',
      calibrated_by_id['config_schema']['status'] == 'pass'
      and calibrated_by_id['print_calibration']['status'] == 'pass',
      str(calibrated_by_id['config_schema']['evidence']))

partial_calibration = dict(cfg, print_scale=[1.0183, 1.0163, 1.0101],
                          calibration={'shrink_pct': {'x': 1.8}, 'print_scale': [1.0183, 1.0163, 1.0101]})
partial_report = ca.assess(board, partial_calibration, ROOT)
partial_gate = next(c for c in partial_report['checks'] if c['id'] == 'print_calibration')
check('a one-axis calibration record cannot certify a three-axis print scale',
      partial_gate['status'] == 'review' and not partial_report['ready_to_print'],
      str(partial_gate['evidence']))

bad_calibration = ca.assess(board, dict(cfg, calibration='not-a-record'), ROOT)
calibration_schema = next(c for c in bad_calibration['checks'] if c['id'] == 'config_schema')
check('malformed calibration metadata is rejected by the config schema',
      calibration_schema['status'] == 'blocker'
      and any('calibration:' in e for e in calibration_schema['evidence']),
      str(calibration_schema['evidence']))

malformed_features = ca.assess(board, dict(cfg, buttons='not-a-list'), ROOT)
feature_analysis = next((c for c in malformed_features['checks'] if c['id'] == 'feature_analysis'), None)
check('malformed feature inputs become a named blocker instead of crashing assessment',
      feature_analysis is not None and feature_analysis['status'] == 'blocker',
      str(feature_analysis['evidence'] if feature_analysis else None))

invalid_scale = ca.assess(board, dict(cfg, print_scale=[1.0, 0.0, 1.0]), ROOT)
scale_check = next(c for c in invalid_scale['checks'] if c['id'] == 'print_calibration')
check('non-positive print scale is a hard blocker',
      scale_check['status'] == 'blocker' and invalid_scale['status'] == 'blocked')

with tempfile.TemporaryDirectory(prefix='cradl-assess-') as tmp:
    board_path = os.path.join(tmp, 'assess.kicad_pcb')
    with open(board_path, 'w', encoding='utf-8') as stream:
        stream.write(BOARD)
    script = os.path.join(ROOT, 'cradl_assess.py')
    plain = subprocess.run([sys.executable, script, board_path, '--json'],
                           capture_output=True, text=True, cwd=tmp)
    try:
        cli_report = json.loads(plain.stdout)
        cli_ok = plain.returncode == 0 and cli_report['status'] in ('blocked', 'review', 'unverified')
    except (ValueError, TypeError):
        cli_report, cli_ok = {}, False
    check('CLI --json emits a machine-readable assessment without FreeCAD or KiCad GUI',
          cli_ok, plain.stderr[-500:])
    strict = subprocess.run([sys.executable, script, board_path, '--strict'],
                            capture_output=True, text=True, cwd=tmp)
    check('--strict allows a first build when mandatory inputs pass even if print gates remain unverified',
          strict.returncode == 0 and 'Inputs cleared to start a build: yes' in strict.stdout,
          'return code %d' % strict.returncode)
    bad_config = os.path.join(tmp, 'invalid.cradl.json')
    with open(bad_config, 'w', encoding='utf-8') as stream:
        json.dump({'wall': -1}, stream)
    blocked = subprocess.run([sys.executable, script, board_path, bad_config, '--strict'],
                             capture_output=True, text=True, cwd=tmp)
    check('--strict blocks mandatory invalid dimensions',
          blocked.returncode == 1 and 'Inputs cleared to start a build: no' in blocked.stdout,
          'return code %d' % blocked.returncode)

sys.exit(1 if fails else 0)
