#!/usr/bin/env python3
"""cradl_verdict.py -- the strength check's results (cradl_strength.py's strength.json) as verdicts in
plain words, each with its fix, and the fixes applied to a config: what `cradl strength --apply` writes
(cradl_strength.py calls apply_walls), so the window can apply a finished check without running it
again. Also the load presets the window offers (a thumb, a finger, a grip).

    python3 cradl_verdict.py OUTDIR/strength.json
"""
import json
import math
import sys

WALL_WORDS = {'back_wall': 'the back', 'top_wall': 'the front', 'wall': 'the side walls'}


def ceil1(v):
    """up to the next 0.1 mm, as --apply rounds"""
    return math.ceil(v * 10 - 1e-9) / 10


def resin_table(strength, resin=None):
    """the results for one resin: the one checked unless named"""
    name = resin or strength['material']
    return next((t for t in strength['resins'] if t['resin'] == name), strength['resins'][0])


def verdicts(strength, resin=None):
    """one per load: {load, ok, text, fix}; fix is None, {'wall': key, 'mm': t} or {'rib': {...}}"""
    tb = resin_table(strength, resin)
    out = []
    for r in tb['rows']:
        stress_ok = r['stress_mpa'] <= r['allowable_mpa']
        bend_ok = r['deflection_mm'] <= r['limit_mm']
        figures = '%.1f MPa against %.1f allowed; bends %.2f mm, %.2f allowed' % (
            r['stress_mpa'], r['allowable_mpa'], r['deflection_mm'], r['limit_mm'])
        where = WALL_WORDS.get(r['governs'], r['governs'])
        if stress_ok and bend_ok:
            spare = r['needs_mm'] < r['t0_mm'] - 0.05
            out.append({'load': r['load'], 'ok': True, 'fix': None,
                        'text': 'Strong enough. %s.%s' % (figures, ' %s could be %.1f mm.' % (where.capitalize(), ceil1(r['needs_mm']))
                                                         if spare else '')})
            continue
        why = 'too weak' if not stress_ok else 'too bendy'
        rib = r.get('rib')
        if isinstance(rib, dict):
            depth = rib.get('height') or abs((rib['to'][0] - rib['from'][0]) + (rib['to'][1] - rib['from'][1]))
            fix = {'rib': rib, 'wall': r['governs'], 'mm': r['t0_mm']}
            text = ('%s: %s (%s). %s %s no room past %.1f mm: add a rib inside, %.1f mm wide and %.1f mm deep.'
                    % (r['load'].capitalize(), why, figures, where.capitalize(), 'have' if where.endswith('s') else 'has',
                       r['t0_mm'], rib['width'], depth))
        elif isinstance(rib, str):
            fix = None
            text = '%s: %s (%s). %s needs %.2f mm, past its room, and %s.' % (
                r['load'].capitalize(), why, figures, where.capitalize(), r['needs_mm'], rib)
        else:
            fix = {'wall': r['governs'], 'mm': ceil1(r['needs_mm'])}
            text = '%s: %s (%s). Make %s %.1f mm.' % (r['load'].capitalize(), why, figures, where, fix['mm'])
        out.append({'load': r['load'], 'ok': False, 'fix': fix, 'text': text})
    return out


def apply_walls(cfg, strength, resin=None):
    """the config with the check's walls (each up to 0.1 mm) and ribs; hand-placed ribs (no 'load') kept"""
    tb = resin_table(strength, resin)
    cfg = dict(cfg)
    for k, v in tb['walls_mm'].items():
        cfg[k] = ceil1(v)
    cfg['ribs'] = [x for x in cfg.get('ribs', []) if 'load' not in x] + list(tb['ribs'])
    return cfg


PRESETS = {
    # name: what it is, the piece, the push, force N, patch radius mm, the wall it sizes, where by default
    'thumb on the back': ('back', '+z', 20.0, 4.0, 'back_wall', 'a thumb pressing the back while held'),
    'finger on the front': ('front', '-z', 20.0, 4.0, 'top_wall', 'a finger pressing the front (a frame, a button)'),
    'grip on a long side': ('front', '-y', 30.0, 5.0, 'wall', 'a hand squeezing the case across its long sides'),
    'grip on a short side': ('front', '-x', 30.0, 5.0, 'wall', 'a hand squeezing the case across its short sides'),
    'pocket squeeze': ('back', '+z', 50.0, 15.0, 'back_wall', 'pressed flat in a pocket: a wide, firm load'),
}


def preset_load(name, at):
    """a load from a preset, at a place: [X, Y], {'ref': ...}, {'pocket': i} or {'edge': '+y'}"""
    piece, push, force, radius, governs, _ = PRESETS[name]
    if name.startswith('grip'):                       # a grip lands on the case's side, wherever it was asked for
        at = {'edge': '+y' if push[1] == 'y' else '+x'}
    return {'name': name, 'piece': piece, 'at': at, 'push': push, 'force': force, 'radius': radius, 'governs': governs}


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    st = json.load(open(argv[1]))
    vs = verdicts(st)
    for v in vs:
        print('%s %s' % ('ok  ' if v['ok'] else 'FIX ', v['text']))
    print('the case %s' % ('passes every load' if all(v['ok'] for v in vs) else 'needs the fixes above'))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
