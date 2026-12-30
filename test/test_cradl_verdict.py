#!/usr/bin/env python3
"""test_cradl_verdict.py -- cradl_verdict.py (verdicts, the fix applied, presets) and cradl_schema.py
(paths, parsing, checking a config) on hand-made inputs.

    python3 test/test_cradl_verdict.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import cradl_schema as sc    # noqa: E402
import cradl_verdict as cv   # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


def row(load, governs, t0, stress, defl, needs, limit=0.25, allow=17.0, rib=None):
    r = {'load': load, 'governs': governs, 't0_mm': t0, 'stress_mpa': stress, 'allowable_mpa': allow,
         'deflection_mm': defl, 'limit_mm': limit, 'set_by': 'stress', 'needs_mm': needs}
    if rib is not None:
        r['rib'] = rib
    return r


RIB = {'piece': 'front', 'from': [43.0, -0.15], 'to': [43.0, 2.65], 'width': 2.0, 'z': [0.0, 17.95], 'load': 'grip'}
ST = {'material': 'Blu', 'resins': [
    {'resin': 'Blu', 'walls_mm': {'back_wall': 1.2, 'top_wall': 1.06, 'wall': 2.0}, 'ribs': [RIB], 'rows': [
        row('thumb', 'back_wall', 1.2, 12.98, 0.058, 1.05),             # passes, could be thinner
        row('finger', 'top_wall', 1.1, 15.66, 0.193, 1.06),             # passes, no real room
        row('grip', 'wall', 2.0, 26.93, 0.245, 2.52, limit=0.3, rib=RIB),
        row('soft', 'top_wall', 1.1, 9.0, 0.40, 1.31),                  # bends too far
        row('weak', 'back_wall', 1.2, 20.0, 0.1, 1.31)]},              # too weak, room to grow
    {'resin': 'Other', 'walls_mm': {'wall': 1.5}, 'ribs': [], 'rows': [row('grip', 'wall', 2.0, 10.0, 0.1, 1.5)]}]}

vs = {v['load']: v for v in cv.verdicts(ST)}
check('thumb: strong enough, says the back could be 1.1 mm', vs['thumb']['ok'] and 'could be 1.1 mm' in vs['thumb']['text'], vs['thumb']['text'])
check('finger: strong enough, nothing to gain', vs['finger']['ok'] and 'could be' not in vs['finger']['text'])
check('grip: too weak, past its room: a rib 2.0 wide and 2.8 deep', not vs['grip']['ok'] and vs['grip']['fix']['rib'] == RIB
      and '2.0 mm wide and 2.8 mm deep' in vs['grip']['text'], vs['grip']['text'])
check('soft: too bendy, make the front 1.4 mm', not vs['soft']['ok'] and 'too bendy' in vs['soft']['text']
      and vs['soft']['fix'] == {'wall': 'top_wall', 'mm': 1.4}, vs['soft']['text'])
check('weak: too weak, make the back 1.4 mm', vs['weak']['fix'] == {'wall': 'back_wall', 'mm': 1.4} and 'too weak' in vs['weak']['text'])
check('another resin named: its own rows', [v['load'] for v in cv.verdicts(ST, 'Other')] == ['grip'] and cv.verdicts(ST, 'Other')[0]['ok'])
cfg = {'wall': 1.6, 'ribs': [{'piece': 'back', 'from': [0, 0], 'to': [1, 0], 'width': 1}, {'piece': 'front', 'load': 'old'}]}
new = cv.apply_walls(cfg, ST)
check('apply: walls up to 0.1 mm', (new['back_wall'], new['top_wall'], new['wall']) == (1.2, 1.1, 2.0), str(new))
check("apply: hand-placed ribs kept, the check's old ones replaced", new['ribs'] == [cfg['ribs'][0], RIB], str(new['ribs']))
check('apply: the config passed in untouched', cfg['wall'] == 1.6 and len(cfg['ribs']) == 2)
g = cv.preset_load('grip on a long side', [10, 10])
check('a grip preset lands on its side, whatever the place', g['at'] == {'edge': '+y'} and g['push'] == '-y' and g['governs'] == 'wall')
t = cv.preset_load('thumb on the back', {'ref': 'U1'})
check('a thumb preset at a part', t == {'name': 'thumb on the back', 'piece': 'back', 'at': {'ref': 'U1'}, 'push': '+z',
                                       'force': 20.0, 'radius': 4.0, 'governs': 'back_wall'}, str(t))

# the schema
c = {}
sc.put(c, 'lip.height', 2.0)
sc.put(c, 'stops.0.z.1', 12.7)
check('put makes the dicts and lists on the way', c == {'lip': {'height': 2.0}, 'stops': [{'z': [None, 12.7]}]}, str(c))
sc.put(c, 'lip.height', None)
check('put None removes', c['lip'] == {})
check('effective: the default where unset', sc.effective({}, 'wall') == 1.6 and sc.effective({'wall': 2}, 'wall') == 2
      and sc.effective({}, 'safety_factor') == 3.0 and sc.effective({}, 'snap.style') == 'inside')
check('parse a place', sc.parse('at', 'ref U1') == {'ref': 'U1'} and sc.parse('at', '12, 3.5') == [12.0, 3.5]
      and sc.parse('at', 'pocket 0') == {'pocket': 0} and sc.parse('at', 'edge +y') == {'edge': '+y'})
check('parse an empty optional: unset', sc.parse('optional_mm', '') is None and sc.parse('mm_list', '0, 6.5') == [0.0, 6.5])
try:
    sc.parse('mm', 'abc')
    check('parse a bad number: refused', False)
except ValueError:
    check('parse a bad number: refused', True)
check('show round-trips', sc.show('at', {'edge': '+y'}) == 'edge +y' and sc.show('mm3', [3.4, 6.2, 2.2]) == '3.4, 6.2, 2.2')
probs = sc.check({'wall': 'thick', 'fasten': 'glue', 'colour': 'red', '_note': 'x', 'lip': {'height': 1.5}})
check('check: a wrong kind, a bad choice, an unknown key; notes ignored', len(probs) == 3 and any('colour' in p for p in probs)
      and any('glue' in p for p in probs) and any('thick' in p for p in probs), str(probs))
check('every table has columns and a new row', all(len(t[2]) >= 3 and isinstance(t[3], dict) for t in sc.TABLES.values()))
sys.exit(1 if fails else 0)
