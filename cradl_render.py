#!/usr/bin/env python3
"""cradl_render.py -- a copy of a board with its CRADL case on it, for KiCad's 3D viewer or for
`kicad-cli pcb render` (which `cradl render` runs): a footprint at the board's origin carries each
printed piece's STEP, see-through, in place or pulled apart along z. Written into the board file as
text, no KiCad Python (gbagate's render_case.py did the same with pcbnew).

    python3 cradl_render.py BOARD.kicad_pcb CASEDIR OUT.kicad_pcb [--explode MM] [--opacity 0.55]

The pieces' STEP files are in KiCad's model frame already (cradl_case.py puts them there: x = the
board's X, y = minus its Y, z = 0 at its front), so they go on with no offset. --explode spreads
them along z, bottom up: back, middle1..., front. The footprint is board-only, out of the BOM and
the position files, its reference CASE and its fields hidden.
"""
import argparse
import os
import sys
import uuid


def pieces(case_dir):
    files = sorted(os.listdir(case_dir))
    order = (['back.step'] + sorted(f for f in files if f.startswith('middle') and f.endswith('.step')
                                    and not f.endswith('_print.step')) + ['front.step'])
    order = [f for f in order if f in files] or (['case.step'] if 'case.step' in files else [])
    if not order:
        raise SystemExit('cradl_render.py: no case pieces (back.step, front.step...) in %s' % case_dir)
    return order


def quote(s):
    return '"%s"' % s.replace('\\', '\\\\').replace('"', '\\"')


def case_footprint(case_dir, explode=0.0, opacity=0.55):
    order = pieces(case_dir)
    mid = (len(order) - 1) / 2
    gap = explode * (2 if len(order) == 2 else 1)
    models = []
    for k, name in enumerate(order):
        path = os.path.abspath(os.path.join(case_dir, name))
        models.append('\t\t(model %s\n\t\t\t(offset (xyz 0 0 %.4f))\n\t\t\t(scale (xyz 1 1 1))\n'
                      '\t\t\t(rotate (xyz 0 0 0))\n\t\t\t(opacity %.3f)\n\t\t)' % (quote(path), (k - mid) * gap, opacity))
    font = '(effects (font (size 1 1) (thickness 0.15)))'
    return ('\t(footprint "CRADL:case"\n\t\t(layer "F.Cu")\n\t\t(uuid %s)\n\t\t(at 0 0)\n'
            '\t\t(property "Reference" "CASE" (at 0 0 0) (layer "F.SilkS") (hide yes) (uuid %s) %s)\n'
            '\t\t(property "Value" "CRADL case" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid %s) %s)\n'
            '\t\t(attr board_only exclude_from_pos_files exclude_from_bom)\n%s\n\t)\n'
            % (quote(str(uuid.uuid4())), quote(str(uuid.uuid4())), font, quote(str(uuid.uuid4())), font,
               '\n'.join(models)))


def with_case(board_text, footprint):
    """the board's text with the footprint added before its last closing parenthesis"""
    end = board_text.rstrip().rfind(')')
    if not board_text.lstrip().startswith('(kicad_pcb') or end < 0:
        raise SystemExit('cradl_render.py: not a KiCad board')
    return board_text[:end] + footprint + board_text[end:]


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('board')
    ap.add_argument('case_dir')
    ap.add_argument('out')
    ap.add_argument('--explode', type=float, default=0.0)
    ap.add_argument('--opacity', type=float, default=0.55)
    a = ap.parse_args(argv[1:])
    text = open(a.board, encoding='utf-8').read()
    open(a.out, 'w', encoding='utf-8').write(with_case(text, case_footprint(a.case_dir, a.explode, a.opacity)))
    print('%s: the case from %s %s' % (a.out, a.case_dir, 'in place' if not a.explode else 'pulled apart by %g mm' % a.explode))


if __name__ == '__main__':
    main(sys.argv)
