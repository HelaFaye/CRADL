#!/usr/bin/env python3
"""cradl_schema.py -- every setting of a CRADL config, described once: its place in the file, a plain
label, help, kind, choices and default. The KiCad window builds its Case, Advanced and table editors
from it, so nothing in the config needs writing by hand; `cradl check` (main below) reports a
config's settings against it: unknown keys, values of the wrong kind.

Kinds:
  mm, number, int     a number (mm, a plain number, a whole number)
  bool                on or off
  choice              one of choices
  text                a word or phrase
  mm3 / mm2           three or two numbers (a screw's clearance, counterbore diameter and depth...)
  mm_list             a list of numbers (the parting planes)
  optional_mm         a number, or unset (None)
  table               a list of rows, each a dict; columns give each cell's path, kind, label

Paths are dotted: 'lip.height' is cfg['lip']['height']; in a table, 'at.0' is a row's at[0].
Defaults come from cradl_case.py's DEFAULTS where it has the key (read from its source), else from
cradl_strength.py's documented defaults (written here).
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PIECES = ['back', 'front']   # the usual two; a three-piece case adds middle1...
EDGES = ['top', 'bottom', 'left', 'right']
PUSHES = ['+z', '-z', '+x', '-x', '+y', '-y']
GOVERNS = ['back_wall', 'top_wall', 'wall']

SECTIONS = [
    ('Pieces and walls', [
        ('splits', 'mm_list', 'Parting planes', 'mm above the board\'s front face; a printed piece between each '
         '(one plane at 0: a back and a front)'),
        ('wall', 'mm', 'Side walls', 'thickness of the walls round the board'),
        ('back_wall', 'mm', 'Back', 'thickness under the lowest part'),
        ('top_wall', 'mm', 'Front', 'thickness over the tallest part'),
        ('skin', 'bool', 'Follow the parts (a skin)', 'each piece a skin a wall thick round what it holds, '
         'thin where it can be; off: a solid block less the reliefs'),
        ('skin_blend', 'mm', 'Skin blend', 'a 45-degree skirt blending each bulge into the plate (0: none)'),
        ('recess', 'choice', 'Part recesses', 'shape: each part\'s own shape (closer, minutes); box: its '
         'bounding box (quicker, looser)', ['shape', 'box']),
    ]),
    ('Fit', [
        ('clear', 'mm', 'Clearance round parts', 'the room round every part in its recess'),
        ('edge_clear', 'mm', 'Clearance round the board', 'the room round the board\'s edge'),
        ('plug_margin', 'mm', 'Opening margin', 'an opening\'s growth round its part where no size is given '
         '(room for a plug\'s overmould)'),
        ('shape_margin', 'mm', 'Shaped opening margin', 'a shaped opening\'s growth round the part\'s outline'),
        ('window_radius', 'mm', 'Window corner radius', 'rounds a window\'s corners, spreading the stress a '
         'sharp corner gathers'),
        ('access.margin', 'mm', 'Jumper access: room round it', 'every jumper gets an open hole out of the case, '
         'its courtyard grown by this'),
        ('access.min', 'mm', 'Jumper access: smallest hole', 'room for tweezers or a soldering iron\'s tip'),
    ]),
    ('Closing', [
        ('fasten', 'choice', 'How it closes', 'snap: no extra parts, pins through the boards\' holes and '
         'snaps; screws: screws through the front into heat-set inserts in the back', ['snap', 'screws']),
        ('peg.clear', 'mm', 'Pin clearance in its hole', ''),
        ('peg.collar', 'optional_mm', 'Standoff collar diameter', 'unset: no standoffs, locating pins only'),
        ('peg.tip', 'mm', 'Pin tip past its board', 'the chamfered tip\'s length'),
        ('peg.boss', 'mm', 'Front boss diameter', 'presses the top board onto the pins'),
        ('snap.style', 'choice', 'Snap style', 'inside: tabs from the lip catching windows in the upper wall '
         '(the outer wall unbroken); wall: tongues slit in the upper wall', ['inside', 'wall']),
        ('snap.width', 'mm', 'Snap width', ''),
        ('snap.hook', 'mm', 'Snap hook depth', ''),
        ('snap.per_long_side', 'int', 'Snaps per long side', ''),
        ('snap.per_short_side', 'int', 'Snaps per short side', ''),
        ('snap.keep_middle', 'number', 'Keep the middle of each wall whole', 'fraction of each wall with no '
         'snap (where a grip squeezes)'),
        ('snap.factor', 'number', 'Snap strain fraction', 'fraction of the resin\'s yield strain a snap may bend '
         'to, again and again'),
        ('screw', 'mm3', 'Screw: clearance, counterbore diameter, depth', 'with screws'),
        ('insert', 'mm2', 'Heat-set insert: hole, depth', 'with screws'),
    ]),
    ('Lip joint', [
        ('lip', 'group', 'A lip joint at each parting plane', 'the lower piece\'s wall goes on up, the upper '
         'is rebated to take it: they align as they go together and the upper wall cannot swing in',
         {'height': 1.5, 'clear': 0.1, 'thickness': 0.6, 'radius': 0.6}),
        ('lip.height', 'mm', 'Lip height', ''),
        ('lip.clear', 'mm', 'Lip clearance', ''),
        ('lip.thickness', 'optional_mm', 'Lip thickness', 'unset: half the wall less the clearance'),
        ('lip.radius', 'optional_mm', 'Lip fillet radius', ''),
    ]),
    ('Material and strength', [
        ('material.name', 'resin', 'Resin', 'from CRADL\'s catalog (materials/resins.json): its strength '
         'and stiffness size the walls and the flaps'),
        ('safety_factor', 'number', 'Safety factor', 'printed resin is weaker than its test coupons'),
        ('min_wall', 'mm', 'Thinnest wall', 'the thinnest the printer and resin hold to'),
        ('wall_max.back_wall', 'optional_mm', 'Room for the back', 'past it the wall stays and takes ribs'),
        ('wall_max.top_wall', 'optional_mm', 'Room for the front', ''),
        ('wall_max.wall', 'optional_mm', 'Room for the side walls', ''),
        ('rib.width', 'optional_mm', 'Rib width', 'unset: the wall\'s thickness'),
        ('rib.max', 'mm', 'Tallest rib', ''),
    ]),
    ('Printing', [
        ('print_scale', 'optional_mm3', 'Print scale X, Y, Z', 'from the calibration print: the pieces are '
         'also exported scaled by these, so they shrink to size'),
    ]),
]

TABLES = {
    'buttons': ('Button flaps', 'a flap in the case over a button, pressed through it', [
        ('name', 'text', 'Name'), ('piece', 'piece', 'Piece'), ('at.0', 'mm', 'X'), ('at.1', 'mm', 'Y'),
        ('free_toward.0', 'mm', 'Free end toward X'), ('free_toward.1', 'mm', 'Y'),
        ('width.0', 'mm', 'Hinge width'), ('width.1', 'mm', 'Free end width'), ('travel', 'mm', 'Travel')],
        {'piece': 'back', 'at': [0.0, 0.0], 'free_toward': [9.0, 0.0], 'width': [3.0, 5.0], 'travel': 0.25}),
    'stops': ('Contact stops', 'a board inside a piece that a pushed-in wall rests on', [
        ('piece', 'piece', 'Piece'), ('z.0', 'mm', 'From (mm above the board)'), ('z.1', 'mm', 'To'),
        ('gap', 'optional_mm', 'Gap (unset: measured)')],
        {'piece': 'front', 'z': [0.0, 1.6]}),
    'pads': ('Contact pads', 'a block inside a wall standing within a gap of the board\'s edge', [
        ('piece', 'piece', 'Piece'), ('edge', 'edge', 'Edge'), ('at', 'mm', 'Along it (mm)'), ('width', 'mm', 'Width'),
        ('z.0', 'mm', 'From'), ('z.1', 'mm', 'To'), ('gap', 'mm', 'Gap')],
        {'piece': 'front', 'edge': 'top', 'at': 10.0, 'width': 4.0, 'z': [0.0, 2.0], 'gap': 0.05}),
    'ribs': ('Ribs', 'the strength check places these (Apply); add your own here', [
        ('piece', 'piece', 'Piece'), ('from.0', 'mm', 'From X'), ('from.1', 'mm', 'Y'), ('to.0', 'mm', 'To X'),
        ('to.1', 'mm', 'Y'), ('width', 'mm', 'Width'), ('height', 'optional_mm', 'Height'), ('load', 'text', 'For load')],
        {'piece': 'back', 'from': [0.0, 0.0], 'to': [10.0, 0.0], 'width': 1.2, 'height': 1.0}),
    'access_points': ('Jumpers that are not footprints', 'a hole out of the case for a jumper on a module or '
                      'another board (the board\'s own jumper footprints get theirs by rule)', [
        ('name', 'text', 'Name'), ('side', 'edge2', 'Side'), ('at.0', 'mm', 'X'), ('at.1', 'mm', 'Y'),
        ('size.0', 'mm', 'Width'), ('size.1', 'mm', 'Height')],
        {'name': 'a module\'s jumper', 'side': 'front', 'at': [0.0, 0.0], 'size': [3.0, 3.0]}),
    'loads': ('Loads', 'what the case must take: a thumb, a finger, a grip', [
        ('name', 'text', 'Name'), ('piece', 'piece', 'Piece'), ('governs', 'governs', 'Sizes'),
        ('at', 'at', 'Where'), ('z_mm', 'optional_mm', 'Z height (sidewall loads; unset: port Z or piece mid-height)'),
        ('push', 'push', 'Patch face / default force'),
        ('force_direction', 'direction3', 'Force direction: unit case STEP XYZ (blank: use Push)'),
        ('force', 'number', 'Force (N)'), ('radius', 'mm', 'Radius'),
        ('limit', 'optional_mm', 'Deflection limit (unset: the clearance)')],
        {'name': 'a thumb', 'piece': 'back', 'governs': 'back_wall', 'at': [0.0, 0.0], 'z_mm': None,
         'push': '+z', 'force_direction': None, 'force': 20.0, 'radius': 6.0, 'limit': 0.25}),
}

STRENGTH_DEFAULTS = {'safety_factor': 3.0, 'min_wall': 0.8, 'rib': {'max': 4.0}, 'material': {'catalog': 'materials/resins.json', 'name': 'Blu'}}


def defaults():
    import cradl_plan
    d = cradl_plan.case_defaults()
    for k, v in STRENGTH_DEFAULTS.items():
        d.setdefault(k, v)
    d['splits'] = d.get('splits') or [d.get('split', 0.0)]
    return d


def fields():
    """every field: (section, path, kind, label, help, extra)"""
    for sec, rows in SECTIONS:
        for row in rows:
            path, kind, label, help_ = row[:4]
            yield sec, path, kind, label, help_, (row[4] if len(row) > 4 else None)


def _keys(path):
    return [int(k) if k.isdigit() else k for k in path.split('.')]


def get(cfg, path, default=None):
    cur = cfg
    for k in _keys(path):
        try:
            cur = cur[k]
        except (KeyError, IndexError, TypeError):
            return default
    return cur


def put(cfg, path, value):
    """set the value at path (None: removed), making the dicts and lists on the way"""
    ks = _keys(path)
    cur = cfg
    for k, nxt in zip(ks, ks[1:]):
        if isinstance(cur, dict):
            if not isinstance(cur.get(k), (dict, list)):
                cur[k] = [] if isinstance(nxt, int) else {}
            cur = cur[k]
        else:
            while len(cur) <= k:
                cur.append(None)
            if not isinstance(cur[k], (dict, list)):
                cur[k] = [] if isinstance(nxt, int) else {}
            cur = cur[k]
    last = ks[-1]
    if isinstance(cur, dict):
        if value is None:
            cur.pop(last, None)
        else:
            cur[last] = value
    else:
        while len(cur) <= last:
            cur.append(None)
        cur[last] = value


def effective(cfg, path):
    """the value the tools will use: the config's, else the default"""
    v = get(cfg, path)
    return v if v is not None else get(defaults(), path)


def parse(kind, text):
    """a cell's text as its kind's value (None for an empty optional); ValueError if it is not"""
    text = (text or '').strip()
    if kind in ('optional_mm', 'direction3') and text == '':
        return None
    if kind in ('mm', 'number', 'optional_mm'):
        return float(text)
    if kind == 'int':
        return int(text)
    if kind == 'mm_list':
        return [float(v) for v in text.replace(',', ' ').split()]
    if kind == 'direction3':
        values = [float(v) for v in text.replace(',', ' ').split()]
        if len(values) != 3 or not all(math.isfinite(v) for v in values):
            raise ValueError('three finite case STEP XYZ components required')
        length = math.sqrt(sum(v * v for v in values))
        if abs(length - 1.0) > 1e-4:
            raise ValueError('force direction must be a unit vector (length %.6f)' % length)
        return values
    if kind == 'at':                                   # "X, Y", "ref U1", "pocket 0", "edge +y", "port J10"
        w = text.replace(',', ' ').split()
        if len(w) == 2 and w[0] in ('ref', 'pocket', 'edge', 'port'):
            return {w[0]: int(w[1]) if w[0] == 'pocket' else w[1]}
        return [float(w[0]), float(w[1])]
    return text


def show(kind, value):
    if value is None:
        return ''
    if kind == 'at' and isinstance(value, dict):
        (k, v), = value.items()
        return '%s %s' % (k, v)
    if isinstance(value, list):
        return ', '.join('%g' % v for v in value)
    if isinstance(value, float):
        return '%g' % value
    return str(value)


def check(cfg):
    """problems with a config: unknown top-level keys, values of the wrong kind"""
    known = {p.split('.')[0] for _, p, *_ in fields()} | set(TABLES) | {
        'material', 'split', 'tolerance', 'poisson', 'refine_band', 'preview_layer', 'rib', 'calibration'}
    out = []
    for k in cfg:
        if not k.startswith('_') and k not in known:
            out.append('unknown setting: %s' % k)
    if 'calibration' in cfg and not isinstance(cfg['calibration'], dict):
        out.append('calibration: %r is not a calibration record (object)' % cfg['calibration'])
    for _, path, kind, label, _, _ in fields():
        v = get(cfg, path)
        if v is None:
            continue
        ok = {'mm': isinstance(v, (int, float)), 'number': isinstance(v, (int, float)), 'int': isinstance(v, int),
              'bool': isinstance(v, bool) or isinstance(v, dict), 'optional_mm': isinstance(v, (int, float)),
              'mm3': isinstance(v, list) and len(v) == 3, 'optional_mm3': isinstance(v, list) and len(v) == 3,
              'mm2': isinstance(v, list) and len(v) == 2, 'mm_list': isinstance(v, list),
              'group': isinstance(v, dict)}.get(kind, True)
        if kind == 'choice':
            choices = next(r[4] for s, rows in SECTIONS for r in rows if r[0] == path)
            ok = v in choices
        if not ok:
            out.append('%s (%s): %r is not a %s' % (label, path, v, kind))
    loads = cfg.get('loads', [])
    if loads is not None:
        if not isinstance(loads, list):
            out.append('Loads (loads): %r is not a list' % loads)
        else:
            for index, load in enumerate(loads):
                if not isinstance(load, dict):
                    out.append('Load %d: %r is not an object' % (index + 1, load))
                    continue
                direction = load.get('force_direction')
                if direction is not None:
                    valid = (isinstance(direction, list) and len(direction) == 3
                             and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                     and math.isfinite(float(v)) for v in direction))
                    if valid:
                        length = math.sqrt(sum(float(v) ** 2 for v in direction))
                        valid = abs(length - 1.0) <= 1e-4
                    if not valid:
                        out.append('Load %d force_direction: %r is not a finite unit vector in case STEP XYZ' %
                                   (index + 1, direction))
    return out


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    probs = check(json.load(open(argv[1])))
    for p in probs:
        print(p)
    print('%s: %s' % (argv[1], 'fine' if not probs else '%d problem(s)' % len(probs)))
    return 1 if probs else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
