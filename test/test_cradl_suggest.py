#!/usr/bin/env python3
"""test_cradl_suggest.py -- cradl_suggest.py and cradl_plan.py on a hand-made board whose answers are
worked out by hand: what is proposed, what is left alone as covered, and the preview's shapes.

    python3 test/test_cradl_suggest.py
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import cradl_kicad as ck     # noqa: E402
import cradl_plan as cp      # noqa: E402
import cradl_suggest as cs   # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


def fp(lib, ref, value, x, y, crt, layer='F.Cu', extra=''):
    """a footprint at (x, y), its courtyard the box crt round its origin"""
    cl = 'B.CrtYd' if layer == 'B.Cu' else 'F.CrtYd'
    return ('  (footprint "%s" (layer "%s") (at %g %g)\n    (property "Reference" "%s")\n    (property "Value" "%s")\n'
            '    (fp_rect (start %g %g) (end %g %g) (layer "%s"))\n%s  )\n'
            % (lib, layer, x, y, ref, value, crt[0], crt[1], crt[2], crt[3], cl, extra))


BOARD = ('(kicad_pcb (version 20240108) (general (thickness 1.6))\n'
         '  (gr_rect (start 0 0) (end 60 40) (stroke (width 0.1)) (layer "Edge.Cuts"))\n'
         # a USB-C whose courtyard pokes 0.5 mm past the right edge
         + fp('Connector_USB:USB_C_Receptacle_GCT_USB4105', 'J1', 'USB_C', 56, 20, (-4, -4.5, 4.5, 4.5),
               extra='    (property "CRADL_ACCESS_INTENT" "external")\n'
                     '    (property "CRADL_CABLE_EXIT" "right")\n')
         # a vertical header well inside the board: no opening
         + fp('Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical', 'J2', 'Conn_01x04', 20, 20, (-1.3, -1.3, 1.3, 9))
         # a JST already marked through the bottom wall: covered
         + fp('Connector_JST:JST_PH_B2B-PH-K_1x02', 'J3', 'BAT', 10, 37, (-2, -2, 4, 2.5),
              extra='    (property "CRADL_OPENING" "bottom")\n')
         # two tactile switches 8 mm apart on the back, and a lone one near the left edge on the front
         + fp('Button_Switch_SMD:SW_Push_1P1T_NO_6x6mm', 'SW1', 'RESET', 30, 10, (-3, -3, 3, 3), 'B.Cu')
         + fp('Button_Switch_SMD:SW_Push_1P1T_NO_6x6mm', 'SW2', 'BOOT', 38, 10, (-3, -3, 3, 3), 'B.Cu')
         + fp('Button_Switch_SMD:SW_Push_1P1T_NO_6x6mm', 'SW3', 'USER', 6, 20, (-3, -3, 3, 3))
         # a front switch 6 mm from SW2 (which is on the back): not its pair
         + fp('Button_Switch_SMD:SW_Push_1P1T_NO_6x6mm', 'SW5', 'WAKE', 44, 10, (-3, -3, 3, 3))
         # a side-pressed switch: not a flap
         + fp('Button_Switch_SMD:SW_SPST_PTS645_SideActuated', 'SW4', 'MODE', 50, 35, (-3, -2, 3, 2))
         # an ESP32 module with its own antenna keep-out (board frame), on the back
         + fp('RF_Module:ESP32-S3-WROOM-1', 'U1', 'ESP32-S3-WROOM-1', 30, 28, (-9, -13, 9, 13), 'B.Cu',
              extra='    (zone (name "antenna") (layers "F.Cu" "B.Cu") (keepout (tracks not_allowed))\n'
                    '      (polygon (pts (xy 21 15) (xy 39 15) (xy 39 21) (xy 21 21))))\n')
         # a display, already under a CRADL window: covered
         + fp('Display:OLED_128x64', 'DS1', 'SSD1306', 45, 22, (-6, -4, 6, 4))
         + fp('MountingHole:MountingHole_3.2mm_M3', 'H1', 'M3', 4, 4, (-2, -2, 2, 2),
              extra='    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2))\n')
         + '  (zone (name "CRADL window (screen)") (layers "F.Cu") (keepout (tracks allowed))\n'
           '    (polygon (pts (xy 40 19) (xy 50 19) (xy 50 25) (xy 40 25))))\n'
         + ')\n')

board = ck.read_board_text(BOARD)
res = cs.suggest(board, {})
by = {s['id']: s for s in res['suggestions']}
check('suggested: the USB-C opening, two paired flaps and the lone one, the antenna pocket; nothing else',
      sorted(by) == ['button:SW1', 'button:SW2', 'button:SW3', 'button:SW5', 'opening:J1', 'pocket:U1'], str(sorted(by)))
j1 = by.get('opening:J1', {})
check('J1: through the right wall, moulded to the USB-C shell',
      j1.get('change') == {'field': {'ref': 'J1', 'name': 'CRADL_OPENING', 'value': 'right shape+0.5'}}, str(j1.get('change')))

# Classification alone must never create an exterior access hole. The access intent and
# selected side are independent, explicit design inputs.
unspecified_board_text = BOARD.replace(
    '    (property "CRADL_ACCESS_INTENT" "external")\n', '')
unspecified_result = cs.suggest(ck.read_board_text(unspecified_board_text), {})
check('connector with unspecified exterior-access intent gets no automatic opening or route',
      'opening:J1' not in [s['id'] for s in unspecified_result['suggestions']]
      and not [s for s in unspecified_result['suggestions'] if s.get('ref') == 'J1']
      and any(c.get('ref') == 'J1' and 'unspecified' in c.get('what', '')
              for c in unspecified_result['covered']))

internal_board_text = BOARD.replace(
    '(property "CRADL_ACCESS_INTENT" "external")',
    '(property "CRADL_ACCESS_INTENT" "internal")')
internal_result = cs.suggest(ck.read_board_text(internal_board_text), {})
check('connector explicitly marked internal gets no exterior opening or cable route',
      not [s for s in internal_result['suggestions'] if s.get('ref') == 'J1'])

invalid_access_text = BOARD.replace(
    '(property "CRADL_ACCESS_INTENT" "external")',
    '(property "CRADL_ACCESS_INTENT" "outside-ish")')
invalid_access_result = cs.suggest(ck.read_board_text(invalid_access_text), {})
check('unsupported connector access intent fails closed with an explicit diagnostic',
      not [s for s in invalid_access_result['suggestions'] if s.get('ref') == 'J1']
      and any(c.get('ref') == 'J1' and 'unsupported CRADL_ACCESS_INTENT' in c.get('what', '')
              for c in invalid_access_result['covered']))

wrong_side_text = BOARD.replace(
    '(property "CRADL_CABLE_EXIT" "right")',
    '(property "CRADL_CABLE_EXIT" "left")')
wrong_side_result = cs.suggest(ck.read_board_text(wrong_side_text), {})
wrong_side = next((s for s in wrong_side_result['suggestions'] if s.get('ref') == 'J1'), {})
check('nearby right edge does not override a connector explicitly facing left',
      wrong_side.get('id') == 'cable-route:J1'
      and wrong_side.get('change', {}).get('cable_route', {}).get('exit_direction') == 'left'
      and 'opening:J1' not in [s['id'] for s in wrong_side_result['suggestions']],
      str(wrong_side))
sw1, sw2, sw3 = (by.get('button:SW%d' % i, {}).get('change', {}).get('config', {}).get('buttons') for i in (1, 2, 3))
check('SW1 and SW2: on the back, free ends toward each other (not SW5, nearer but on the front)',
      sw1 == {'piece': 'back', 'at': [30, 10], 'free_toward': [38, 10], 'name': 'SW1'} and
      sw2 == {'piece': 'back', 'at': [38, 10], 'free_toward': [30, 10], 'name': 'SW2'}, '%s %s' % (sw1, sw2))
sw5 = by.get('button:SW5', {}).get('change', {}).get('config', {}).get('buttons')
check('SW5: alone on its side, toward the middle (-x)', sw5 == {'piece': 'front', 'at': [44, 10], 'free_toward': [35, 10], 'name': 'SW5'}, str(sw5))
check('SW3: alone on the front, its free end 9 mm toward the middle (+x)',
      sw3 == {'piece': 'front', 'at': [6, 20], 'free_toward': [15, 20], 'name': 'SW3'}, str(sw3))
u1 = by.get('pocket:U1', {}).get('change', {}).get('zone')
check("U1's pocket: its own antenna keep-out, on the back", u1 == {'name': 'CRADL pocket (U1 antenna)', 'layer': 'B.Cu',
                                                                  'box': [21, 15, 39, 21]}, str(u1))
cov = {(c['kind'], c['ref']) for c in res['covered']}
check('covered: J2 (exterior access unspecified), J3 (marked), DS1 (under a window)',
      cov == {('connector_access', 'J2'), ('opening', 'J3'), ('window', 'DS1')}, str(cov))

board_no_window = ck.read_board_text(BOARD.replace('(name "CRADL window (screen)")', '(name "not a CRADL window")'))
no_window = {s['id']: s for s in cs.suggest(board_no_window, {})['suggestions']}
ds1 = no_window.get('window:DS1', {})
check('display classification is medium-confidence, but courtyard geometry remains low-confidence until active area is supplied',
      ds1.get('confidence') == 'medium' and ds1.get('geometry_confidence') == 'low'
      and ds1.get('review_required') is True
      and any('not a documented active-area outline' in e for e in ds1.get('evidence', [])),
      str(ds1.get('evidence')))
check('every generated suggestion carries a versioned rule decision',
      all(s.get('rule') and s.get('rule_version') == 1 and s.get('confidence') in ('high', 'medium', 'low')
          and s.get('review_required') is True and s.get('evidence') and s.get('review_reason')
          for s in res['suggestions']))
check('USB-C mating aperture: explicit exterior intent, selected side and edge evidence; still needs plug review',
      by['opening:J1'].get('rule') == 'connector.access_path.v1'
      and by['opening:J1'].get('confidence') == 'medium'
      and any('courtyard is' in e for e in by['opening:J1']['evidence'])
      and by['opening:J1']['review_required'])
check('switch flap: paired-switch evidence and explicit actuator/force review',
      by['button:SW1'].get('rule') == 'button.flexure_flap.v1'
      and by['button:SW1'].get('confidence') == 'medium'
      and any('nearest same-side switch SW2' in e for e in by['button:SW1']['evidence'])
      and 'actuator direction' in by['button:SW1']['review_reason'])
check('radio pocket: own keep-out yields high geometry confidence but RF remains a review item',
      by['pocket:U1'].get('rule') == 'radio.antenna_pocket.v1'
      and by['pocket:U1'].get('confidence') == 'medium'
      and by['pocket:U1'].get('geometry_confidence') == 'high'
      and any('own keep-out' in e for e in by['pocket:U1']['evidence'])
      and by['pocket:U1']['review_required'])
check('connector classification confidence does not imply high geometric confidence',
      by['opening:J1'].get('classification_confidence') == 'medium'
      and by['opening:J1'].get('geometry_confidence') == 'low')
model_board_text = BOARD.replace(
    '(property "Value" "USB_C")',
    '(property "Value" "USB_C")\n    (model "usb.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))',
    1,
).replace(
    '(property "Value" "RESET")',
    '(property "Value" "RESET")\n    (model "switch.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))',
    1,
)
model_board = ck.read_board_text(model_board_text)
model_suggestions = {s['id']: s for s in cs.suggest(model_board, {})['suggestions']}
check('model-backed connector and button candidates have medium geometry confidence',
      model_suggestions['opening:J1'].get('geometry_confidence') == 'medium'
      and model_suggestions['button:SW1'].get('geometry_confidence') == 'medium')
check('display geometry confidence remains low even when its role is known',
      ds1.get('geometry_confidence') == 'low')
check('button geometry confidence stays low when the fixture has no physical switch model',
      by['button:SW1'].get('geometry_confidence') == 'low'
      and by['button:SW1'].get('classification_confidence') == 'medium')
 
# A generic footprint explicitly tagged as a connector must be classified without reference/name clues.
generic_connector = (BOARD
    .replace('Connector_USB:USB_C_Receptacle_GCT_USB4105', 'Generic:Part', 1)
    .replace('(property "Reference" "J1")', '(property "Reference" "U9")', 1)
    .replace('(property "Value" "USB_C")', '(property "Value" "generic")\n    (property "CRADL_ROLE" "connector")', 1))
generic_board = ck.read_board_text(generic_connector)
generic = {s['id']: s for s in cs.suggest(generic_board, {})['suggestions']}
gcon = generic.get('opening:U9', {})
check('CRADL_ROLE=connector overrides generic reference/library names',
      gcon.get('classification_source') == 'CRADL_ROLE'
      and gcon.get('classification_confidence') == 'high'
      and gcon.get('geometry_confidence') == 'low'
      and any('CRADL_ROLE explicitly' in e for e in gcon.get('evidence', [])),
      str(gcon))
 
ignored_board = ck.read_board_text(generic_connector.replace('"connector"', '"ignore"'))
ignored = cs.suggest(ignored_board, {})
check('CRADL_ROLE=ignore suppresses heuristic candidates explicitly',
      'opening:U9' not in [s['id'] for s in ignored['suggestions']]
      and any(c['ref'] == 'U9' and 'explicitly excluded' in c['what'] for c in ignored['covered']))
 
invalid_board = ck.read_board_text(generic_connector.replace('"connector"', '"connecter"'))
invalid = cs.suggest(invalid_board, {})
check('unknown CRADL_ROLE is a blocker, not a silent heuristic fallback',
      'opening:U9' not in [s['id'] for s in invalid['suggestions']]
      and any(c['ref'] == 'U9' and 'unsupported CRADL_ROLE' in c['what'] for c in invalid['covered']))

# with SW1's flap in the config, it is covered and SW2 is now alone
cfg = cs.apply_config({}, by['button:SW1'])
res2 = cs.suggest(board, cfg)
ids2 = sorted(s_['id'] for s_ in res2['suggestions'])
check('after accepting SW1: it is covered, the rest still proposed', 'button:SW1' not in ids2 and 'button:SW2' in ids2
      and ('button', 'SW1') in {(c['kind'], c['ref']) for c in res2['covered']}, str(ids2))
check('apply_config appends to the buttons, the original untouched', cfg['buttons'] == [sw1] and 'buttons' not in {})

# the antenna named by a board rule area when the module has no keep-out of its own
board_b = ck.read_board_text(BOARD.replace('(zone (name "antenna")', '(zone_x (name "antenna")')
                             .replace('(name "CRADL window (screen)")', '(name "keep clear")')
                             .replace('  (zone (name "keep clear")',
                                      '  (zone (name "no tracks under the antenna") (layers "B.Cu") (keepout (tracks not_allowed))\n'
                                      '    (polygon (pts (xy 22 14) (xy 38 14) (xy 38 20) (xy 22 20))))\n'
                                      '  (zone (name "keep clear")'))
pb = {s['id']: s for s in cs.suggest(board_b, {})['suggestions']}
check("U1 without its own keep-out: the board's antenna rule area",
      pb.get('pocket:U1', {}).get('change', {}).get('zone', {}).get('box') == [22, 14, 38, 20],
      str(pb.get('pocket:U1', {}).get('change')))
board_c = ck.read_board_text(BOARD.replace('(zone (name "antenna")', '(zone_x (name "antenna")'))
pc = {s['id']: s for s in cs.suggest(board_c, {})['suggestions']}
check('neither: the module\'s courtyard, and it says to move it over the antenna end',
      pc['pocket:U1']['change']['zone']['box'] == [21, 15, 39, 41] and 'antenna end' in pc['pocket:U1']['why'])
check('DS1, its window gone: proposed, as its courtyard', pb.get('window:DS1', {}).get('change', {}).get('zone') ==
      {'name': 'CRADL window (DS1)', 'layer': 'F.Cu', 'box': [39, 18, 51, 26]}, str(pb.get('window:DS1', {}).get('change')))

# the preview: case outline, openings, flaps from the resin, pins
cfg = {'edge_clear': 0.3, 'wall': 2.0, 'fasten': 'snap', 'peg': {'clear': 0.2},
       'buttons': [sw1, sw2], 'material': {'catalog': 'materials/resins.json', 'name': 'Blu'}}
shapes = cp.plan(board, cfg)
kinds = [s['kind'] for s in shapes]
case = shapes[0]['polygon']
check('the case outline: the board grown 2.3 mm', shapes[0]['kind'] == 'case' and case[0] == [-2.35, -2.35] and case[2] == [62.35, 42.35], str(case))
j3 = [s for s in shapes if s['kind'] == 'opening' and s['ref'] == 'J3'][0]['polygon']
plug = cp.case_defaults()['plug_margin']
check("J3's opening: its courtyard's x span grown by the plug margin, from the bottom edge out 2.3 mm",
      [round(v, 3) for v in j3[0]] == [round(8 - plug, 3), 40.05] and j3[2] == [round(14 + plug, 3), 42.35], str(j3))
pins = [s for s in shapes if s['kind'] == 'pin']
check('a pin in H1: its drill less the pin clearance', [p['circle'] for p in pins] == [[4, 4, 1.4]], str([p['circle'] for p in pins]))
flaps = [s for s in shapes if s['kind'] == 'flap']
f1 = flaps[0]['polygon']
L = math.dist([(f1[0][0] + f1[3][0]) / 2, (f1[0][1] + f1[3][1]) / 2], [30, 10])
import cradl_strength as cst   # noqa: E402
r = [x for x in cst.resins(os.path.join(HERE, '..', 'materials', 'resins.json')) if 'blu' in x['name'].lower()][0]
want = cst.snap_length(0.8, 0.3, cst.snap_strain(r['strength'], r['modulus'], 0.4))
check("SW1's flap: hinged behind the switch by the resin's flap length, as the build sizes it", abs(L - want) < 1e-3, '%.3f %.3f' % (L, want))
check("its hinge is away from SW2, its 5 mm free end 2 mm toward it",
      f1[0][0] < 30 and abs(f1[1][0] - 32) < 1e-9 and abs(abs(f1[1][1] - f1[2][1]) - 5.0) < 1e-9, str(f1))
check('pockets and windows drawn', kinds.count('window') == 1, str(kinds))
# covered: an opening set away from the edge, a flap tied to no footprint (a module's own switch)
board_d = ck.read_board_text(BOARD.replace("'J2', 'Conn_01x04'", "'J2', 'Conn_01x04'"
                             ).replace('(property "Value" "Conn_01x04")', '(property "Value" "Conn_01x04")\n    (property "CRADL_OPENING" "top 6x3")'))
res_d = cs.suggest(board_d, {'buttons': [{'piece': 'back', 'at': [50, 5], 'free_toward': [45, 5], 'name': 'BOOT'}]})
cov_d = [(c['kind'], c['ref'], c['what']) for c in res_d['covered']]
check('covered: J2, marked though inside the board', ('opening', 'J2', 'its opening is set: top 6x3') in cov_d, str(cov_d))
check('covered: a flap set over no switch footprint', ('button', '', 'a flap is set: BOOT at [50, 5]') in cov_d, str(cov_d))

# the preview takes the last build's spans for an unchanged opening, and estimates a changed one
rep = {'opening_spans': [{'ref': 'J3', 'wall': 'bottom', 'size': None, 'part': None, 'shape': None, 'span': [7.5, 12.5], 'how': 'box'}]}
o3 = [x for x in cp.plan(board, cfg, rep) if x['kind'] == 'opening' and x['ref'] == 'J3']
check("J3 unchanged since the build: the build's span, labelled so", len(o3) == 1 and o3[0]['polygon'][0] == [7.5, 40.05]
      and o3[0]['polygon'][2] == [12.5, 42.35] and o3[0]['from_build'] and 'last build' in o3[0]['label'], str(o3))
rep['opening_spans'][0]['wall'] = 'left'
o3b = [x for x in cp.plan(board, cfg, rep) if x['kind'] == 'opening' and x['ref'] == 'J3']
check('J3 changed since (another wall then): estimated, labelled approx.', not o3b[0]['from_build'] and 'approx.' in o3b[0]['label'])
# jumpers: recognised, their access holes by rule (covered, nothing to accept), turned off or forced by CRADL_ACCESS
JB = ('(kicad_pcb (version 20240108) (general (thickness 1.6))\n'
      '  (gr_rect (start 0 0) (end 60 40) (stroke (width 0.1)) (layer "Edge.Cuts"))\n'
      + fp('Jumper:SolderJumper-2_P1.3mm_Open_Pad1.0x1.5mm', 'JP1', '3V3', 10, 10, (-1.5, -1, 1.5, 1))
      + fp('Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical', 'J8', 'Jumper', 30, 10, (-1.3, -1.3, 1.3, 6.4))
      + fp('Jumper:SolderJumper-2', 'JP2', 'off', 40, 20, (-1.5, -1, 1.5, 1), extra='    (property "CRADL_ACCESS" "none")\n')
      + fp('Button_Switch_THT:SW_DIP_SPSTx02', 'SW9', 'DIP', 20, 30, (-3, -2, 3, 2), extra='    (property "CRADL_ACCESS" "6x5")\n')
      + fp('Resistor_SMD:R_0805', 'R1', '10k', 50, 30, (-1.5, -1, 1.5, 1))
      + ')\n')
jb = ck.read_board_text(JB)
fl = {f['ref']: (f['jumper'], f['access']) for f in jb['footprints']}
check('jumpers recognised: JP1 (a solder jumper), J8 (a header whose value says jumper), JP2; not SW9 or R1',
      fl == {'JP1': (True, None), 'J8': (True, None), 'JP2': (True, 'none'), 'SW9': (False, [6.0, 5.0]), 'R1': (False, None)}, str(fl))
rj = cs.suggest(jb, {})
covj = {c['ref']: c['what'] for c in rj['covered'] if c['kind'] == 'access'}
check('covered: JP1, J8, SW9 by rule; JP2 turned off; nothing to accept for them',
      sorted(covj) == ['J8', 'JP1', 'JP2', 'SW9'] and 'turned off' in covj['JP2'] and 'by rule' in covj['JP1']
      and not [x for x in rj['suggestions'] if x['ref'] in ('JP1', 'J8', 'JP2', 'SW9')], str(covj))
acc_sh = {x['label'].split()[0]: x['polygon'] for x in cp.plan(jb, {}) if x['kind'] == 'access'}
check('the preview: JP1 grown 1 mm (5 x 4), J8 (4.6 x 9.7), SW9 at its own 6 x 5; not JP2',
      sorted(acc_sh) == ['J8', 'JP1', 'SW9'] and acc_sh['JP1'][0] == [7.5, 8.0] and acc_sh['JP1'][2] == [12.5, 12.0]
      and acc_sh['SW9'][0] == [17.0, 27.5] and acc_sh['SW9'][2] == [23.0, 32.5], str(acc_sh))
tiny = cp.plan(jb, {'access': {'margin': 0.2, 'min': 3.0}})
t1 = [x['polygon'] for x in tiny if x['kind'] == 'access' and x['label'].startswith('JP1')][0]
check('a small jumper: its short side raised to the smallest hole (3.4 x 3, not 3.4 x 2.4)', t1[0] == [8.3, 8.5] and t1[2] == [11.7, 11.5], str(t1))
built = cp.plan(jb, {}, {'access': [{'name': 'JP1', 'side': 'front', 'box': [7.5, 8, 12.5, 12]},
                                    {'name': 'J8', 'side': 'front', 'box': [27, 7, 33, 18], 'blocked_by': ['big cap']}]})
bl = {x['label']: x['blocked'] for x in built if x['kind'] == 'access'}
check("after a build: the build's holes, a blocked one labelled with what is in the way",
      bl == {'JP1 access': False, 'J8 access BLOCKED by big cap': True}, str(bl))
check("defaults read from cradl_case.py's DEFAULTS", cp.case_defaults()['wall'] == 1.6 and 'buttons' in cp.case_defaults())
sys.exit(1 if fails else 0)
