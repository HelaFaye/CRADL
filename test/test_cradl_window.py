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
sys.path.insert(0, HERE)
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


from window_fixtures import BOARD, FakeKiCad, fp  # noqa: E402,F401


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
    check('heuristic candidates require review and cannot be bulk-accepted',
          all(s.get('review_required') is True for s in w.shown) and not w.accept_all.isEnabled())
    w.do_accept_all()
    check('bulk acceptance leaves every unverified candidate untouched',
          not k.calls and sorted(s['id'] for s in w.shown) == ['button:SW1', 'opening:J1', 'pocket:U1'], str(k.calls))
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
    check('selected-part role defaults to automatic inference', w.role_box.currentData() == '')
    w.role_box.setCurrentIndex(w.role_box.findData('connector'))
    w.shaped.setChecked(True)
    w.part_apply.click()
    check('role override and shaped opening are both written as footprint fields',
          k.calls == [('set_field', 'J3', 'CRADL_ROLE', 'connector'),
                      ('set_field', 'J3', 'CRADL_OPENING', 'bottom shape+0.5 6x3')], str(k.calls))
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

    # connector access: separately test a real transition from unspecified to external.
    # Earlier suggestions used the explicit external intent already present on the fixture.
    k.calls.clear()
    k.board_text = BOARD.replace(
        '    (property "CRADL_ACCESS_INTENT" "external")\n', '').replace(
        '    (property "CRADL_CABLE_EXIT" "right")\n', '')
    w.reload()
    k.calls.clear()
    k.sel = ['J1']
    w.poll_selection()
    w.access_intent_box.setCurrentIndex(w.access_intent_box.findData('external'))
    w.cable_profile_box.setCurrentIndex(w.cable_profile_box.findData('custom'))
    w.cable_exit_box.setCurrentText('right')
    w.cable_diameter_box.setValue(3.2)
    w.cable_bend_box.setValue(12.0)
    w.cable_clearance_box.setValue(0.0)
    w.part_apply.click()
    expected_connector_writes = [
        ('set_field', 'J1', 'CRADL_ACCESS_INTENT', 'external'),
        ('set_field', 'J1', 'CRADL_CABLE_EXIT', 'right'),
        ('set_field', 'J1', 'CRADL_CABLE_PROFILE', 'custom'),
        ('set_field', 'J1', 'CRADL_CABLE_DIAMETER', '3.2'),
        ('set_field', 'J1', 'CRADL_CABLE_BEND_RADIUS', '12.0'),
        ('set_field', 'J1', 'CRADL_CABLE_CLEARANCE', '0.0'),
    ]
    check('external connector access writes explicit cable intent, custom envelope and exit direction',
          len(k.calls) == len(expected_connector_writes)
          and sorted(k.calls) == sorted(expected_connector_writes),
          'actual=%s expected=%s' % (k.calls, expected_connector_writes))
    check('connector access controls remain distinct from jumper/service access',
          ('set_field', 'J1', 'CRADL_ACCESS', 'open') not in k.calls)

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
