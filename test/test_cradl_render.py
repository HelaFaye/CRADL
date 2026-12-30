#!/usr/bin/env python3
"""test_cradl_render.py -- cradl_render.py: the case's footprint written into a copy of a board, read
back by cradl_kicad.py's parser: its models bottom up, their offsets apart along z, board-only and
out of the BOM and position files, the rest of the board untouched.

    python3 test/test_cradl_render.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import cradl_kicad as ck   # noqa: E402
import cradl_render as cr  # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


BOARD = '''(kicad_pcb (version 20240108) (generator "pcbnew")
  (general (thickness 1.6))
  (gr_rect (start 0 0) (end 50 30) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))
  (footprint "Lib:R" (layer "F.Cu") (at 10 10)
    (property "Reference" "R1" (at 0 0) (layer "F.SilkS")))
)
'''


def offsets_of(case_fp):
    out = []
    for m in ck.kids(case_fp, 'model'):
        z = ck.nums(ck.kid(ck.kid(m, 'offset'), 'xyz'))[2]
        op = ck.nums(ck.kid(m, 'opacity'))[0]
        out.append((os.path.basename(m[1]), z, op))
    return out


with tempfile.TemporaryDirectory() as d:
    for name in ('front.step', 'back.step', 'back_print.step', 'notes.txt'):
        open(os.path.join(d, name), 'w').write('')
    text = cr.with_case(BOARD, cr.case_footprint(d, explode=20.0, opacity=0.6))
    tree = ck.parse(text)
    fps = ck.kids(tree, 'footprint')
    case = [f for f in fps if ck.field(f, 'Reference') == 'CASE']
    check('the board still parses, its own footprint kept', [ck.field(f, 'Reference') for f in fps] == ['R1', 'CASE'])
    check('one case footprint', len(case) == 1)
    offs = offsets_of(case[0])
    check('the pieces bottom up, the scaled print copies left out', [o[0] for o in offs] == ['back.step', 'front.step'], str(offs))
    check('two pieces pulled apart by 2 x 20 mm, about the middle', [o[1] for o in offs] == [-20.0, 20.0], str(offs))
    check('their opacity', all(abs(o[2] - 0.6) < 1e-9 for o in offs))
    attr = ck.kid(case[0], 'attr')
    check('board-only, out of the BOM and position files',
          attr is not None and {'board_only', 'exclude_from_bom', 'exclude_from_pos_files'} <= set(attr[1:]), str(attr))
    check('the outline unchanged', ck.read_board_text(text)['board']['outline'] == [-0.05, -0.05, 50.05, 30.05])
    flat = ck.parse(cr.with_case(BOARD, cr.case_footprint(d)))
    case0 = [f for f in ck.kids(flat, 'footprint') if ck.field(f, 'Reference') == 'CASE'][0]
    check('in place: no offsets', [o[1] for o in offsets_of(case0)] == [0.0, 0.0])
    os.makedirs(os.path.join(d, 'three'))
    for name in ('back.step', 'middle1.step', 'front.step'):
        open(os.path.join(d, 'three', name), 'w').write('')
    three = ck.parse(cr.with_case(BOARD, cr.case_footprint(os.path.join(d, 'three'), explode=10.0)))
    case3 = [f for f in ck.kids(three, 'footprint') if ck.field(f, 'Reference') == 'CASE'][0]
    check('three pieces: back, middle, front, 10 mm apart', [(o[0], o[1]) for o in offsets_of(case3)] ==
          [('back.step', -10.0), ('middle1.step', 0.0), ('front.step', 10.0)], str(offsets_of(case3)))
    old = ('  (footprint "" (layer "F.Cu") (at 0 0)\n    (property "Reference" "CASE" (at 0 0) (layer "F.SilkS"))\n'
           '    (property "Value" "a lone ) and \\"quote\\" inside" (at 0 0) (layer "F.Fab"))\n'
           '    (model "/old/back.step") (model "/old/front.step"))\n')
    earlier = BOARD.replace('  (footprint "Lib:R"', old + '  (footprint "Lib:R"')
    again = ck.parse(cr.with_case(earlier, cr.case_footprint(d)))
    refs = [ck.field(f, 'Reference') for f in ck.kids(again, 'footprint')]
    check('a board that already had a case (an earlier render): only the new one on it', refs == ['R1', 'CASE'], str(refs))
    models = [m[1] for f in ck.kids(again, 'footprint') for m in ck.kids(f, 'model')]
    check('the old case\'s models gone', not any(m.startswith('/old/') for m in models), str(models))
    check('the board with no case: nothing taken off', cr.without_cases(BOARD) == (BOARD, 0))
try:
    cr.with_case('(something else)', '')
    check('not a board: refused', False)
except SystemExit:
    check('not a board: refused', True)
sys.exit(1 if fails else 0)
