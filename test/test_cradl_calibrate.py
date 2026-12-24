#!/usr/bin/env python3
"""test_cradl_calibrate.py -- cradl_calibrate.py's measure: shrinkage back from measurements made
with a known one, the print scale, holes' and fins' offsets, the comb's fit, and --apply.

    python3 test/test_cradl_calibrate.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import cradl_calibrate as cc   # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


sx, sy, sz = 0.018, 0.016, 0.010          # what the resin did
feats = [
    {'axis': 'x', 'nominal': 92.8}, {'axis': 'x', 'nominal': 86.8}, {'axis': 'x', 'nominal': 80.08},
    {'axis': 'y', 'nominal': 56.8}, {'axis': 'y', 'nominal': 50.8}, {'axis': 'y', 'nominal': 47.7},
    {'axis': 'z', 'nominal': 18.0}, {'axis': 'z', 'nominal': 18.0},
    {'axis': 'hole', 'nominal': 4.0}, {'axis': 'hole', 'nominal': 3.4},
    {'axis': 'fin', 'nominal': 0.6}, {'axis': 'fin', 'nominal': 1.6},
    {'axis': 'fit', 'slots_mm': [1.6 + g for g in cc.GAPS]},
]
shr = {'x': sx, 'y': sy, 'z': sz}
sxy = (sx + sy) / 2
for f in feats:
    if f['axis'] in shr:
        f['measured'] = f['nominal'] * (1 - shr[f['axis']])
    elif f['axis'] == 'hole':
        f['measured'] = f['nominal'] * (1 - sxy) - 0.12          # bleed: holes 0.12 mm small
    elif f['axis'] == 'fin':
        f['measured'] = f['nominal'] + 0.05
    else:
        f['measured'] = 2                                        # the board enters slot 2: +0.1 mm
fd, path = tempfile.mkstemp(suffix='.json')
os.close(fd)
json.dump({'features': feats}, open(path, 'w'))
fd, cfgp = tempfile.mkstemp(suffix='.json')
os.close(fd)
json.dump({'clear': 0.25}, open(cfgp, 'w'))
r = cc.measure([path, '--apply', cfgp])
check('X shrinkage back', abs(r['shrink_pct']['x'] - 1.8) < 1e-6, str(r['shrink_pct']))
check('Y shrinkage back', abs(r['shrink_pct']['y'] - 1.6) < 1e-6)
check('Z shrinkage back', abs(r['shrink_pct']['z'] - 1.0) < 1e-6)
check('the print scale: 1 / (1 - s)', abs(r['print_scale'][0] - 1 / (1 - sx)) < 1e-5 and abs(r['print_scale'][2] - 1 / (1 - sz)) < 1e-5,
      str(r['print_scale']))
check('holes: the bleed beyond shrinkage', abs(r['hole_offset_mm'] + 0.12) < 1e-3, str(r['hole_offset_mm']))
check('fins: as printed', abs(r['fin_offset_mm'] - 0.05) < 1e-3)
check('the comb: slot 2 is +0.1 mm', abs(r['fit_gap_mm'] - 0.1) < 1e-9)
cfg = json.load(open(cfgp))
check('--apply writes print_scale and keeps the rest', cfg.get('print_scale') == r['print_scale'] and cfg['clear'] == 0.25)
# a single unmeasured feature is skipped, not taken as zero
feats[0]['measured'] = None
json.dump({'features': feats}, open(path, 'w'))
r2 = cc.measure([path])
check('an unmeasured feature is skipped', abs(r2['shrink_pct']['x'] - 1.8) < 1e-6)
os.unlink(path)
os.unlink(cfgp)
sys.exit(1 if fails else 0)
