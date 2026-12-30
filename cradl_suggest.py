#!/usr/bin/env python3
"""cradl_suggest.py -- a first case from the board: what CRADL proposes to do about each part, in plain
words, with the exact change each proposal makes. The KiCad window shows them with Accept and Change;
`cradl suggest` prints them.

    python3 cradl_suggest.py BOARD.kicad_pcb [CRADL.json] [--json]

It reads the board (cradl_kicad.py) and the config, and looks for:

  - connectors reaching the board's edge (a reference J, P, CN, X or USB, or a library or value naming
    a connector: USB, JST, a jack, a header...), the courtyard within 1 mm of an edge or past it: an
    opening in the wall it reaches; moulded to the part (`shape+0.5`) for a plug with a shell (USB,
    HDMI, a jack, RJ45), else the part grown by the config's plug margin. Field CRADL_OPENING.
  - push switches (a reference SW, S, K or BTN, or a library naming a switch or button), not side-
    pressed ones: a flap in the case over each, on the switch's side; two within 12 mm get their free
    ends toward each other (their long sides facing, as on gbagate's carrier). The config's buttons.
  - radio modules and antennas (a library or value naming one: ESP32, nRF5, an antenna, LoRa...): an
    air pocket over the antenna, the module's own keep-out if it has one, else a rule area of the
    board's whose name says antenna over it, else the module's courtyard (move it over the antenna
    end). A rule area named 'CRADL pocket (REF antenna)'.
  - jumpers need nothing proposed: the case gives each an access hole by rule (cradl_case.py's
    'access'); they are listed under 'covered', as are those turned off with CRADL_ACCESS none.
  - displays (LCD, OLED, TFT, e-paper...): a window over it. 'CRADL window (REF)', to be trimmed to the
    active area.

Each proposal is skipped where the board or config already covers it, and listed under 'covered':
a footprint with its own CRADL_OPENING, a button already within the part, a pocket or window already
over it. Heuristics, not certainties: the window shows each with what it saw ('why').
"""
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cradl_kicad  # noqa: E402

CONN_REF = re.compile(r'^(J|P|CN|X|USB)\d', re.I)
CONN_WORDS = re.compile(r'usb|conn|jack|jst|header|socket|rj\d\d|molex|barrel|hdmi|sd.?card|terminal|dc.?jack|type.?c', re.I)
SHELLED = re.compile(r'usb|hdmi|jack|rj\d\d|barrel|type.?c', re.I)
SW_REF = re.compile(r'^(SW|S|K|BTN)\d', re.I)
SW_WORDS = re.compile(r'sw_push|sw_spst|button|tactile|tact|push|kmr|evq|pts\d|tl\d{4}|reset|boot', re.I)
SIDE_PRESSED = re.compile(r'side|horizontal|right.?angle', re.I)
RADIO = re.compile(r'antenna|ant_|esp32|esp8266|wroom|wrover|nrf5|rf_module|lora|rfm9|cc1101|supermini|xiao|ble_|wifi', re.I)
DISPLAY = re.compile(r'lcd|oled|display|tft|e.?paper|epd|ssd13|st77|ili9', re.I)
EDGE_REACH = 1.0           # mm: a courtyard this near an edge (or past it) reaches it
PAIR = 12.0                # mm: two switches this near face each other
FLAP_DEFAULT_RUN = 9.0     # mm: a lone switch's free end points this far toward the board's middle


def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def inside(p, box, grow=0.0):
    return box[0] - grow <= p[0] <= box[2] + grow and box[1] - grow <= p[1] <= box[3] + grow


def words_of(fp):
    return ' '.join((fp.get('lib', ''), fp.get('value', ''), ' '.join(fp.get('models', []))))


def edge_gaps(box, outline):
    """how far the box is from each edge of the outline (negative: past it); walls named as CRADL names
    them, in KiCad's view: top is the board's smallest Y"""
    ox0, oy0, ox1, oy1 = outline
    return {'left': box[0] - ox0, 'right': ox1 - box[2], 'top': box[1] - oy0, 'bottom': oy1 - box[3]}


def side_layer(side):
    return 'B.Cu' if side == 'back' else 'F.Cu'


def toward_middle(p, outline):
    """a lone flap's free end: FLAP_DEFAULT_RUN from the switch toward the board's middle, along the
    axis it is further off the middle on"""
    dx, dy = (outline[0] + outline[2]) / 2 - p[0], (outline[1] + outline[3]) / 2 - p[1]
    if abs(dx) >= abs(dy):
        return [p[0] + math.copysign(FLAP_DEFAULT_RUN, dx), p[1]]
    return [p[0], p[1] + math.copysign(FLAP_DEFAULT_RUN, dy)]


def suggest(board, cfg):
    out, covered = [], []
    outline = board['board']['outline']
    marked = {o['ref'] for o in board.get('openings', [])}
    fps = [f for f in board['footprints'] if f.get('ref')]
    holes = {h['ref'] for h in board.get('holes', [])}
    switches, used_buttons = [], set()
    for fp in fps:
        ref, w, box = fp['ref'], words_of(fp), fp['courtyard']
        if ref in holes:
            continue
        if fp.get('access') == 'none' and fp.get('jumper'):
            covered.append({'kind': 'access', 'ref': ref, 'what': 'a jumper, its access hole turned off (CRADL_ACCESS none)'})
        elif fp.get('jumper') or fp.get('access') in ('open',) or isinstance(fp.get('access'), list):
            covered.append({'kind': 'access', 'ref': ref, 'what': '%s: an open hole out of the case over it, by rule'
                            % ('a jumper' if fp.get('jumper') else 'marked for access')})
            continue
        if ref in marked:                                  # its opening is set, wherever it is
            covered.append({'kind': 'opening', 'ref': ref, 'what': 'its opening is set: %s' % fp['fields'].get('CRADL_OPENING', '')})
            continue
        # connectors at an edge
        if CONN_REF.match(ref) or CONN_WORDS.search(w):
            gaps = edge_gaps(box, outline)
            wall = min(gaps, key=gaps.get)
            if gaps[wall] <= EDGE_REACH:
                shaped = bool(SHELLED.search(w))
                value = wall + (' shape+0.5' if shaped else '')
                out.append({'id': 'opening:%s' % ref, 'kind': 'opening', 'ref': ref,
                            'title': '%s (%s): an opening in the %s wall%s' % (
                                ref, fp.get('value') or 'connector', wall, ', moulded to the plug' if shaped else ''),
                            'why': 'a connector reaching the board\'s %s edge (%.1f mm from it)' % (wall, gaps[wall]),
                            'change': {'field': {'ref': ref, 'name': 'CRADL_OPENING', 'value': value}},
                            'box': box, 'side': fp['side']})
                continue
        # push switches
        if (SW_REF.match(ref) or SW_WORDS.search(w)) and not SIDE_PRESSED.search(w):
            near = [i for i, b in enumerate(cfg.get('buttons', [])) if inside(b['at'], box, 1.0)]
            used_buttons.update(near)
            if near:
                covered.append({'kind': 'button', 'ref': ref, 'what': 'a flap is set over it'})
            else:
                switches.append(fp)
            continue
        # radios
        if RADIO.search(w):
            area, how = None, ''
            if fp.get('keepouts'):
                bs = [k['box'] for k in fp['keepouts']]
                area = [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]
                how = 'the module\'s own antenna keep-out'
            else:
                named = [r for r in board.get('rule_areas', []) if 'antenna' in r['name'].lower() and overlaps(r['box'], box)]
                if named:
                    bs = [r['box'] for r in named]
                    area = [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]
                    how = 'the board\'s rule area "%s"' % named[0]['name']
            done = [p for p in board.get('pockets', []) if overlaps(p['box'], area or box)]
            if done:
                covered.append({'kind': 'pocket', 'ref': ref, 'what': 'an air pocket is over it: %s' % done[0]['name']})
            else:
                out.append({'id': 'pocket:%s' % ref, 'kind': 'pocket', 'ref': ref,
                            'title': '%s (%s): an air pocket over its antenna' % (ref, fp.get('value') or 'radio'),
                            'why': 'a radio module: plastic close over an antenna detunes it; the pocket follows %s'
                                   % (how or 'its courtyard; move it over the antenna end'),
                            'change': {'zone': {'name': 'CRADL pocket (%s antenna)' % ref, 'layer': side_layer(fp['side']),
                                                'box': [round(v, 3) for v in (area or box)]}},
                            'box': area or box, 'side': fp['side']})
            continue
        # displays
        if DISPLAY.search(w):
            done = [p for p in board.get('windows', []) if overlaps(p['box'], box)]
            if done:
                covered.append({'kind': 'window', 'ref': ref, 'what': 'a window is over it: %s' % done[0]['name']})
            else:
                out.append({'id': 'window:%s' % ref, 'kind': 'window', 'ref': ref,
                            'title': '%s (%s): a window over the screen' % (ref, fp.get('value') or 'display'),
                            'why': 'a display; the window starts as its courtyard: trim it to the active area',
                            'change': {'zone': {'name': 'CRADL window (%s)' % ref, 'layer': side_layer(fp['side']),
                                                'box': [round(v, 3) for v in box]}},
                            'box': box, 'side': fp['side']})
    # flaps over the switches: pairs face each other, a lone one points to the board's middle
    for fp in switches:
        p = fp['pos']
        mates = [o for o in switches if o is not fp and o['side'] == fp['side']
                 and math.dist(o['pos'], p) <= PAIR]
        if mates:
            mate = min(mates, key=lambda o: math.dist(o['pos'], p))
            toward, why = list(mate['pos']), 'free end toward %s, their long sides facing' % mate['ref']
        else:
            toward, why = toward_middle(p, outline), 'free end toward the board\'s middle'
        entry = {'piece': fp['side'], 'at': [round(p[0], 3), round(p[1], 3)],
                 'free_toward': [round(toward[0], 3), round(toward[1], 3)], 'name': fp['ref']}
        out.append({'id': 'button:%s' % fp['ref'], 'kind': 'button', 'ref': fp['ref'],
                    'title': '%s (%s): a flap in the case to press it through' % (fp['ref'], fp.get('value') or 'switch'),
                    'why': 'a push switch on the %s; %s' % (fp['side'], why),
                    'change': {'config': {'buttons': entry}}, 'box': fp['courtyard'], 'side': fp['side']})
    # what is set but tied to no footprint seen above: flaps over a module's own switches, a pocket or
    # window drawn by hand
    claimed = {c['what'].split(': ', 1)[-1] for c in covered}
    for i, b in enumerate(cfg.get('buttons', [])):
        if i not in used_buttons:
            covered.append({'kind': 'button', 'ref': '', 'what': 'a flap is set: %s at %s' % (b.get('name', 'button'), b['at'])})
    for kind, items in (('pocket', board.get('pockets', [])), ('window', board.get('windows', []))):
        for z in items:
            if z['name'] not in claimed:
                covered.append({'kind': kind, 'ref': '', 'what': 'on the board: %s' % z['name']})
    return {'suggestions': out, 'covered': covered}


def apply_config(cfg, suggestion):
    """the config with a suggestion's config change made (buttons appended); board changes are the
    window's (fields and rule areas, through KiCad)"""
    ch = suggestion['change'].get('config')
    if not ch:
        return cfg
    cfg = dict(cfg)
    for key, entry in ch.items():
        cfg[key] = list(cfg.get(key, [])) + [entry]
    return cfg


def main(argv):
    args = [a for a in argv[1:] if not a.startswith('--')]
    if not args:
        print(__doc__)
        return 2
    board = cradl_kicad.read_board(args[0])
    cfg = json.load(open(args[1])) if len(args) > 1 and os.path.exists(args[1]) else {}
    res = suggest(board, cfg)
    if '--json' in argv:
        print(json.dumps(res, indent=1))
        return 0
    for s in res['suggestions']:
        print('- %s\n    why: %s\n    change: %s' % (s['title'], s['why'], json.dumps(s['change'])))
    for c in res['covered']:
        print('  covered: %s %s: %s' % (c['kind'], c['ref'], c['what']))
    if not res['suggestions']:
        print('nothing to add: every part CRADL recognises is covered')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
