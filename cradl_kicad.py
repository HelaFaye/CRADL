#!/usr/bin/env python3
"""cradl_kicad.py -- what CRADL needs from a KiCad board, read from the .kicad_pcb file itself:
no KiCad, no pcbnew (KiCad's SWIG bindings, deprecated since KiCad 9 and planned for removal in
KiCad 11). Writes the same JSON as cradl_board.py (which uses pcbnew), so cradl_case.py reads
either:

    python3 cradl_kicad.py BOARD.kicad_pcb OUT.json

  - board: the outline's bounding box (Edge.Cuts, half its line width included, as KiCad's own
    bounding box does) and the thickness;
  - holes: every mounting hole (a footprint from the MountingHole library, or any footprint whose
    only pads are holes of 2.5 mm or more): X, Y, drill;
  - footprints: reference, side, position, courtyard box (or the footprint's whole extent where it
    has no courtyard), 3D model names, CRADL_TOLERANCE; whether it is a jumper (a reference JP, SJ,
    SB or JMP, or a library or value naming a jumper or solder bridge: the case gives it an access
    hole) and its CRADL_ACCESS field (none: no hole; open: a hole, though not a jumper; WxH: its size);
    and, for cradl_suggest.py, its library name, value, angle and any keep-out zones of its own (a
    radio module's antenna area);
  - openings: footprints with a CRADL_OPENING field (wall, size, part, shape);
  - pockets and windows: rule areas named 'CRADL pocket...' / 'CRADL window...', their side and box;
    the board's other rule areas, named, in rule_areas (an antenna's keep-out, for cradl_suggest.py).

The file's S-expressions are KiCad 6 onwards (properties as `property`, footprints as
`footprint`); KiCad 5's `module` and `fp_text reference` are read too. A footprint's items are
stored in its own frame, mirrored already when it is on the back: they are rotated by its angle
and moved to its position.
"""
import json
import math
import os
import re
import sys

JUMPER_REF = re.compile(r'^(JP|SJ|SB|JMP)\d', re.I)
JUMPER_WORDS = re.compile(r'jumper|solder.?bridge|\bbridge\b', re.I)


def parse_access(text):
    """a CRADL_ACCESS field: 'none' (no hole), 'open' (a hole, though not a jumper) or 'WxH' (a hole that
    size, mm); None for anything else"""
    t = (text or '').strip().lower()
    if t in ('none', 'open'):
        return t
    m = re.match(r'^([0-9.]+)\s*x\s*([0-9.]+)$', t)
    return [float(m.group(1)), float(m.group(2))] if m else None


TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def parse(text):
    """S-expressions to nested lists: atoms as str; quoted strings unescaped"""
    stack, cur, pos = [], [], 0
    n = len(text)
    while pos < n:
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == '':
                break
            raise ValueError('cradl_kicad.py: cannot parse at %d: %r' % (pos, text[pos:pos + 40]))
        pos = m.end()
        if m.group(1):
            stack.append(cur)
            cur = []
        elif m.group(2):
            done = cur
            cur = stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(re.sub(r'\\(.)', r'\1', m.group(3)))
        else:
            cur.append(m.group(4))
    return cur[0] if cur else []


def kids(node, name):
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == name]


def kid(node, name):
    k = kids(node, name)
    return k[0] if k else None


def nums(node, n=None):
    out = [float(v) for v in node[1:] if isinstance(v, str) and re.match(r'^-?[0-9.]+(e-?[0-9]+)?$', v)]
    return out if n is None else out[:n]


def layers_of(node):
    out = []
    for name in ('layer', 'layers'):
        for k in kids(node, name):
            out += [v for v in k[1:] if isinstance(v, str)]
    return out


def width_of(node):
    st = kid(node, 'stroke')
    w = kid(st, 'width') if st else kid(node, 'width')
    return nums(w)[0] if w else 0.0


def shape_points(node):
    """the points that bound a graphic item: line ends, rectangle corners, a circle's box, an
    arc's three points and the extremes it passes, a polygon's vertices"""
    t = node[0].split('_', 1)[-1]                          # gr_line -> line, fp_rect -> rect
    if t in ('line', 'rect'):
        (x0, y0), (x1, y1) = nums(kid(node, 'start'), 2), nums(kid(node, 'end'), 2)
        return [(x0, y0), (x1, y1)] + ([(x0, y1), (x1, y0)] if t == 'rect' else [])
    if t == 'circle':
        (cx, cy), (ex, ey) = nums(kid(node, 'center'), 2), nums(kid(node, 'end'), 2)
        r = math.hypot(ex - cx, ey - cy)
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if t == 'arc':
        p0, pm, p1 = nums(kid(node, 'start'), 2), nums(kid(node, 'mid'), 2), nums(kid(node, 'end'), 2)
        pts = [tuple(p0), tuple(pm), tuple(p1)]
        c = circumcentre(p0, pm, p1)
        if c:
            r = math.hypot(p0[0] - c[0], p0[1] - c[1])
            a0, am, a1 = (math.atan2(p[1] - c[1], p[0] - c[0]) for p in (p0, pm, p1))
            for k in range(4):                             # the axis extremes the arc passes through
                ak = k * math.pi / 2
                if on_arc(a0, am, a1, ak):
                    pts.append((c[0] + r * math.cos(ak), c[1] + r * math.sin(ak)))
        return pts
    if t in ('poly', 'curve'):
        pts = kid(node, 'pts')
        return [tuple(nums(p, 2)) for p in kids(pts, 'xy')] if pts else []
    return []


def circumcentre(a, b, c):
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-12:
        return None
    ux = ((a[0] ** 2 + a[1] ** 2) * (b[1] - c[1]) + (b[0] ** 2 + b[1] ** 2) * (c[1] - a[1]) + (c[0] ** 2 + c[1] ** 2) * (a[1] - b[1])) / d
    uy = ((a[0] ** 2 + a[1] ** 2) * (c[0] - b[0]) + (b[0] ** 2 + b[1] ** 2) * (a[0] - c[0]) + (c[0] ** 2 + c[1] ** 2) * (b[0] - a[0])) / d
    return ux, uy


def on_arc(a0, am, a1, ak):
    """does the arc from a0 through am to a1 pass the angle ak"""
    def ccw(f, t):
        return (t - f) % (2 * math.pi)
    span = ccw(a0, a1)
    if ccw(a0, am) <= span:                                # counter-clockwise from a0 to a1
        return ccw(a0, ak) <= span
    return ccw(a1, ak) <= ccw(a1, a0)


class Placement:
    """a footprint's frame: its items rotated by its angle, then moved to its position. KiCad's
    angles are counter-clockwise on screen, where y points down"""
    def __init__(self, at):
        v = nums(at) if at else [0, 0]
        self.x, self.y = v[0], v[1]
        a = math.radians(v[2]) if len(v) > 2 else 0.0
        self.c, self.s = math.cos(a), math.sin(a)

    def __call__(self, p):
        x, y = p
        return (self.x + x * self.c + y * self.s, self.y - x * self.s + y * self.c)


def bbox(points, grow=0.0):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [round(min(xs) - grow, 3), round(min(ys) - grow, 3), round(max(xs) + grow, 3), round(max(ys) + grow, 3)]


def parse_tolerance(text):
    """'z 0.4' or 'x 0.3 y 0.5 z 0.4' or '0.3' (all axes): extra room per axis, mm (as cradl_board.py)"""
    words = text.replace(',', ' ').split()
    if len(words) == 1:
        return [float(words[0])] * 3
    tol = dict(zip(words[::2], (float(v) for v in words[1::2])))
    return [tol.get(a, 0.0) for a in 'xyz']


def field(fp, name):
    for p in kids(fp, 'property'):
        if len(p) > 2 and p[1] == name:
            return p[2]
    if name == 'Reference':                                # KiCad 5
        for t in kids(fp, 'fp_text'):
            if len(t) > 2 and t[1] == 'reference':
                return t[2]
    return None


def read_board(path):
    return read_board_text(open(path, encoding='utf-8').read(), path)


def read_board_text(text, path='(board)'):
    tree = parse(text)
    if not tree or tree[0] != 'kicad_pcb':
        raise SystemExit('cradl_kicad.py: %s is not a KiCad board' % path)
    gen = kid(tree, 'general')
    thick = kid(gen, 'thickness') if gen else None
    thickness = nums(thick)[0] if thick else 1.6
    edge_pts, edge_w = [], 0.0
    for g in tree[1:]:
        if isinstance(g, list) and g and g[0].startswith('gr_') and 'Edge.Cuts' in layers_of(g):
            edge_pts += shape_points(g)
            edge_w = max(edge_w, width_of(g))
    source_path = os.path.abspath(path) if path and not str(path).startswith('(') else None
    out = {'board': {}, 'source_path': source_path, 'holes': [], 'pockets': [], 'windows': [], 'openings': [], 'cable_routes': [], 'footprints': [], 'rule_areas': []}
    fps = kids(tree, 'footprint') + kids(tree, 'module')
    for fp in fps:
        place = Placement(kid(fp, 'at'))
        lib = fp[1] if len(fp) > 1 and isinstance(fp[1], str) else ''
        nick = lib.split(':', 1)[0] if ':' in lib else ''
        layer = (layers_of(fp) or ['F.Cu'])[0]
        back = layer.startswith('B.')
        ref = field(fp, 'Reference') or ''
        crt_layer = 'B.CrtYd' if back else 'F.CrtYd'
        crt, every = [], []
        for g in fp[1:]:
            if not (isinstance(g, list) and g and g[0].startswith('fp_') and g[0] != 'fp_text'):
                continue
            pts = [place(p) for p in shape_points(g)]
            every += pts
            if crt_layer in layers_of(g):
                crt += pts
            if 'Edge.Cuts' in layers_of(g):               # a footprint's own board edges
                edge_pts += pts
                edge_w = max(edge_w, width_of(g))
        pads = kids(fp, 'pad')
        for pd in pads:
            at, size = kid(pd, 'at'), kid(pd, 'size')
            if at and size:
                cx, cy = place(nums(at, 2))
                w, h = nums(size, 2)
                every += [(cx - w / 2, cy - h / 2), (cx + w / 2, cy + h / 2)]
        box = bbox(crt) if crt else (bbox(every) if every else bbox([place((0, 0))]))
        models = [os.path.splitext(os.path.basename(m[1]))[0] for m in kids(fp, 'model') if len(m) > 1]
        tol_text = field(fp, 'CRADL_TOLERANCE')
        pos = place((0, 0))
        at = nums(kid(fp, 'at')) if kid(fp, 'at') else [0, 0]
        keepouts = []
        for z in kids(fp, 'zone'):                          # stored in the board's frame already
            zpts = [tuple(nums(p_, 2)) for poly in kids(z, 'polygon') for p_ in kids(kid(poly, 'pts'), 'xy')]
            if zpts:
                zn = kid(z, 'name')
                keepouts.append({'name': zn[1] if zn and len(zn) > 1 else '', 'box': bbox(zpts)})
        out['footprints'].append({'ref': ref, 'side': 'back' if back else 'front',
                                  'pos': [round(pos[0], 3), round(pos[1], 3)], 'courtyard': box,
                                  'models': models, 'tolerance': parse_tolerance(tol_text) if tol_text else None,
                                  'lib': lib, 'value': field(fp, 'Value') or '',
                                  'angle': at[2] if len(at) > 2 else 0.0, 'keepouts': keepouts,
                                  'fields': {k: field(fp, k) for k in ('CRADL_OPENING', 'CRADL_TOLERANCE', 'CRADL_ACCESS', 'CRADL_ROLE', 'CRADL_ACCESS_INTENT', 'CRADL_CABLE_PROFILE', 'CRADL_CABLE_EXIT', 'CRADL_CABLE_DIAMETER', 'CRADL_CABLE_BEND_RADIUS', 'CRADL_CABLE_CLEARANCE', 'CRADL_MATING_MODEL', 'CRADL_MATING_ROLL')
                                             if field(fp, k)},
                                  'role': field(fp, 'CRADL_ROLE') or '',
                                  'jumper': bool(JUMPER_REF.match(ref) or JUMPER_WORDS.search(lib + ' ' + (field(fp, 'Value') or ''))),
                                  'access': parse_access(field(fp, 'CRADL_ACCESS'))})
        drilled = []
        for pd in pads:
            d = kid(pd, 'drill')
            if d:
                dn = nums(d)
                if dn:
                    drilled.append((pd, dn[0]))
        big = [(pd, dv) for pd, dv in drilled if dv >= 2.5]
        if pads and (nick.startswith('MountingHole') or (big and len(big) == len(pads))):
            pd, dv = big[0] if big else (drilled[0] if drilled else (pads[0], 0.0))
            hx, hy = place(nums(kid(pd, 'at'), 2))
            out['holes'].append({'ref': ref, 'x': round(hx, 3), 'y': round(hy, 3), 'drill': round(dv, 3)})
        op = field(fp, 'CRADL_OPENING')
        if op:
            words = op.split()
            spec = {'ref': ref, 'side': 'back' if back else 'front', 'wall': words[0], 'size': None, 'part': None,
                    'shape': None, 'courtyard': box, 'models': models}
            for w in words[1:]:
                if w.startswith(':'):
                    spec['part'] = w[1:]
                elif w.startswith('shape'):
                    spec['shape'] = float(w[6:]) if w.startswith('shape+') else -1.0
                elif 'x' in w:
                    spec['size'] = [float(v) for v in w.split('x')]
            out['openings'].append(spec)
    for z in kids(tree, 'zone'):
        name_k = kid(z, 'name')
        name = name_k[1] if name_k and len(name_k) > 1 else ''
        if not kid(z, 'keepout'):
            continue
        lys = layers_of(z)
        front = any(l in ('F.Cu', '*.Cu', 'F&B.Cu') for l in lys)
        backl = any(l in ('B.Cu', '*.Cu', 'F&B.Cu') for l in lys)
        side = 'front' if front and not backl else 'back' if backl and not front else 'both'
        pts = []
        for poly in kids(z, 'polygon'):
            pts += [tuple(nums(p, 2)) for p in kids(kid(poly, 'pts'), 'xy')]
        if not pts:
            continue
        item = {'name': name, 'side': side, 'box': bbox(pts)}
        if not name.startswith('CRADL'):
            out['rule_areas'].append(item)                 # the board's other rule areas (cradl_suggest.py)
        elif name.startswith('CRADL pocket'):
            out['pockets'].append(item)
        elif name.startswith('CRADL window'):
            out['windows'].append(item)
    if not edge_pts:
        raise SystemExit('cradl_kicad.py: %s has no board outline (Edge.Cuts)' % path)
    out['board'] = {'outline': bbox(edge_pts, edge_w / 2), 'thickness': round(thickness, 3)}
    return out


def main(argv):
    if len(argv) != 3:
        raise SystemExit(__doc__)
    out = read_board(argv[1])
    with open(argv[2], 'w') as fh:
        json.dump(out, fh, indent=1)
    print('%s: outline %s, %d holes, %d pockets, %d windows, %d openings, %d footprints'
          % (argv[1], out['board']['outline'], len(out['holes']), len(out['pockets']), len(out['windows']),
             len(out['openings']), len(out['footprints'])))


if __name__ == '__main__':
    main(sys.argv)
