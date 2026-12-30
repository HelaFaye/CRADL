#!/usr/bin/env python3
"""test_cradl_window.py -- CRADL's KiCad window driven offscreen with a stand-in for KiCad that
records what it is asked to change: accepting and skipping suggestions, the selected part's choices,
the plan drawn and removed, and the window outside KiCad (a board file: nothing changed). Needs
PySide6 (skips without it).

    python3 test/test_cradl_window.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'kicad-plugin'))
try:
    from PySide6 import QtWidgets
except ImportError:
    print('skip: the window needs PySide6')
    sys.exit(0)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import cradl_action as ca   # noqa: E402
import cradl_bridge as cb   # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


def fp(lib, ref, value, x, y, crt, layer='F.Cu', extra=''):
    cl = 'B.CrtYd' if layer == 'B.Cu' else 'F.CrtYd'
    return ('  (footprint "%s" (layer "%s") (at %g %g)\n    (property "Reference" "%s")\n    (property "Value" "%s")\n'
            '    (fp_rect (start %g %g) (end %g %g) (layer "%s"))\n%s  )\n'
            % (lib, layer, x, y, ref, value, crt[0], crt[1], crt[2], crt[3], cl, extra))


BOARD = ('(kicad_pcb (version 20240108) (general (thickness 1.6))\n'
         '  (gr_rect (start 0 0) (end 60 40) (stroke (width 0.1)) (layer "Edge.Cuts"))\n'
         + fp('Connector_USB:USB_C_Receptacle', 'J1', 'USB_C', 56, 20, (-4, -4.5, 4.5, 4.5))
         + fp('Connector_JST:JST_PH_B2B-PH-K_1x02', 'J3', 'BAT', 10, 37, (-2, -2, 4, 2.5),
              extra='    (property "CRADL_OPENING" "bottom 6x3")\n')
         + fp('Button_Switch_SMD:SW_Push_6x6mm', 'SW1', 'RESET', 30, 10, (-3, -3, 3, 3), 'B.Cu')
         + fp('RF_Module:ESP32-S3-WROOM-1', 'U1', 'ESP32-S3-WROOM-1', 30, 28, (-9, -10, 9, 10), 'B.Cu')
         + fp('MountingHole:MountingHole_3.2mm_M3', 'H1', 'M3', 4, 4, (-2, -2, 2, 2),
              extra='    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2))\n')
         + ')\n')


class FakeKiCad:
    """KiCad as the window sees it: the board's text, a selection, and a record of every change"""
    live = True

    def __init__(self, path):
        self.path, self.calls, self.sel, self.next_id = path, [], [], 0

    def name(self):
        return self.path

    def text(self):
        return BOARD

    def selection(self):
        return list(self.sel)

    def user_layers(self):
        return ['User.1', 'User.2', 'User.3', 'User.4']

    def kicad_cli(self):
        return None

    def set_field(self, ref, name, value):
        self.calls.append(('set_field', ref, name, value))

    def add_rule_area(self, name, layer, box):
        self.calls.append(('add_rule_area', name, layer, list(box)))

    def remove_rule_area(self, name):
        self.calls.append(('remove_rule_area', name))

    def select(self, ref):
        self.calls.append(('select', ref))

    def draw(self, shapes, layer):
        self.calls.append(('draw', layer, len(shapes)))
        self.next_id += len(shapes)
        return ['id%d' % i for i in range(self.next_id - len(shapes), self.next_id)]

    def erase(self, ids):
        self.calls.append(('erase', list(ids)))

    def save(self):
        self.calls.append(('save',))


app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(['test'])
d = tempfile.mkdtemp()
try:
    board_path = os.path.join(d, 'b.kicad_pcb')
    open(board_path, 'w').write(BOARD)
    cfg_path = os.path.join(d, 'b.cradl.json')
    k = FakeKiCad(board_path)
    w = ca.Window(k, ROOT, app)
    ids = [s['id'] for s in w.shown]
    check('suggestions shown: the USB-C opening, the flap, the antenna pocket', sorted(ids) == ['button:SW1', 'opening:J1', 'pocket:U1'], str(ids))
    check('already set: J3', any('J3' in w.cov_list.item(i).text() for i in range(w.cov_list.count())))
    check('no config yet: the window says accepting starts one', 'none yet' in w.cfg_lbl.text())
    check('the plan goes on the last user layer by default', w.plan_layer.currentText() == 'User.4')

    w.accept(next(s for s in w.shown if s['id'] == 'opening:J1'))
    check('accept the opening: the field set in KiCad', ('set_field', 'J1', 'CRADL_OPENING', 'right shape+0.5') in k.calls, str(k.calls))
    w.accept(next(s for s in w.shown if s['id'] == 'button:SW1'))
    cfg = json.load(open(cfg_path))
    check('accept the flap: a config started, the flap in it', cfg.get('fasten') == 'snap' and
          cfg.get('buttons') == [{'piece': 'back', 'at': [30.0, 10.0], 'free_toward': [30.0, 19.0], 'name': 'SW1'}], str(cfg.get('buttons')))
    check('and it is no longer suggested', 'button:SW1' not in [s['id'] for s in w.shown])
    w.skip('pocket:U1')
    check('skip the pocket: remembered in the config, not shown', json.load(open(cfg_path)).get('_skip') == ['pocket:U1']
          and 'pocket:U1' not in [s['id'] for s in w.shown])

    # the selected part
    k.calls.clear()
    k.sel = ['J3']
    w.poll_selection()
    check('select J3: its opening shown as set, bottom wall', w.r_open.isChecked() and w.wall_box.currentText() == 'bottom'
          and not w.shaped.isChecked() and w.part_apply.isEnabled())
    w.shaped.setChecked(True)
    w.part_apply.click()
    check('shaped: the field rewritten, its size kept', k.calls == [('set_field', 'J3', 'CRADL_OPENING', 'bottom shape+0.5 6x3')], str(k.calls))
    k.calls.clear()
    w.r_window.setChecked(True)
    w.fit.setCurrentIndex(1)
    w.part_apply.click()
    check('a window instead, and loose: the opening removed, a window over its courtyard, the fit set',
          k.calls == [('set_field', 'J3', 'CRADL_OPENING', None), ('add_rule_area', 'CRADL window (J3)', 'F.Cu', [8.0, 35.0, 14.0, 39.5]),
                      ('set_field', 'J3', 'CRADL_TOLERANCE', '0.3')], str(k.calls))
    k.calls.clear()
    k.sel = ['U1']
    w.poll_selection()
    check('select U1: covered, nothing set', w.r_cover.isChecked() and not w.press.isChecked())
    w.press.setChecked(True)
    w.part_apply.click()
    btns = json.load(open(cfg_path))['buttons']
    check('press it through: a flap added toward the middle (-y: U1 is further off it in y)', btns[-1] == {'piece': 'back', 'at': [30.0, 28.0], 'name': 'U1',
                                                                          'free_toward': [30.0, 19.0]} and k.calls == [], str(btns[-1]))
    k.sel = ['SW1']
    w.poll_selection()
    check('select SW1: its flap shown', w.press.isChecked())
    w.press.setChecked(False)
    w.part_apply.click()
    check('untick: its flap removed, the other kept', [b['name'] for b in json.load(open(cfg_path))['buttons']] == ['U1'])
    k.calls.clear()
    k.sel = ['U1']
    w.poll_selection()
    w.r_pocket.setChecked(True)
    w.part_apply.click()
    check('U1 (on the back): an air pocket over it on B.Cu', ('add_rule_area', 'CRADL pocket (U1)', 'B.Cu', [21.0, 18.0, 39.0, 38.0]) in k.calls, str(k.calls))
    k.sel = ['SW1', 'U1']
    w.poll_selection()
    check('two selected: nothing to choose', not w.part_apply.isEnabled())

    # the plan
    k.calls.clear()
    w.plan_btn.setChecked(True)
    draws = [c for c in k.calls if c[0] == 'draw']
    check('show the plan: drawn on User.4, the ids kept beside the build', len(draws) == 1 and draws[0][1] == 'User.4'
          and os.path.exists(os.path.join(d, 'cradl-out', 'preview-ids.json')), str(k.calls))
    check('the layer remembered in the config', json.load(open(cfg_path)).get('preview_layer') == 'User.4')
    n = draws[0][2]
    first = list(w.preview_ids)
    k.calls.clear()
    w.reload()
    check('a change redraws it: the old shapes erased first', k.calls[:2] == [('erase', first), ('draw', 'User.4', n)], str(k.calls[:2]))
    k.calls.clear()
    w.plan_btn.setChecked(False)
    check('hide the plan: erased, the ids file gone', k.calls and k.calls[0][0] == 'erase'
          and not os.path.exists(os.path.join(d, 'cradl-out', 'preview-ids.json')))

    # outside KiCad: a board file, read only
    os.remove(cfg_path)
    w2 = ca.Window(cb.FileBridge(board_path), ROOT, app)
    check('outside KiCad: the suggestions shown, the plan off', len(w2.shown) == 3 and not w2.plan_btn.isEnabled())
    w2.accept(next(s for s in w2.shown if s['id'] == 'opening:J1'))
    check('accepting a board change says to open it in KiCad', 'open the board in KiCad' in w2.status.currentMessage(), w2.status.currentMessage())
    check('a value with its size and part kept', ca.opening_value('top 12.5x7 :metal', 'left', True) == 'left shape+0.5 12.5x7 :metal')
finally:
    shutil.rmtree(d)
sys.exit(1 if fails else 0)
