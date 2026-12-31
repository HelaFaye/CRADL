#!/usr/bin/env python3
"""test_cradl_tabs.py -- the window's Case, Loads, Strength and Print tabs, the part panel's details,
skipped suggestions restored and the Settings dialog's tools, driven offscreen with a stand-in for
KiCad and the jobs (build, strength, calibration) intercepted: everything an engineer does without
writing a file by hand. Needs PySide6 (skips without it).

    python3 test/test_cradl_tabs.py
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
    from PySide6 import QtCore, QtWidgets
except ImportError:
    print('skip: the window needs PySide6')
    sys.exit(0)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import cradl_action as ca   # noqa: E402
import cradl_tabs as ct     # noqa: E402
from window_fixtures import BOARD, FakeKiCad   # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(['test'])
d = tempfile.mkdtemp()
ini = os.path.join(d, 'settings.ini')
ct.settings = lambda: QtCore.QSettings(ini, QtCore.QSettings.IniFormat)     # not the user's own settings
try:
    board_path = os.path.join(d, 'b.kicad_pcb')
    open(board_path, 'w').write(BOARD.replace('(property "CRADL_OPENING" "bottom 6x3")',
                                              '(property "CRADL_OPENING" "bottom 6x3")\n    (model "${KICAD9_3DMODEL_DIR}/x/JST_PH_shell.wrl")'))
    cfg_path = os.path.join(d, 'b.cradl.json')
    out = os.path.join(d, 'cradl-out')
    json.dump({'fasten': 'snap', 'lip': {'height': 1.5, 'clear': 0.1}, 'wall': 2.0, '_note': 'keep me',
               'material': {'catalog': 'materials/resins.json', 'name': 'Blu'}}, open(cfg_path, 'w'))
    k = FakeKiCad(board_path)
    k.text = lambda: open(board_path).read()
    w = ca.Window(k, ROOT, app)
    jobs = []

    def fake_start(args, after=None):
        jobs.append(args)
        w._after = after
        return True
    w.start = fake_start
    names = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    check('the tabs, in working order', names == ['Suggestions', 'Selected part', 'Case', 'Loads', 'Build', 'Strength', 'Print'], str(names))

    # Case: the questions
    c = w.case_tab
    check('Case shows the config: snaps, Blu, side walls 2.0', c.snap.isChecked() and 'Blu' in c.resin.currentText()
          and c.walls['wall'].value() == 2.0 and c.walls['back_wall'].value() == 1.0, '%s %s' % (c.resin.currentText(), c.walls['back_wall'].value()))
    check("the resin's figures shown", 'MPa' in c.resin_lbl.text(), c.resin_lbl.text())
    c.screws.setChecked(True)
    c.walls['back_wall'].setValue(1.4)
    c.adv_btn.setChecked(True)
    f = next(f for f in c.fields if f.path == 'snap.per_long_side')
    f.widget.setValue(3)
    lip_h = next(f for f in c.fields if f.path == 'lip.height')
    lip_h.widget.setValue(2.0)
    c.tables['stops'].append({'piece': 'front', 'z': [11.0, 12.5]})
    c.do_save()
    cfg = json.load(open(cfg_path))
    check('saved: screws, the back 1.4, three snaps a side, the lip 2 mm high, a stop', cfg['fasten'] == 'screws' and cfg['back_wall'] == 1.4
          and cfg['snap']['per_long_side'] == 3 and cfg['lip']['height'] == 2.0 and cfg['stops'] == [{'piece': 'front', 'z': [11.0, 12.5]}], str(cfg))
    check('saved: notes and untouched settings kept, defaults not written out', cfg['_note'] == 'keep me' and 'clear' not in cfg
          and 'plug_margin' not in cfg, str(sorted(cfg)))
    t = c.tables['stops'].t
    t.item(0, 1).setText('eleven')
    c.do_save()
    check('a cell that is not a number: not saved, the cell named', 'Not saved' in c.msg.text() and 'eleven' in c.msg.text()
          and json.load(open(cfg_path))['stops'][0]['z'][0] == 11.0, c.msg.text())
    c.load()
    lipf = next(f for f in c.fields if f.path == 'lip')
    lipf.widget.setChecked(False)
    c.snap.setChecked(True)
    c.do_save()
    check('snaps need a lip: turned on again when snaps are chosen', json.load(open(cfg_path)).get('lip', {}).get('height') == 1.5,
          str(json.load(open(cfg_path)).get('lip')))

    # Loads
    L = w.loads_tab
    normal_out_dir = w.out_dir
    port_preview_dir = os.path.join(d, 'port-preview')
    os.makedirs(port_preview_dir, exist_ok=True)
    w.out_dir = port_preview_dir
    json.dump({
        'files': ['back', 'front'],
        'connector_ports': [
            {'ref': 'J10', 'kind': 'cable_exit', 'actual_point_cad_mm': [23.4, -10.25, 6.7],
             'actual_point_step_mm': [20.4, -8.25, 5.7],
             'actual_outward_axis_step': [1.0, 0.0, 0.0]},
            {'ref': 'J11', 'kind': 'mating_face', 'actual_point_cad_mm': [57.1, -9.5, 3.2],
             'actual_point_step_mm': [54.1, -7.5, 2.2],
             'actual_outward_axis_step': [0.0, -1.0, 0.0]},
        ],
    }, open(os.path.join(port_preview_dir, 'report.json'), 'w'))
    k.sel = ['U1']
    w.poll_selection()
    L.refresh_places()
    check('the places: selected part first and resolved physical connector ports are offered',
          L.place.itemText(0) == 'the selected part, U1'
          and L.place.findText('cable exit J10 (outward +X) (resolved STEP port)') >= 0
          and L.place.findText('mating face J11 (outward -Y) (resolved STEP port)') >= 0,
          [L.place.itemText(i) for i in range(L.place.count())])
    L.preset.setCurrentText('thumb on the back')
    L.place.setCurrentIndex(0)
    L.do_add()
    L.preset.setCurrentText('grip on a long side')
    L.do_add()
    L.place.setCurrentIndex(L.place.findText('cable exit J10 (outward +X) (resolved STEP port)'))
    L.do_add()
    force_direction_column = next(i for i, column in enumerate(L.table.cols) if column[0] == 'force_direction')
    L.table.t.item(2, force_direction_column).setText('0.8, 0.6, 0')
    L.do_save()
    loads = json.load(open(cfg_path))['loads']
    check('three loads saved, including a grip located on the resolved cable exit port',
          [x['at'] for x in loads] == [{'ref': 'U1'}, {'edge': '+y'}, {'port': 'J10'}]
          and loads[0]['governs'] == 'back_wall' and loads[1]['push'] == '-y'
          and loads[2].get('z_mm') is None
          and loads[2].get('force_direction') == [0.8, 0.6, 0.0]
          and 'cable exit J10' in loads[2]['name']
          and 'across the case' not in loads[2]['name'],
          str(loads))
    L.load()
    check('Loads tab reload round-trips the custom unit force direction',
          L.table.rows()[2].get('force_direction') == [0.8, 0.6, 0.0], str(L.table.rows()[2]))
    w.out_dir = normal_out_dir

    # Strength
    S = w.strength_tab
    S.run()
    check('no build yet: the check is not started, and says to build', jobs == [] and 'Build the case first' in S.head.text())
    os.makedirs(out, exist_ok=True)
    json.dump({'files': ['back', 'front']}, open(os.path.join(out, 'report.json'), 'w'))
    S.care.setCurrentIndex(1)
    S.run()
    check('careful: the check with the fine mesh', jobs[-1] == ['strength', cfg_path, out, '--size', '2.0', '--fine', '0.6'], str(jobs[-1]))
    rib = {'piece': 'front', 'from': [43.0, -0.15], 'to': [43.0, 2.65], 'width': 2.0, 'z': [0.0, 17.95], 'load': 'grip'}
    json.dump({'material': 'Blu', 'safety_factor': 3.0, 'mesh_size_mm': 2.0, 'fine_mm': 0.6, 'resins': [{
        'resin': 'Blu', 'walls_mm': {'back_wall': 1.32, 'top_wall': 1.06, 'wall': 2.0}, 'ribs': [rib], 'rows': [
            {'load': 'thumb', 'governs': 'back_wall', 't0_mm': 1.2, 'stress_mpa': 20.0, 'allowable_mpa': 17.0, 'deflection_mm': 0.1,
             'limit_mm': 0.25, 'set_by': 'stress', 'needs_mm': 1.32},
            {'load': 'grip', 'governs': 'wall', 't0_mm': 2.0, 'stress_mpa': 26.9, 'allowable_mpa': 17.0, 'deflection_mm': 0.245,
             'limit_mm': 0.3, 'set_by': 'stress', 'needs_mm': 2.52, 'rib': rib}]}]}, open(os.path.join(out, 'strength.json'), 'w'))
    w._after(0)
    items = [S.list.item(i).text() for i in range(S.list.count())]
    check('the verdicts: needs changes, make the back 1.4, a rib for the grip', 'needs changes' in S.head.text()
          and any('Make the back 1.4 mm' in x for x in items) and any('add a rib' in x for x in items), str(items))
    S.do_apply()
    cfg = json.load(open(cfg_path))
    check('Apply: the walls and the rib in the config', (cfg['back_wall'], cfg['top_wall'], cfg['wall']) == (1.4, 1.1, 2.0)
          and cfg['ribs'] == [rib], str((cfg['back_wall'], cfg['top_wall'], cfg['wall'])))
    jobs.clear()
    cfg = json.load(open(cfg_path))
    cfg['back_wall'] = 1.0
    json.dump(cfg, open(cfg_path, 'w'))
    c.load()
    c.do_size_walls()
    started = bool(jobs) and jobs[-1][0] == 'strength'
    w._after(0)
    check('Let CRADL size the walls: saves, checks, then applies what the check found', started
          and json.load(open(cfg_path))['back_wall'] == 1.4, str(jobs))

    # Print: calibration and export
    P = w.print_tab
    P.load()
    check('no calibration print yet: nothing to measure', not P.measure.isEnabled())
    P.do_make()
    check('make the print: needs the build\'s board.json first', 'Build the case first' in P.cal_msg.text())
    json.dump({}, open(os.path.join(out, 'board.json'), 'w'))
    P.do_make()
    check('make the print: calibrate make', jobs[-1] == ['calibrate', 'make', os.path.join(out, 'board.json'), cfg_path,
                                                        os.path.join(out, 'calibration')], str(jobs[-1]))
    os.makedirs(P.cal_dir(), exist_ok=True)
    json.dump({'features': [{'name': 'tray outside, X', 'axis': 'x', 'nominal': 94.0, 'measured': None},
                            {'name': 'comb', 'axis': 'fit', 'slots_mm': [1.0, 1.1, 1.2], 'measured': None}]}, open(P.cal_json(), 'w'))
    w._after(0)
    check('the measurement form: both features', P.table.rowCount() == 2 and P.measure.isEnabled())
    P.table.item(0, 2).setText('92,4')
    P.table.cellWidget(1, 2).setCurrentIndex(2)
    P.do_measure()
    cal = json.load(open(P.cal_json()))
    check('measured: written (a comma read as a point), the comb as its slot\'s index; then measure --apply',
          [x['measured'] for x in cal['features']] == [92.4, 1] and jobs[-1] == ['calibrate', 'measure', P.cal_json(), '--apply', cfg_path],
          str([x['measured'] for x in cal['features']]))
    P.table.item(0, 2).setText('ninety')
    n_jobs = len(jobs)
    P.do_measure()
    check('a measurement that is not a number: refused, named', 'ninety' in P.cal_msg.text() and len(jobs) == n_jobs)
    P.do_export()
    check('export: the print files', jobs[-1] == ['export', out, cfg_path, os.path.join(out, 'print')])

    # the part panel's details
    k.calls.clear()
    k.sel = ['J3']
    w.poll_selection()
    check('J3: its size shown, its model offered', w.size_box.currentIndex() == 1 and w.size_w.value() == 6.0 and w.size_h.value() == 3.0
          and w.model_part.findText('JST_PH_shell') > 0)
    w.size_w.setValue(7.5)
    w.model_part.setCurrentText('JST_PH_shell')
    w.fit.setCurrentIndex(3)
    w.tol[2].setValue(0.4)
    w.part_apply.click()
    check('a size, a model file, a per-axis fit', k.calls == [('set_field', 'J3', 'CRADL_OPENING', 'bottom 7.5x3 :JST_PH_shell'),
                                                             ('set_field', 'J3', 'CRADL_TOLERANCE', 'z 0.4')], str(k.calls))
    check('tolerance text: one number for all three, none for none', ca.tolerance_text(0.3, 0.3, 0.3) == '0.3' and ca.tolerance_text(0, 0, 0) is None)
    k.sel = ['SW1']
    w.poll_selection()
    w.press.setChecked(True)
    check('a suggested switch: its direction kept by default', w.flap_dir.currentText() == 'as suggested')
    w.part_apply.click()
    b = [x for x in json.load(open(cfg_path)).get('buttons', []) if x['name'] == 'SW1']
    check('the flap as suggested', b and b[0]['free_toward'] == [30.0, 19.0] and 'width' not in b[0], str(b))
    w.poll_selection()
    k.sel = []
    w.poll_selection()
    k.sel = ['SW1']
    w.poll_selection()
    check('its flap now set: "as it is now" first', w.flap_dir.currentText() == 'as it is now')
    w.flap_dir.setCurrentText('toward -X (left)')
    w.flap_wf.setValue(4.0)
    w.part_apply.click()
    b = [x for x in json.load(open(cfg_path))['buttons'] if x['name'] == 'SW1']
    check('turned left and narrowed: changed in place', len(b) == 1 and b[0]['free_toward'] == [21.0, 10.0] and b[0]['width'] == [3.0, 4.0], str(b))

    # reach from outside: a jumper's hole turned off, a part that is not a jumper given one
    k.calls.clear()
    k.sel = ['J3']
    w.poll_selection()
    check('J3 (not a jumper): not reached from outside by default', not w.reach.isChecked())
    w.reach.setChecked(True)
    w.part_apply.click()
    check('reach it: CRADL_ACCESS open', ('set_field', 'J3', 'CRADL_ACCESS', 'open') in k.calls, str(k.calls))

    k.calls.clear()
    k.sel = ['JP1']
    w.poll_selection()
    check('JP1 (a jumper): reached from outside by rule', w.reach.isChecked())
    w.reach.setChecked(False)
    w.part_apply.click()
    check("untick: its hole turned off, CRADL_ACCESS none", ('set_field', 'JP1', 'CRADL_ACCESS', 'none') in k.calls, str(k.calls))

    # skipped suggestions back
    w.skip('opening:J1')
    check('skipped', 'opening:J1' not in [s['id'] for s in w.shown] and w.restore_btn.isEnabled())
    w.do_restore()
    check('shown again', 'opening:J1' in [s['id'] for s in w.shown] and '_skip' not in json.load(open(cfg_path)))

    # Settings: the tools chosen, passed to the jobs
    s = ct.settings()
    s.setValue('fem_python', '/opt/fem/bin/python')
    s.sync()
    check('the tools chosen in Settings reach the jobs', ct.tool_env() == {'CRADL_FEM_PYTHON': '/opt/fem/bin/python'}, str(ct.tool_env()))
    dlg = ct.SettingsDialog(w)
    check('the dialog shows them', dlg.edits['fem_python'].text() == '/opt/fem/bin/python')
    started = []
    w.proc.start = lambda prog, args: started.append((prog, args, w.proc.processEnvironment().value('CRADL_FEM_PYTHON')))
    ca.Window.run_program(w, '/usr/bin/python3', ['-m', 'venv', '/x'])
    check('run_program: the program, its arguments, the chosen tools in its environment',
          started == [('/usr/bin/python3', ['-m', 'venv', '/x'], '/opt/fem/bin/python')], str(started))
finally:
    shutil.rmtree(d)
sys.exit(1 if fails else 0)
