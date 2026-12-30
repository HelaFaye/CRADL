#!/usr/bin/env python3
"""cradl_suggest.py -- a first case from the board: what CRADL proposes to do about each part, in plain
words, with the exact change each proposal makes. The KiCad window shows them with Accept and Change;
`cradl suggest` prints them.

    python3 cradl_suggest.py BOARD.kicad_pcb [CRADL.json] [--json]

It reads the board (cradl_kicad.py) and the config, and looks for:

  - connectors explicitly marked CRADL_ACCESS_INTENT=external: when CRADL_CABLE_EXIT selects a
    side within the direct-aperture edge threshold, an opening candidate is made on that matching
    wall; otherwise a cable-route candidate uses CRADL_CABLE_PROFILE and the selected exit side.
    Unspecified/internal connectors get no automatic exterior opening. A recessed route is only a
    2D candidate until FreeCAD sweeps and verifies the cable solid through the case.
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
import cradl_rules  # noqa: E402
import cradl_access  # noqa: E402

CONNECTOR_RULE = 'connector.edge_opening.v1'
BUTTON_RULE = 'button.flexure_flap.v1'
RADIO_RULE = 'radio.antenna_pocket.v1'
DISPLAY_RULE = 'display.active_window.v1'
CONNECTOR_ACCESS_RULE = 'connector.access_path.v1'

CONN_REF = cradl_rules.COMPILED[CONNECTOR_RULE]['reference_pattern']
CONN_WORDS = cradl_rules.COMPILED[CONNECTOR_RULE]['name_pattern']
SHELLED = cradl_rules.COMPILED[CONNECTOR_RULE]['shelled_pattern']
SW_REF = cradl_rules.COMPILED[BUTTON_RULE]['reference_pattern']
SW_WORDS = cradl_rules.COMPILED[BUTTON_RULE]['name_pattern']
SIDE_PRESSED = cradl_rules.COMPILED[BUTTON_RULE]['side_pressed_pattern']
RADIO = cradl_rules.COMPILED[RADIO_RULE]['name_pattern']
DISPLAY = cradl_rules.COMPILED[DISPLAY_RULE]['name_pattern']
EDGE_REACH = cradl_rules.RULES[CONNECTOR_ACCESS_RULE]['direct_mating_edge_reach_mm']
PAIR = cradl_rules.RULES[BUTTON_RULE]['pair_distance_mm']
FLAP_DEFAULT_RUN = cradl_rules.RULES[BUTTON_RULE]['lone_run_mm']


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
        role, invalid_role = cradl_rules.classify_role(fp.get('role'))
        explicit_role = role not in ('auto', None)
        if invalid_role:
            covered.append({'kind': 'classification', 'ref': ref,
                            'what': 'unsupported CRADL_ROLE %r; valid values are %s, so automatic inference was not attempted'
                                    % (invalid_role, ', '.join(cradl_rules.VALID_ROLES))})
            continue
        if role == 'ignore':
            covered.append({'kind': 'classification', 'ref': ref,
                            'what': 'explicitly excluded from CRADL suggestions (CRADL_ROLE=ignore)'})
            continue
        # A role override selects a rule even when a library name or reference is uninformative.
        if role == 'connector':
            w += ' connector'
        elif role == 'button':
            if SIDE_PRESSED.search(w):
                covered.append({'kind': 'classification', 'ref': ref,
                                'what': 'CRADL_ROLE=button conflicts with side-actuated/horizontal naming; resolve actuator direction before adding a flap'})
                continue
            w += ' push_button'
        elif role == 'radio':
            w += ' antenna'
        elif role == 'display':
            w += ' display'
        # Connector classification does not imply exterior access. Only an explicit
        # external-access request creates a mating aperture or cable-egress route.
        connector_candidate = (role == 'connector' or
                               (role == 'auto' and (CONN_REF.match(ref) or CONN_WORDS.search(w))))
        fields = fp.get('fields', {})
        access_intent, access_intent_error = cradl_rules.connector_access_intent(
            fields.get('CRADL_ACCESS_INTENT'))
        if connector_candidate and access_intent_error:
            covered.append({'kind': 'connector_access', 'ref': ref,
                            'what': 'unsupported CRADL_ACCESS_INTENT %r; use external or internal'
                                    % access_intent_error})
            continue
        if connector_candidate:
            if access_intent == 'internal':
                covered.append({'kind': 'connector_access', 'ref': ref,
                                'what': 'connector explicitly marked internal; no case exterior access is required'})
                continue
            if access_intent != 'external':
                covered.append({'kind': 'connector_access', 'ref': ref,
                                'what': 'exterior access is unspecified; no opening or cable route is inferred. Set CRADL_ACCESS_INTENT=external to expose it.'})
                continue

            exit_direction = str(fields.get('CRADL_CABLE_EXIT') or '').strip().lower()
            profile_id = str(fields.get('CRADL_CABLE_PROFILE') or '').strip()
            ref_match = bool(CONN_REF.search(ref))
            name_match = bool(CONN_WORDS.search(w))
            confidence_key = 'reference_and_name' if ref_match and name_match else 'name_only' if name_match else 'reference_only'
            class_confidence = ('high' if explicit_role else
                                cradl_rules.RULES[CONNECTOR_RULE]['confidence'][confidence_key])
            gaps = edge_gaps(box, outline)

            # A selected mating/cable-exit side near its matching board edge gets a direct
            # aperture candidate. Cable OD is never used to size the connector/plug opening.
            if exit_direction in cradl_access.DIRECTIONS and gaps[exit_direction] <= EDGE_REACH:
                shaped = bool(SHELLED.search(w))
                value = exit_direction + (' shape+0.5' if shaped else '')
                evidence = [
                    'CRADL_ACCESS_INTENT explicitly requests exterior access.',
                    *(['CRADL_ROLE explicitly classifies this footprint as a connector'] if explicit_role else []),
                    'CRADL_CABLE_EXIT selects the %s mating side.' % exit_direction,
                    'The footprint courtyard is %.2f mm from the selected %s board edge (direct-aperture candidate threshold %.2f mm).'
                    % (gaps[exit_direction], exit_direction, EDGE_REACH),
                ]
                if fp.get('models'):
                    evidence.append('Aperture geometry will be derived from the referenced connector STEP model; physical mating-face orientation and plug insertion clearance remain verification gates.')
                else:
                    evidence.append('No connector STEP model is recorded; physical aperture geometry is unresolved.')
                suggestion = {
                    'id': 'opening:%s' % ref,
                    'kind': 'opening',
                    'ref': ref,
                    'title': '%s (%s): an externally accessible mating aperture through the %s case wall'
                            % (ref, fp.get('value') or 'connector', exit_direction),
                    'why': 'exterior access is requested and the selected mating side is near its matching case wall',
                    'change': {'field': {'ref': ref, 'name': 'CRADL_OPENING', 'value': value}},
                    'box': box, 'side': fp['side'],
                }
                out.append(cradl_rules.annotate(
                    suggestion, CONNECTOR_ACCESS_RULE, class_confidence, evidence,
                    geometry_confidence='medium' if fp.get('models') else 'low',
                    explicit_role=explicit_role))
                continue

            evidence = [
                'CRADL_ACCESS_INTENT explicitly requests exterior access.',
                *(['CRADL_ROLE explicitly classifies this footprint as a connector'] if explicit_role else []),
                'A direct mating aperture is not selected because the chosen side is not within %.2f mm of its matching board edge.'
                % EDGE_REACH,
                'Mating/cable exit direction: %s.' % (exit_direction or 'not supplied'),
                'Cable profile: %s.' % (profile_id or 'not supplied'),
            ]
            if exit_direction in cradl_access.DIRECTIONS:
                evidence.append('The selected %s side is %.2f mm from its board edge.'
                                % (exit_direction, gaps[exit_direction]))
            else:
                evidence.append('A valid CRADL_CABLE_EXIT direction is required before route planning.')
            if fp.get('models'):
                evidence.append('Connector STEP model references: %s.' % ', '.join(fp['models']))
            else:
                evidence.append('No connector STEP model reference is recorded.')
            suggestion = {
                'id': 'cable-route:%s' % ref,
                'kind': 'cable_route',
                'ref': ref,
                'title': '%s (%s): route an exterior cable passage' % (ref, fp.get('value') or 'connector'),
                'why': 'the selected mating side is recessed from its corresponding case wall',
                'change': {'cable_route': {
                    'ref': ref, 'exit_direction': exit_direction, 'profile_id': profile_id,
                    'custom_diameter_mm': fields.get('CRADL_CABLE_DIAMETER'),
                    'custom_bend_radius_mm': fields.get('CRADL_CABLE_BEND_RADIUS'),
                    'radial_clearance_mm': fields.get('CRADL_CABLE_CLEARANCE'),
                }},
                'box': box, 'side': fp['side'],
            }
            out.append(cradl_rules.annotate(
                suggestion, CONNECTOR_ACCESS_RULE, class_confidence, evidence,
                geometry_confidence='low', explicit_role=explicit_role))
            continue
        # push switches
        if role == 'button' or (role == 'auto' and (SW_REF.match(ref) or SW_WORDS.search(w)) and not SIDE_PRESSED.search(w)):
            near = [i for i, b in enumerate(cfg.get('buttons', [])) if inside(b['at'], box, 1.0)]
            used_buttons.update(near)
            if near:
                covered.append({'kind': 'button', 'ref': ref, 'what': 'a flap is set over it'})
            else:
                switches.append(fp)
            continue
        # radios
        if role == 'radio' or (role == 'auto' and RADIO.search(w)):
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
                geometry_source = ('footprint_keepout' if fp.get('keepouts') else
                                    'named_board_antenna_area' if how.startswith("the board's rule area") else
                                    'footprint_courtyard_fallback')
                geometry_confidence = cradl_rules.RULES[RADIO_RULE]['confidence_by_geometry'][geometry_source]
                confidence = 'high' if explicit_role else 'medium'
                evidence = (['CRADL_ROLE explicitly classifies this footprint as a radio/antenna']
                            if explicit_role else ['library/value/model names match radio-module terms'])
                if geometry_source == 'footprint_keepout':
                    evidence.append("antenna region comes from the footprint's own keep-out geometry")
                elif geometry_source == 'named_board_antenna_area':
                    evidence.append("antenna region comes from %s" % how)
                else:
                    evidence.append('no antenna-specific keep-out was found; the footprint courtyard is used as a low-confidence fallback')
                suggestion = {'id': 'pocket:%s' % ref, 'kind': 'pocket', 'ref': ref,
                              'title': '%s (%s): an air pocket over its antenna' % (ref, fp.get('value') or 'radio'),
                              'why': 'a radio module: plastic close over an antenna detunes it; the pocket follows %s'
                                     % (how or 'its courtyard; move it over the antenna end'),
                              'change': {'zone': {'name': 'CRADL pocket (%s antenna)' % ref, 'layer': side_layer(fp['side']),
                                                  'box': [round(v, 3) for v in (area or box)]}},
                              'box': area or box, 'side': fp['side']}
                out.append(cradl_rules.annotate(suggestion, RADIO_RULE, confidence, evidence,
                                                geometry_confidence=geometry_confidence, explicit_role=explicit_role))
            continue
        # displays
        if role == 'display' or (role == 'auto' and DISPLAY.search(w)):
            done = [p for p in board.get('windows', []) if overlaps(p['box'], box)]
            if done:
                covered.append({'kind': 'window', 'ref': ref, 'what': 'a window is over it: %s' % done[0]['name']})
            else:
                evidence = (['CRADL_ROLE explicitly classifies this footprint as a display']
                            if explicit_role else ['library/value/model names match display terms'])
                evidence.append('the proposed rectangle is the footprint courtyard, not a documented active-area outline')
                if fp.get('models'):
                    evidence.append('3D model references exist, but the active pixel/viewing area has not been extracted')
                else:
                    evidence.append('no 3D model reference is recorded for this footprint')
                suggestion = {'id': 'window:%s' % ref, 'kind': 'window', 'ref': ref,
                              'title': '%s (%s): a window over the screen' % (ref, fp.get('value') or 'display'),
                              'why': 'a display; the window starts as its courtyard: trim it to the active area',
                              'change': {'zone': {'name': 'CRADL window (%s)' % ref, 'layer': side_layer(fp['side']),
                                                  'box': [round(v, 3) for v in box]}},
                              'box': box, 'side': fp['side']}
                out.append(cradl_rules.annotate(suggestion, DISPLAY_RULE,
                                                'high' if explicit_role else 'medium', evidence,
                                                geometry_confidence='low', explicit_role=explicit_role))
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
        ref_match = bool(SW_REF.search(fp['ref']))
        name_match = bool(SW_WORDS.search(words_of(fp)))
        confidence_key = 'reference_and_name' if ref_match and name_match else 'name_only' if name_match else 'reference_only'
        explicit_button = fp.get('role', '').strip().lower() == 'button'
        confidence = 'high' if explicit_button else cradl_rules.RULES[BUTTON_RULE]['confidence'][confidence_key]
        evidence = []
        if explicit_button:
            evidence.append('CRADL_ROLE explicitly classifies this footprint as a push button')
        else:
            if ref_match:
                evidence.append('reference %s matches the switch reference rule' % fp['ref'])
            if name_match:
                evidence.append('library/value/model names match push-switch terms')
        evidence.append('footprint is on the %s side at %s' % (fp['side'], list(p)))
        if mates:
            evidence.append('nearest same-side switch %s is %.2f mm away' % (mate['ref'], math.dist(mate['pos'], p)))
        else:
            evidence.append('no same-side switch within the %.1f mm pairing threshold' % PAIR)
        if fp.get('models'):
            evidence.append('3D model references exist: %s' % ', '.join(fp['models']))
        else:
            evidence.append('no 3D model reference is recorded for this footprint')
        suggestion = {'id': 'button:%s' % fp['ref'], 'kind': 'button', 'ref': fp['ref'],
                      'title': '%s (%s): a flap in the case to press it through' % (fp['ref'], fp.get('value') or 'switch'),
                      'why': 'a push switch on the %s; %s' % (fp['side'], why),
                      'change': {'config': {'buttons': entry}}, 'box': fp['courtyard'], 'side': fp['side']}
        geometry_confidence = 'medium' if fp.get('models') else 'low'
        out.append(cradl_rules.annotate(suggestion, BUTTON_RULE, confidence, evidence,
                                        geometry_confidence=geometry_confidence, explicit_role=explicit_button))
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
