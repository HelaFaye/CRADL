#!/usr/bin/env python3
"""cradl_plan.py -- what the case will have, drawn flat in the board's coordinates, in a second: the
KiCad window puts these on a user layer of the board (the preview), so a misplaced opening or flap is
seen before a build of minutes. `cradl preview` prints them.

    python3 cradl_plan.py BOARD.kicad_pcb CRADL.json [CASEDIR] [--json]

Shapes, each a polygon or a circle with a label:

  - the case's outline: the board grown by edge_clear and the wall;
  - each opening: where it goes through its wall, from the board's edge to the case's outside. Its
    span along the wall is the last build's (CASEDIR/report.json, opening_spans: cut from the part's
    3D model where it meets the wall) when the opening is unchanged since; otherwise estimated from
    the courtyard grown by the plug margin (or its W, centred), and labelled approx.;
  - each button flap: its trapezoid (hinge, free end, widths) and the slot round it, its length from
    the resin as the build sizes it (cradl_strength.snap_length);
  - each pin (a snapped case) or screw at the mounting holes;
  - each jumper's access hole (the last build's, with what blocks it where something does; else
    estimated from the footprint as the build sizes it);
  - the air pockets and windows (the rule areas, labelled).

The defaults are cradl_case.py's own (read from its DEFAULTS), so the preview and the build agree.
Snaps are placed by the build and are not drawn.
"""
import ast
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cradl_kicad  # noqa: E402


def case_defaults():
    """cradl_case.py's DEFAULTS, read from its source (it needs FreeCAD to import)"""
    tree = ast.parse(open(os.path.join(HERE, 'cradl_case.py'), encoding='utf-8').read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'DEFAULTS' for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit('cradl_plan.py: no DEFAULTS in cradl_case.py')


def settings(cfg):
    s = case_defaults()
    for k, v in cfg.items():
        if isinstance(v, dict) and isinstance(s.get(k), dict):
            s[k] = dict(s[k], **v)
        else:
            s[k] = v
    return s


def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def flap_strain(cfg, factor):
    """the strain a flap's hinge may bend to: the resin's, as cradl_case.py works it out"""
    try:
        import cradl_resins
        import cradl_strength as cs
        mat = cfg.get('material', {})
        catalog = mat.get('catalog', 'materials/resins.json')
        if not os.path.exists(catalog):
            catalog = os.path.join(HERE, catalog)
        resin = next((r for r in cradl_resins.resins(catalog) if mat.get('name', 'Blu').lower() in r['name'].lower()), None)
        if resin:
            return cs.snap_strain(resin['strength'], resin['modulus'], factor), resin['name']
    except Exception:
        pass
    return 0.008, None


def flap_length(t, y, strain):
    return math.sqrt(1.5 * t * y / strain)          # cradl_strength.snap_length, without numpy


def trapezoid(at, toward, back_len, fwd_len, w_root, w_free):
    px, py = at
    d = math.dist(at, toward) or 1.0
    dx, dy = (toward[0] - px) / d, (toward[1] - py) / d
    nx, ny = -dy, dx
    rx, ry = px - dx * back_len, py - dy * back_len
    fx, fy = px + dx * fwd_len, py + dy * fwd_len
    return [[rx + nx * w_root / 2, ry + ny * w_root / 2], [fx + nx * w_free / 2, fy + ny * w_free / 2],
            [fx - nx * w_free / 2, fy - ny * w_free / 2], [rx - nx * w_root / 2, ry - ny * w_root / 2]]


def plan(board, cfg, report=None):
    s = settings(cfg)
    built = {}
    for sp in (report or {}).get('opening_spans', []):
        built.setdefault(sp['ref'], []).append(sp)
    ox0, oy0, ox1, oy1 = board['board']['outline']
    g = s['edge_clear'] + s['wall']
    shapes = [{'kind': 'case', 'label': 'case outline', 'polygon': rect(ox0 - g, oy0 - g, ox1 + g, oy1 + g)}]

    # The preview may be called on the source board (before auto.json exists) or on the
    # derived board manifest written by cradl build. In either case, show only the 2D
    # cable centerline and label it explicitly as unverified.
    cable_routes = list(board.get('cable_routes', []))
    if not cable_routes:
        try:
            import cradl_auto
            synthesized = cradl_auto.synthesize(board, cfg)
            cable_routes = synthesized.get('board', {}).get('cable_routes', [])
        except (KeyError, TypeError, ValueError):
            cable_routes = []
    for route in cable_routes:
        points = route.get('points', [])
        if len(points) < 2:
            continue
        shapes.append({
            'kind': 'cable_route',
            'label': '%s cable route candidate (%s mm OD) - UNVERIFIED'
                     % (route.get('ref', 'connector'), route.get('cable_diameter_mm', '?')),
            'polyline': [list(p) for p in points],
            'side': route.get('side'),
            'review_required': True,
            'route_kind': route.get('route_kind'),
            'wall': route.get('wall'),
        })
    for o in board.get('openings', []):
        cx0, cy0, cx1, cy1 = o['courtyard']
        m = s['plug_margin'] if not o.get('shape') else (o['shape'] if o['shape'] > 0 else s.get('shape_margin', 0.5))
        wall = o['wall']
        same = [sp['span'] for sp in built.get(o['ref'], [])
                if (sp['wall'], sp['size'], sp['part'], sp['shape']) == (wall, o['size'], o['part'], o['shape'])]
        if same:
            spans, note = same, 'from the last build'
        else:
            lo, hi = (cx0, cx1) if wall in ('top', 'bottom') else (cy0, cy1)
            if o.get('size'):
                mid = (lo + hi) / 2
                spans = [[mid - o['size'][0] / 2, mid + o['size'][0] / 2]]
            else:
                spans = [[lo - m, hi + m]]
            note = 'approx.'
        for a0, a1 in spans:
            if wall in ('top', 'bottom'):
                y_in, y_out = (oy0, oy0 - g) if wall == 'top' else (oy1, oy1 + g)
                poly = rect(a0, min(y_in, y_out), a1, max(y_in, y_out))
            else:
                x_in, x_out = (ox0, ox0 - g) if wall == 'left' else (ox1, ox1 + g)
                poly = rect(min(x_in, x_out), a0, max(x_in, x_out), a1)
            shapes.append({'kind': 'opening', 'label': '%s opening (%s, %s)' % (o['ref'], wall, note), 'polygon': poly,
                           'ref': o['ref'], 'from_build': bool(same)})
    for bt in cfg.get('buttons', []):
        t_f, travel, gap = bt.get('flap', 0.8), bt.get('travel', 0.25), bt.get('gap', 0.05)
        wr, wf = bt.get('width', [3.0, 5.0])
        sl, reach = bt.get('slot', 0.5), bt.get('reach', 2.0)
        strain, _ = flap_strain(cfg, bt.get('factor', 0.4))
        L = flap_length(t_f, travel + gap, strain)
        name = bt.get('name', 'button')
        shapes.append({'kind': 'flap', 'label': '%s flap (%.1f mm long)' % (name, L + reach),
                       'polygon': trapezoid(bt['at'], bt['free_toward'], L, reach, wr, wf), 'side': bt.get('piece')})
        shapes.append({'kind': 'slot', 'label': '', 'side': bt.get('piece'),
                       'polygon': trapezoid(bt['at'], bt['free_toward'], L, reach + sl, wr + 2 * sl, wf + 2 * sl)})
        shapes.append({'kind': 'press', 'label': '', 'circle': [bt['at'][0], bt['at'][1], bt.get('cup', [1.8, 0.9])[0] / 2]})
    snap = s.get('fasten') == 'snap'
    for h in board.get('holes', []):
        r = (h['drill'] - 2 * s['peg']['clear']) / 2 if snap else s['screw'][0] / 2
        shapes.append({'kind': 'pin' if snap else 'screw', 'label': '%s %s' % (h['ref'], 'pin' if snap else 'screw'),
                       'circle': [h['x'], h['y'], round(r, 3)]})
    if report and 'access' in report:
        for a in report['access']:
            blocked = a.get('blocked_by')
            shapes.append({'kind': 'access', 'label': '%s access%s' % (a['name'], ' BLOCKED by %s' % ', '.join(blocked) if blocked else ''),
                           'polygon': rect(*a['box']), 'side': a['side'], 'blocked': bool(blocked)})
    else:
        acc = dict(s['access'])
        for f in board['footprints']:
            a = f.get('access')
            if a == 'none' or not (f.get('jumper') or a):
                continue
            cx0, cy0, cx1, cy1 = f['courtyard']
            mx, my = (cx0 + cx1) / 2, (cy0 + cy1) / 2
            W, H = a if isinstance(a, list) else (max(cx1 - cx0 + 2 * acc['margin'], acc['min']), max(cy1 - cy0 + 2 * acc['margin'], acc['min']))
            shapes.append({'kind': 'access', 'label': '%s access (approx.)' % f['ref'], 'side': f['side'],
                           'polygon': rect(mx - W / 2, my - H / 2, mx + W / 2, my + H / 2), 'blocked': False})
        for ap in s.get('access_points', []):
            w_, h_ = ap.get('size', [acc['min'], acc['min']])
            x_, y_ = ap['at']
            shapes.append({'kind': 'access', 'label': '%s access (approx.)' % ap.get('name', 'access point'),
                           'side': ap.get('side', 'front'), 'polygon': rect(x_ - w_ / 2, y_ - h_ / 2, x_ + w_ / 2, y_ + h_ / 2), 'blocked': False})
    for p in board.get('pockets', []):
        shapes.append({'kind': 'pocket', 'label': p['name'], 'polygon': rect(*p['box']), 'side': p['side']})
    for w in board.get('windows', []):
        shapes.append({'kind': 'window', 'label': w['name'], 'polygon': rect(*w['box']), 'side': w['side']})
    for sh in shapes:
        if 'polygon' in sh:
            sh['polygon'] = [[round(x, 3), round(y, 3)] for x, y in sh['polygon']]
        if 'circle' in sh:
            sh['circle'] = [round(v, 3) for v in sh['circle']]
    return shapes


def main(argv):
    args = [a for a in argv[1:] if not a.startswith('--')]
    if len(args) < 2:
        print(__doc__)
        return 2
    board = cradl_kicad.read_board(args[0])
    cfg = json.load(open(args[1]))
    rep = os.path.join(args[2], 'report.json') if len(args) > 2 else None
    shapes = plan(board, cfg, json.load(open(rep)) if rep and os.path.exists(rep) else None)
    if '--json' in argv:
        print(json.dumps({'shapes': shapes}, indent=1))
    else:
        for sh in shapes:
            if sh['label']:
                where = sh.get('circle') or [round(v, 2) for v in sh['polygon'][0]]
                print('%-8s %s  at %s' % (sh['kind'], sh['label'], where))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
