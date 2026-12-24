#!/usr/bin/env python3
"""cradl_calibrate.py -- a calibration print for a CRADL case, and what to make of it.

Resin shrinks as it cures (Siraya Tech: 1.5-2 % per axis), more than a CRADL case's clearances, and
by an amount that depends on the printer, its settings and the cure. One print, measured cured,
pins it down before the case is printed. It is made from the case's own board and numbers:

    CRADL_BOARD=OUT/board.json CRADL_CONFIG=CRADL.json CRADL_OUT=CALDIR freecadcmd cradl_calibrate.py
        -> CALDIR/calibration.step, calibration.stl, calibration.json (every feature's nominal size)
    python3 cradl_calibrate.py measure CALDIR/calibration.json [--apply CRADL.json]
        (after filling in each feature's "measured", mm)

The print (unscaled, flat on the plate, oriented as the case's pieces will be):

  - a tray the board drops into: walls `edge_clear` off its outline, a floor `back_wall` thick at
    the corners (the board rests on it). Outer and inner sizes: shrinkage on X and Y over the
    case's own size. Drop the real board in: it should go in, and sit flat.
  - the board's mounting holes, where the board has them: the insert's hole along the board's top
    edge, the screw's clearance along its bottom: their spans (outside to outside) are two more
    readings, and the board's holes should line up with them.
  - two pillars as tall as the case's front piece (`cal_height`, 18 mm): shrinkage on Z.
  - a comb of slots for the board's edge, its thickness plus 0, 0.05, 0.1, 0.15, 0.2, 0.3 mm: slide
    the real board into each; the tightest it enters is the printer's fit (a board does not shrink).
  - fins 0.6, 0.8, 1.0, 1.1 and 1.6 mm thick (the walls in use): as printed, against nominal.
  - a notch at the board's top-left corner (KiCad's view, from the front): which way is X.

measure fits each axis's shrinkage s by least squares (measured = (1 - s) nominal), gives the
print scale 1 / (1 - s) per axis, how much undersize holes and fins come out beyond that, and the
fit the comb found; --apply writes 'print_scale' and 'calibration' into the config, and
cradl_case.py then exports each piece scaled for printing too (NAME_print.step).
"""
import json
import os
import sys

GAPS = [0.0, 0.05, 0.1, 0.15, 0.2, 0.3]
FINS = [0.6, 0.8, 1.0, 1.1, 1.6]


def make():
    import FreeCAD as App
    import Part
    import Mesh

    spec = json.load(open(os.environ['CRADL_BOARD']))
    cfg = json.load(open(os.environ['CRADL_CONFIG']))
    out = os.environ.get('CRADL_OUT', '.')
    os.makedirs(out, exist_ok=True)
    g = cfg.get('edge_clear', 0.3)
    W = cfg.get('cal_wall', 3.0)               # the tray's walls: stiff enough to measure across
    tp = cfg.get('back_wall', 1.0)
    bt = spec['board']['thickness']
    H = cfg.get('cal_height', 18.0)
    screw = cfg.get('screw', [3.4, 6.2, 2.2])
    insert = cfg.get('insert', [4.0, 4.6])
    ox0, oy0, ox1, oy1 = spec['board']['outline']

    def box(x0, x1, y0, y1, z0, z1):
        return Part.makeBox(x1 - x0, y1 - y0, z1 - z0, App.Vector(x0, y0, z0))

    def cyl(x, y, z0, z1, d):
        return Part.makeCylinder(d / 2, z1 - z0, App.Vector(x, y, z0))

    # board frame -> print frame: x = X, y = -Y (seen from the front, as the board's STEP)
    ix0, ix1, iy0, iy1 = ox0 - g, ox1 + g, -(oy1 + g), -(oy0 - g)       # the opening
    ex0, ex1, ey0, ey1 = ix0 - W, ix1 + W, iy0 - W, iy1 + W              # outside
    top = tp + bt + 0.6                                                  # the board sits below the rim
    shape = box(ex0, ex1, ey0, ey1, 0, top).cut(box(ix0, ix1, iy0, iy1, -1, top + 1))
    # the floor: corner tabs round the holes (the board rests on them), not a full plate
    holes = sorted(spec['holes'], key=lambda h: (h['y'], h['x']))
    tabs = []
    for h in holes:
        hx, hy = h['x'], -h['y']
        tx0, tx1 = (ix0, hx + 6) if hx < (ox0 + ox1) / 2 else (hx - 6, ix1)
        ty0, ty1 = (hy - 6, iy1) if -hy < (oy0 + oy1) / 2 else (iy0, hy + 6)
        tabs.append(box(tx0, tx1, ty0, ty1, 0, tp))
    shape = shape.fuse(tabs)
    features = []
    # holes: the insert's along the top edge (board Y small), the screw's along the bottom
    mid_y = (oy0 + oy1) / 2
    drilled = {}
    for h in holes:
        d = insert[0] if h['y'] < mid_y else screw[0]
        shape = shape.cut(cyl(h['x'], -h['y'], -1, top + 1, d))
        drilled[h['ref']] = (h['x'], h['y'], d)
        features.append({'name': 'hole %s diameter' % h['ref'], 'axis': 'hole', 'nominal': d, 'measured': None})
    for row in ('top', 'bottom'):
        hs = [v for v in drilled.values() if (v[1] < mid_y) == (row == 'top')]
        if len(hs) == 2:
            (xa, _, d), (xb, _, _) = sorted(hs)
            features.append({'name': 'holes along the %s edge, outside to outside' % row, 'axis': 'x',
                             'nominal': round(abs(xb - xa) + d, 3), 'measured': None})
    for col in ('left', 'right'):
        hs = [v for v in drilled.values() if (v[0] < (ox0 + ox1) / 2) == (col == 'left')]
        if len(hs) == 2:
            (xa, ya, da), (xb, yb, db) = sorted(hs, key=lambda v: v[1])
            features.append({'name': 'holes along the %s edge, outside to outside' % col, 'axis': 'y',
                             'nominal': round(abs(yb - ya) + da / 2 + db / 2, 3), 'measured': None})
    features += [
        {'name': 'tray outside, X', 'axis': 'x', 'nominal': round(ex1 - ex0, 3), 'measured': None},
        {'name': 'tray outside, Y', 'axis': 'y', 'nominal': round(ey1 - ey0, 3), 'measured': None},
        {'name': 'tray opening, X', 'axis': 'x', 'nominal': round(ix1 - ix0, 3), 'measured': None},
        {'name': 'tray opening, Y', 'axis': 'y', 'nominal': round(iy1 - iy0, 3), 'measured': None},
    ]
    # pillars for Z, on the two outside corners away from the notch
    P = 5.0
    for px, py, nm in ((ex1, ey0, 'bottom right'), (ex0, ey0, 'bottom left')):
        x0 = px if px == ex1 else px - P
        shape = shape.fuse(box(x0, x0 + P, py, py + P, 0, H))
        features.append({'name': 'pillar %s, height' % nm, 'axis': 'z', 'nominal': H, 'measured': None})
    # the comb, outside the top wall: slots for the board's edge
    sw, sl, sd, pitch = 3.0, 8.0, 5.0, 6.0
    n = len(GAPS)
    cx0 = (ex0 + ex1) / 2 - n * pitch / 2
    comb = box(cx0, cx0 + n * pitch, ey1, ey1 + sl, 0, sd + 1.0)
    for k, gap in enumerate(GAPS):
        w = bt + gap
        x = cx0 + pitch * (k + 0.5)
        comb = comb.cut(box(x - w / 2, x + w / 2, ey1 + 1.0, ey1 + sl + 1, 1.0, sd + 2))
    shape = shape.fuse(comb)
    features.append({'name': 'comb: the tightest slot the board enters (0 = left, the board\'s '
                             'thickness + %s mm)' % ', '.join('%g' % v for v in GAPS),
                     'axis': 'fit', 'slots_mm': [round(bt + v, 3) for v in GAPS], 'measured': None})
    # fins outside the bottom wall
    fx = (ex0 + ex1) / 2 - len(FINS) * 5 / 2
    for k, t in enumerate(FINS):
        x = fx + 5 * k + 2.5
        shape = shape.fuse(box(x - t / 2, x + t / 2, ey0 - 6, ey0 + 0.5, 0, 6))
        features.append({'name': 'fin %g mm, thickness' % t, 'axis': 'fin', 'nominal': t, 'measured': None})
    # the notch: the board's top-left corner (X min, Y min: print x min, y max)
    notch = Part.makePolygon([App.Vector(ex0 - 0.1, ey1 + 0.1, -1), App.Vector(ex0 + 4, ey1 + 0.1, -1),
                              App.Vector(ex0 - 0.1, ey1 - 4, -1), App.Vector(ex0 - 0.1, ey1 + 0.1, -1)])
    shape = shape.cut(Part.Face(notch).extrude(App.Vector(0, 0, top + 2)))
    shape = shape.removeSplitter()
    step = os.path.join(out, 'calibration.step')
    shape.exportStep(step)
    Mesh.Mesh(shape.tessellate(0.02)).write(os.path.join(out, 'calibration.stl'))
    cal = {'_how': ("print unscaled, flat, oriented as the case's pieces will be; cure it as they will be; "
                    "measure each feature cured (calipers), fill in 'measured' (mm; the comb: the slot's "
                    "index); then: python3 cradl_calibrate.py measure THIS.json [--apply CRADL.json]"),
           'board_thickness': bt, 'edge_clear': g, 'clear': cfg.get('clear', 0.25),
           'volume_cm3': round(shape.Volume / 1000, 2), 'valid': shape.isValid(), 'features': features}
    json.dump(cal, open(os.path.join(out, 'calibration.json'), 'w'), indent=1)
    b = shape.BoundBox
    print('%s: %.1f x %.1f x %.1f mm, %.1f cm3%s; %d features to measure'
          % (step, b.XLength, b.YLength, b.ZLength, shape.Volume / 1000, '' if shape.isValid() else ', NOT VALID',
             len(features)))


def shrink(pairs):
    """least squares of measured = (1 - s) nominal"""
    num = sum(m * n for n, m in pairs)
    den = sum(n * n for n, m in pairs)
    return 1 - num / den


def measure(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('calibration')
    ap.add_argument('--apply', help='a CRADL config to write print_scale and calibration into')
    a = ap.parse_args(argv)
    cal = json.load(open(a.calibration))
    done = [f for f in cal['features'] if f.get('measured') is not None]
    s, scale, spread = {}, {}, {}
    for ax in 'xyz':
        pairs = [(f['nominal'], float(f['measured'])) for f in done if f['axis'] == ax]
        if not pairs:
            continue
        s[ax] = shrink(pairs)
        scale[ax] = 1 / (1 - s[ax])
        spread[ax] = max(abs(m / n - (1 - s[ax])) for n, m in pairs) * 100
        print('%s: shrinks %.2f %% (%d readings, each within %.2f %%): print at %.4f'
              % (ax.upper(), s[ax] * 100, len(pairs), spread[ax], scale[ax]))
    sxy = (s.get('x', 0) + s.get('y', 0)) / max(1, ('x' in s) + ('y' in s))
    holes = [(f['nominal'], float(f['measured'])) for f in done if f['axis'] == 'hole']
    hole_off = None
    if holes:
        hole_off = sum(m - n * (1 - sxy) for n, m in holes) / len(holes)
        print('holes: %+.3f mm on the diameter beyond shrinkage (negative: undersize; the resin\'s bleed)' % hole_off)
    fins = [(f['nominal'], float(f['measured'])) for f in done if f['axis'] == 'fin']
    fin_off = None
    if fins:
        fin_off = sum(m - n for n, m in fins) / len(fins)
        thin = [n for n, m in fins if m <= 0.05]
        print('fins: %+.3f mm on thickness as printed%s' % (fin_off, '; did not print: %s' % thin if thin else ''))
    fit = next((f for f in done if f['axis'] == 'fit'), None)
    fit_gap = None
    if fit is not None:
        k = int(fit['measured'])
        fit_gap = GAPS[k]
        print('fit: the tightest slot the board enters is %s, its thickness + %.2f mm (with the case printed '
              'scaled, its clearances can be that tight)' % ('the first' if k == 0 else 'number %d' % k, fit_gap))
    result = {'shrink_pct': {k: round(v * 100, 3) for k, v in s.items()},
              'print_scale': [round(scale.get(ax, 1.0), 5) for ax in 'xyz'],
              'hole_offset_mm': None if hole_off is None else round(hole_off, 3),
              'fin_offset_mm': None if fin_off is None else round(fin_off, 3),
              'fit_gap_mm': fit_gap}
    if a.apply:
        cfg = json.load(open(a.apply))
        cfg['print_scale'] = result['print_scale']
        cfg['calibration'] = result
        json.dump(cfg, open(a.apply, 'w'), indent=1)
        open(a.apply, 'a').write('\n')
        print('wrote %s: print_scale %s' % (a.apply, result['print_scale']))
    return result


if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] == 'measure':
    measure(sys.argv[2:])
elif 'CRADL_BOARD' in os.environ:
    make()
elif __name__ == '__main__':
    print(__doc__)
