#!/usr/bin/env python3
"""test_cradl_verify.py -- independently verify force-direction provenance without FreeCAD geometry."""
import os
import sys
import types
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.pop('CRADL_OUT', None)
sys.modules['Part'] = types.ModuleType('Part')
sys.modules['FreeCAD'] = types.ModuleType('FreeCAD')
import cradl_verify as cv  # noqa: E402

solid_fixtures = [
    SimpleNamespace(
        BoundBox=SimpleNamespace(XMin=1.0, YMin=2.0, ZMin=3.0,
                                 XMax=5.0, YMax=8.0, ZMax=9.0),
        Volume=24000.0),
    SimpleNamespace(
        BoundBox=SimpleNamespace(XMin=20.0, YMin=-4.0, ZMin=0.0,
                                 XMax=24.0, YMax=2.0, ZMax=6.0),
        Volume=12000.0),
]
solid_details = cv.step_solid_details(solid_fixtures)

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


check('verify.json schema version covers per-solid geometry details', cv.VERSION == 7, str(cv.VERSION))

check('multi-solid STEP diagnostics retain every island bounds, centre and volume',
      len(solid_details) == 2
      and solid_details[0] == {
          'index': 0,
          'bounds_case_step_mm': [1.0, 2.0, 3.0, 5.0, 8.0, 9.0],
          'center_case_step_mm': [3.0, 5.0, 6.0],
          'volume_cm3': 24.0,
      }
      and solid_details[1]['bounds_case_step_mm'] == [20.0, -4.0, 0.0, 24.0, 2.0, 6.0]
      and solid_details[1]['volume_cm3'] == 12.0,
      str(solid_details))

try:
    cv.step_solid_details([SimpleNamespace(
        BoundBox=SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0,
                                 XMax=float('nan'), YMax=1.0, ZMax=1.0),
        Volume=1.0)])
    malformed_solid_rejected = False
except ValueError:
    malformed_solid_rejected = True
check('non-finite imported solid bounds are rejected by diagnostics',
      malformed_solid_rejected)


def config(name='oblique', piece='back', push='+x', direction=(0.8, 0.6, 0.0)):
    return {'loads': [{
        'name': name, 'piece': piece, 'push': push,
        'force_direction': list(direction) if direction is not None else None,
    }]}


def result(name='oblique', piece='back', push='+x', direction=(0.8, 0.6, 0.0),
           source='explicit', frame='case_step_axes'):
    row = {'load': name, 'piece': piece, 'push': push,
           'force_direction_source': source, 'force_direction_frame': frame}
    if direction is not None:
        row['force_direction_step'] = list(direction)
    return row


explicit_config = config()
explicit_strength = {'loads': [result()]}
explicit_check = cv.validate_strength_force_directions(explicit_strength, explicit_config)
check('explicit oblique vector agrees with config in case STEP axes',
      explicit_check['status'] == 'pass'
      and explicit_check['explicit_rows_checked'] == 1,
      str(explicit_check))

push_config = config(name='legacy push', push='-y', direction=None)
push_strength = {'loads': [result(name='legacy push', push='-y', direction=(0.0, -1.0, 0.0),
                                  source='push')]}
push_check = cv.validate_strength_force_directions(push_strength, push_config)
check('legacy Push default independently resolves to its cardinal unit vector',
      push_check['status'] == 'pass' and push_check['push_rows_checked'] == 1,
      str(push_check))

bad_unit = {'loads': [result(direction=(0.8, 0.5, 0.0))]}
bad_unit_check = cv.validate_strength_force_directions(bad_unit, None)
check('non-unit recorded force vector blocks verification independently of configured-vector comparison',
      bad_unit_check['status'] == 'blocker', str(bad_unit_check))

bad_frame = {'loads': [result(frame='assembly_step_axes')]}
check('wrong force-vector coordinate frame blocks verification',
      cv.validate_strength_force_directions(bad_frame, explicit_config)['status'] == 'blocker')

bad_explicit = {'loads': [result(direction=(0.6, 0.8, 0.0))]}
check('recorded explicit vector must match the configured vector',
      cv.validate_strength_force_directions(bad_explicit, explicit_config)['status'] == 'blocker')

bad_source = {'loads': [result(source='push')]}
check('explicit input cannot be reported as Push-derived',
      cv.validate_strength_force_directions(bad_source, explicit_config)['status'] == 'blocker')

bad_push = {'loads': [result(name='legacy push', push='-y', direction=(1.0, 0.0, 0.0),
                             source='push')]}
check('Push-derived vector must match the recorded cardinal Push direction',
      cv.validate_strength_force_directions(
          bad_push, config(name='legacy push', push='-y', direction=None))['status'] == 'blocker')

bad_bool = {'loads': [result(direction=(True, 0.0, 0.0))]}
check('boolean vector components are rejected',
      cv.validate_strength_force_directions(bad_bool, explicit_config)['status'] == 'blocker')

legacy = {'loads': [{'load': 'oblique', 'piece': 'back', 'push': '+x'}]}
legacy_check = cv.validate_strength_force_directions(legacy, explicit_config)
check('legacy results missing vector and frame provenance remain unverified',
      legacy_check['status'] == 'unverified', str(legacy_check))

no_config = cv.validate_strength_force_directions(explicit_strength, None)
check('explicit vector without its originating config remains unverified',
      no_config['status'] == 'unverified', str(no_config))

missing_strength = cv.validate_strength_force_directions(None, explicit_config)
check('configured loads without strength output remain unverified',
      missing_strength['status'] == 'unverified', str(missing_strength))

no_loads = cv.validate_strength_force_directions({'loads': []}, {'loads': []})
check('empty configured load set passes without requiring FEM rows',
      no_loads['status'] == 'pass', str(no_loads))

orphan = {'loads': [result(name='stale load')]}
check('FEM output that cannot be matched to configured load identity blocks',
      cv.validate_strength_force_directions(orphan, explicit_config)['status'] == 'blocker')

missing_row = cv.validate_strength_force_directions({'loads': []}, explicit_config)
check('configured load with no corresponding result remains unverified',
      missing_row['status'] == 'unverified', str(missing_row))

ambiguous_config = {'loads': [config()['loads'][0], config()['loads'][0]]}
ambiguous_check = cv.validate_strength_force_directions(explicit_strength, ambiguous_config)
check('ambiguous same-name load identities remain unverified rather than contradicting FEM data',
      ambiguous_check['status'] == 'unverified', str(ambiguous_check))

print('%d failure(s)' % fails)
sys.exit(1 if fails else 0)
