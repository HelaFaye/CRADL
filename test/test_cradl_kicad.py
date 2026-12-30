#!/usr/bin/env python3
"""test_cradl_kicad.py -- cradl_kicad.py on a small board written by hand, every answer worked out
by hand. (On gbagate's touch carrier it was checked against cradl_board.py, pcbnew's reading: the
same outline, thickness, holes, pockets, windows, openings, positions, sides, models and
tolerances; courtyard boxes 0.045 mm smaller on every side, KiCad's own outline rounding.)

    python3 test/test_cradl_kicad.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import cradl_kicad as ck   # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


BOARD = r'''(kicad_pcb (version 20240108) (generator "pcbnew")
  (general (thickness 1.2) (legacy_teardrops no))
  (gr_rect (start 0 0) (end 50 30) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))
  (gr_line (start 0 0) (end 60 0) (stroke (width 0.1) (type default)) (layer "F.SilkS"))
  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (at 5 5)
    (property "Reference" "H1" (at 0 -4) (layer "F.SilkS"))
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask")))
  (footprint "Lib:Part" (layer "F.Cu") (at 20 10 90)
    (property "Reference" "U1" (at 0 0) (layer "F.SilkS"))
    (property "CRADL_OPENING" "top 10x4 :metal" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_TOLERANCE" "x 0.3 z 0.4" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_ACCESS_INTENT" "external" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_CABLE_PROFILE" "usb-c-avpro-20gbps" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_CABLE_EXIT" "right" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_CABLE_DIAMETER" "4.8" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_CABLE_BEND_RADIUS" "18" (at 0 0) (layer "F.Fab") (hide yes))
    (property "CRADL_CABLE_CLEARANCE" "0.2" (at 0 0) (layer "F.Fab") (hide yes))
    (fp_rect (start -2 -1) (end 3 1) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))
    (fp_line (start -8 0) (end 8 0) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))
    (pad "1" smd rect (at -1 0) (size 0.5 0.5) (layers "F.Cu"))
    (model "${KICAD9_3DMODEL_DIR}/Package.3dshapes/Part_A.step" (offset (xyz 0 0 0))))
  (footprint "Lib:Under" (layer "B.Cu") (at 40 20)
    (property "Reference" "U2" (at 0 0) (layer "B.SilkS"))
    (property "CRADL_OPENING" "left shape+0.5" (at 0 0) (layer "B.Fab"))
    (fp_circle (center 0 0) (end 1.5 0) (stroke (width 0.05) (type solid)) (fill none) (layer "B.CrtYd"))
    (model "/models/under.wrl"))
  (footprint "Lib:Arc" (layer "F.Cu") (at 10 25)
    (property "Reference" "U3" (at 0 0) (layer "F.SilkS"))
    (fp_arc (start 0 -1) (mid 0.70710678 0.70710678) (end -1 0) (stroke (width 0.05) (type solid)) (layer "F.CrtYd")))
  (footprint "Lib:NoCourtyard" (layer "F.Cu") (at 30 5)
    (property "Reference" "J1" (at 0 0) (layer "F.SilkS"))
    (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 1.0) (layers "*.Cu"))
    (pad "2" thru_hole circle (at 2.54 0) (size 1.6 1.6) (drill 1.0) (layers "*.Cu")))
  (zone (net 0) (net_name "") (layer "B.Cu") (name "CRADL pocket (antenna)")
    (keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints allowed))
    (polygon (pts (xy 1 1) (xy 9 1) (xy 9 4) (xy 1 4))))
  (zone (net 0) (net_name "") (layers "F.Cu") (name "CRADL window (screen)")
    (keepout (tracks allowed) (vias allowed) (pads allowed) (copperpour allowed) (footprints allowed))
    (polygon (pts (xy 12 2) (xy 40 2) (xy 40 22) (xy 12 22))))
  (zone (net 0) (net_name "") (layer "F.Cu") (name "CRADL pocket (not a rule area)")
    (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))
  (zone (net 0) (net_name "") (layer "B.Cu") (name "GND pour")
    (keepout (tracks not_allowed))
    (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))
)
'''
fd, path = tempfile.mkstemp(suffix='.kicad_pcb')
os.close(fd)
open(path, 'w').write(BOARD)
b = ck.read_board(path)
os.unlink(path)
fp = {f['ref']: f for f in b['footprints']}
check('outline: the Edge.Cuts rectangle and half its line width (not the silkscreen line)',
      b['board']['outline'] == [-0.05, -0.05, 50.05, 30.05], str(b['board']))
check('thickness', b['board']['thickness'] == 1.2)
check('a mounting hole: its library, position, drill', b['holes'] == [{'ref': 'H1', 'x': 5.0, 'y': 5.0, 'drill': 3.2}], str(b['holes']))
check('a rotated courtyard (90 degrees: x -2..3 becomes y 7..12), its silkscreen not taken for it',
      fp['U1']['courtyard'] == [19.0, 7.0, 21.0, 12.0], str(fp['U1']['courtyard']))
check('a back footprint: its side and its circle courtyard', fp['U2']['side'] == 'back' and fp['U2']['courtyard'] == [38.5, 18.5, 41.5, 21.5])
check('an arc courtyard: the extremes it passes, not only its three points', fp['U3']['courtyard'] == [9.0, 24.0, 11.0, 26.0], str(fp['U3']['courtyard']))
check('no courtyard: the pads extent', fp['J1']['courtyard'] == [29.2, 4.2, 33.34, 5.8], str(fp['J1']['courtyard']))
check('small drills are not mounting holes', all(h['ref'] != 'J1' for h in b['holes']))
check('3D models by name', fp['U1']['models'] == ['Part_A'] and fp['U2']['models'] == ['under'])
check('a tolerance field', fp['U1']['tolerance'] == [0.3, 0.0, 0.4])
check('explicit connector access and cable fields are parsed without collapsing them into jumper access',
      fp['U1']['fields'].get('CRADL_ACCESS_INTENT') == 'external'
      and fp['U1']['fields'].get('CRADL_CABLE_PROFILE') == 'usb-c-avpro-20gbps'
      and fp['U1']['fields'].get('CRADL_CABLE_EXIT') == 'right'
      and fp['U1']['fields'].get('CRADL_CABLE_DIAMETER') == '4.8'
      and fp['U1']['fields'].get('CRADL_CABLE_BEND_RADIUS') == '18'
      and fp['U1']['fields'].get('CRADL_CABLE_CLEARANCE') == '0.2',
      str(fp['U1']['fields']))
op = {o['ref']: o for o in b['openings']}
check('an opening with a size and a part', op['U1']['wall'] == 'top' and op['U1']['size'] == [10.0, 4.0] and op['U1']['part'] == 'metal')
check('a shaped opening and its margin', op['U2']['shape'] == 0.5 and op['U2']['side'] == 'back')
check('a CRADL pocket rule area: side and box', b['pockets'] == [{'name': 'CRADL pocket (antenna)', 'side': 'back', 'box': [1.0, 1.0, 9.0, 4.0]}], str(b['pockets']))
check('a CRADL window rule area', b['windows'] == [{'name': 'CRADL window (screen)', 'side': 'front', 'box': [12.0, 2.0, 40.0, 22.0]}])
check('a zone that is not a rule area, or not CRADL, is not read', len(b['pockets']) == 1 and len(b['windows']) == 1)
check('quoted strings with escapes', ck.parse(r'(a "x \"y\" z")') == ['a', 'x "y" z'])
sys.exit(1 if fails else 0)
