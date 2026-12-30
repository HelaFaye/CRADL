"""cradl_tabs.py -- the window's Case, Loads, Strength and Print tabs and its Settings dialog, so that
everything CRADL does can be done without writing a file by hand. The forms are built from
cradl_schema.py (every setting described once); results come from the files the tools write
(strength.json, calibration.json) and are shown as plain verdicts (cradl_verdict.py).

Each tab is given the window (cradl_action.Window): its config(), save_config(), start() (a `cradl`
subprocess with its log), bridge (KiCad), board (what the board holds) and out_dir.
"""
import json
import os
import shutil
import sys

from PySide6 import QtCore, QtWidgets

CHOICE_KINDS = {'piece': None, 'edge2': ['front', 'back'], 'edge': ['top', 'bottom', 'left', 'right'], 'push': ['+z', '-z', '+x', '-x', '+y', '-y'],
                'governs': ['back_wall', 'top_wall', 'wall']}


def settings():
    return QtCore.QSettings('CRADL', 'CRADL')


def tool_env():
    """the tools chosen in Settings, as the environment `cradl` reads"""
    s = settings()
    env = {}
    for key, var in (('kicad_cli', 'CRADL_KICAD_CLI'), ('freecadcmd', 'CRADL_FREECADCMD'), ('fem_python', 'CRADL_FEM_PYTHON')):
        v = s.value(key, '')
        if v:
            env[var] = v
    return env


class Field:
    """one setting's editor: a spinbox, a check box, a choice, numbers in a row, or an optional number"""

    def __init__(self, sc, path, kind, label, help_, extra, resins):
        self.sc, self.path, self.kind = sc, path, kind
        self.label = QtWidgets.QLabel(label)
        self.label.setToolTip(help_)
        w = None
        if kind in ('mm', 'number'):
            w = QtWidgets.QDoubleSpinBox()
            w.setDecimals(3)
            w.setRange(-1000, 1000)
            w.setSingleStep(0.1 if kind == 'mm' else 0.05)
            if kind == 'mm':
                w.setSuffix(' mm')
        elif kind == 'int':
            w = QtWidgets.QSpinBox()
            w.setRange(0, 100)
        elif kind == 'bool':
            w = QtWidgets.QCheckBox()
        elif kind == 'choice':
            w = QtWidgets.QComboBox()
            w.addItems(extra)
        elif kind == 'resin':
            w = QtWidgets.QComboBox()
            w.addItems(resins)
        elif kind == 'group':
            w = QtWidgets.QCheckBox('on')
            self.group_default = extra
        elif kind in ('optional_mm', 'mm3', 'mm2', 'mm_list', 'optional_mm3', 'text'):
            w = QtWidgets.QLineEdit()
            w.setPlaceholderText({'optional_mm': 'unset', 'mm3': 'a, b, c', 'mm2': 'a, b', 'mm_list': '0, 6.5',
                                  'optional_mm3': 'unset (x, y, z)', 'text': ''}[kind])
        self.widget = w
        w.setToolTip(help_)

    def load(self, cfg):
        sc, v = self.sc, self.sc.effective(cfg, self.path)
        w, k = self.widget, self.kind
        if k in ('mm', 'number'):
            w.setValue(float(v or 0))
        elif k == 'int':
            w.setValue(int(v or 0))
        elif k == 'bool':
            w.setChecked(bool(v))
        elif k in ('choice', 'resin'):
            i = w.findText(str(v), QtCore.Qt.MatchContains) if k == 'resin' else w.findText(str(v))
            if i >= 0:
                w.setCurrentIndex(i)
        elif k == 'group':
            w.setChecked(sc.get(cfg, self.path) is not None)
        else:
            w.setText(sc.show(k, v))

    def store(self, cfg):
        """the value into cfg (only where it differs from what the tools would use anyway)"""
        sc, w, k = self.sc, self.widget, self.kind
        if k in ('mm', 'number'):
            v = round(w.value(), 3)
        elif k == 'int':
            v = w.value()
        elif k == 'bool':
            v = w.isChecked()
        elif k == 'choice':
            v = w.currentText()
        elif k == 'resin':
            v = w.currentText()
        elif k == 'group':
            if w.isChecked() and sc.get(cfg, self.path) is None:
                sc.put(cfg, self.path, dict(self.group_default))
            elif not w.isChecked():
                sc.put(cfg, self.path, None)
            return
        else:
            text = w.text().strip()
            if k in ('optional_mm3',):
                v = None if not text else [float(x) for x in text.replace(',', ' ').split()]
            elif k in ('mm3', 'mm2'):
                v = [float(x) for x in text.replace(',', ' ').split()]
                if len(v) != (3 if k == 'mm3' else 2):
                    raise ValueError('%s: %d numbers' % (self.label.text(), 3 if k == 'mm3' else 2))
            else:
                v = sc.parse(k, text)
        if self.path.split('.')[0] == 'lip' and self.path != 'lip' and sc.get(cfg, 'lip') is None:
            return                                         # the lip is off: its numbers wait
        if v == sc.effective(cfg, self.path) and sc.get(cfg, self.path) is None:
            return
        sc.put(cfg, self.path, v)


class Table:
    """a list of dicts as a table: add, remove, edit cells; choices as drop-downs"""

    def __init__(self, sc, key, pieces):
        self.sc, self.key = sc, key
        self.title, self.help, self.cols, self.new = sc.TABLES[key]
        self.pieces = pieces
        self.box = QtWidgets.QGroupBox(self.title)
        self.box.setToolTip(self.help)
        lay = QtWidgets.QVBoxLayout(self.box)
        self.t = QtWidgets.QTableWidget(0, len(self.cols))
        self.t.setHorizontalHeaderLabels([c[2] for c in self.cols])
        self.t.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.t)
        row = QtWidgets.QHBoxLayout()
        self.add = QtWidgets.QPushButton('Add')
        self.remove = QtWidgets.QPushButton('Remove the selected row')
        row.addWidget(self.add)
        row.addWidget(self.remove)
        row.addStretch(1)
        lay.addLayout(row)
        self.add.clicked.connect(lambda: self.append(dict(self.new)))
        self.remove.clicked.connect(lambda: self.t.removeRow(self.t.currentRow()) if self.t.currentRow() >= 0 else None)

    def append(self, item):
        r = self.t.rowCount()
        self.t.insertRow(r)
        for c, (path, kind, _) in enumerate(self.cols):
            v = self.sc.get(item, path)
            if kind in CHOICE_KINDS:
                cb = QtWidgets.QComboBox()
                cb.addItems(CHOICE_KINDS[kind] or self.pieces)
                if v is not None:
                    if cb.findText(str(v)) < 0:
                        cb.addItem(str(v))
                    cb.setCurrentText(str(v))
                self.t.setCellWidget(r, c, cb)
            else:
                self.t.setItem(r, c, QtWidgets.QTableWidgetItem(self.sc.show(kind, v)))
        self.t.setVerticalHeaderItem(r, QtWidgets.QTableWidgetItem(str(r + 1)))
        self._extra = getattr(self, '_extra', [])
        self._extra.append({k: v for k, v in item.items() if k not in {p.split('.')[0] for p, _, _ in self.cols}})

    def load(self, rows):
        self.t.setRowCount(0)
        self._extra = []
        for item in rows or []:
            self.append(item)

    def rows(self):
        """the table as a list of dicts; ValueError naming the cell if one does not read"""
        out = []
        for r in range(self.t.rowCount()):
            item = dict(self._extra[r]) if r < len(self._extra) else {}
            for c, (path, kind, label) in enumerate(self.cols):
                w = self.t.cellWidget(r, c)
                text = w.currentText() if w is not None else (self.t.item(r, c).text() if self.t.item(r, c) else '')
                if kind in CHOICE_KINDS:
                    v = text
                elif kind == 'text':
                    v = text or None
                else:
                    try:
                        v = self.sc.parse('optional_mm' if kind == 'optional_mm' else kind, text) if text.strip() else None
                    except (ValueError, IndexError):
                        raise ValueError('%s, row %d, %s: "%s" is not a %s' % (self.title, r + 1, label, text,
                                                                               'place (X, Y or ref U1)' if kind == 'at' else 'number'))
                if v is not None:
                    self.sc.put(item, path, v)
            out.append(item)
        return out


class CaseTab:
    def __init__(self, w):
        self.w = w
        sc = w.sc
        self.page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(self.page)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll, 1)
        inner = QtWidgets.QWidget()
        scroll.setWidget(inner)
        lay = QtWidgets.QVBoxLayout(inner)
        self.resins = w.resin_names()

        q = QtWidgets.QGroupBox('The case')
        ql = QtWidgets.QFormLayout(q)
        self.snap = QtWidgets.QRadioButton('Snaps together, no extra parts')
        self.screws = QtWidgets.QRadioButton('Screws into heat-set inserts')
        close_row = QtWidgets.QHBoxLayout()
        close_row.addWidget(self.snap)
        close_row.addWidget(self.screws)
        ql.addRow('How does it close?', close_row)
        self.resin = QtWidgets.QComboBox()
        self.resin.addItems(self.resins)
        self.resin_lbl = QtWidgets.QLabel()
        self.resin_lbl.setWordWrap(True)
        ql.addRow('What is it printed in?', self.resin)
        ql.addRow('', self.resin_lbl)
        walls = QtWidgets.QHBoxLayout()
        self.walls = {}
        for key, name in (('back_wall', 'back'), ('top_wall', 'front'), ('wall', 'sides')):
            sp = QtWidgets.QDoubleSpinBox()
            sp.setRange(0.4, 10)
            sp.setDecimals(2)
            sp.setSingleStep(0.1)
            sp.setSuffix(' mm')
            walls.addWidget(QtWidgets.QLabel(name))
            walls.addWidget(sp)
            self.walls[key] = sp
        self.size_walls = QtWidgets.QPushButton('Let CRADL size the walls')
        self.size_walls.setToolTip('check the case\'s strength under its loads, then set each wall to what it needs')
        walls.addWidget(self.size_walls)
        walls.addStretch(1)
        ql.addRow('Walls', walls)
        lay.addWidget(q)

        self.adv_btn = QtWidgets.QToolButton()
        self.adv_btn.setText('Advanced settings')
        self.adv_btn.setCheckable(True)
        self.adv_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.adv_btn.setArrowType(QtCore.Qt.RightArrow)
        lay.addWidget(self.adv_btn)
        self.adv = QtWidgets.QWidget()
        al = QtWidgets.QVBoxLayout(self.adv)
        self.fields = []
        for sec, rows in sc.SECTIONS:
            box = QtWidgets.QGroupBox(sec)
            fl = QtWidgets.QFormLayout(box)
            for row in rows:
                path, kind, label, help_ = row[:4]
                if path in ('fasten', 'material.name', 'wall', 'back_wall', 'top_wall'):
                    continue                               # asked above
                f = Field(sc, path, kind, label, help_, row[4] if len(row) > 4 else None, self.resins)
                fl.addRow(f.label, f.widget)
                self.fields.append(f)
            al.addWidget(box)
        self.tables = {}
        for key in ('buttons', 'access_points', 'stops', 'pads', 'ribs'):
            t = Table(sc, key, w.piece_names())
            al.addWidget(t.box)
            self.tables[key] = t
        self.adv.setVisible(False)
        lay.addWidget(self.adv)
        lay.addStretch(1)

        bar = QtWidgets.QHBoxLayout()
        self.save = QtWidgets.QPushButton('Save')
        self.revert = QtWidgets.QPushButton('Revert')
        self.msg = QtWidgets.QLabel()
        bar.addWidget(self.save)
        bar.addWidget(self.revert)
        bar.addWidget(self.msg, 1)
        outer.addLayout(bar)
        self.adv_btn.toggled.connect(self.show_adv)
        self.resin.currentTextChanged.connect(self.show_resin)
        self.save.clicked.connect(self.do_save)
        self.revert.clicked.connect(self.load)
        self.size_walls.clicked.connect(self.do_size_walls)

    def show_adv(self, on):
        self.adv.setVisible(on)
        self.adv_btn.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)

    def show_resin(self, name):
        r = self.w.resin(name)
        if r:
            self.resin_lbl.setText('strength %.0f MPa (%s), stiffness %.0f MPa%s%s' % (
                r['strength'], r.get('strength_key', '').replace('_mpa', '').replace('_', ' '), r['modulus'],
                ', stretches %.0f %% before breaking' % r['elongation'] if r.get('elongation') else '',
                ', softens at %.0f C' % r['hdt'] if r.get('hdt') else ''))
        else:
            self.resin_lbl.setText('')

    def load(self):
        sc, cfg = self.w.sc, self.w.config()
        (self.snap if sc.effective(cfg, 'fasten') == 'snap' else self.screws).setChecked(True)
        name = sc.effective(cfg, 'material.name')
        i = self.resin.findText(name, QtCore.Qt.MatchContains)
        if i >= 0:
            self.resin.setCurrentIndex(i)
        self.show_resin(self.resin.currentText())
        for key, sp in self.walls.items():
            sp.setValue(float(sc.effective(cfg, key)))
        for f in self.fields:
            f.load(cfg)
        for key, t in self.tables.items():
            t.load(cfg.get(key, []))
        self.msg.setText('')

    def collect(self):
        """the config as the tab has it; ValueError naming what does not read"""
        sc = self.w.sc
        cfg = self.w.config() or dict(self.w.starter())
        cfg['fasten'] = 'snap' if self.snap.isChecked() else 'screws'
        chosen, had = self.resin.currentText(), sc.get(cfg, 'material.name')
        if not (had and had.lower() in chosen.lower()):     # keep the config's own name while it still picks this resin
            sc.put(cfg, 'material.name', chosen)
        sc.put(cfg, 'material.catalog', sc.get(cfg, 'material.catalog') or 'materials/resins.json')
        for key, sp in self.walls.items():
            cfg[key] = round(sp.value(), 2)
        for f in self.fields:
            f.store(cfg)
        for key, t in self.tables.items():
            rows = t.rows()
            if rows or key in cfg:
                cfg[key] = rows
        if cfg['fasten'] == 'snap' and not cfg.get('lip'):
            cfg['lip'] = {'height': 1.5, 'clear': 0.1, 'thickness': 0.6}    # snaps catch in the lip
        return cfg

    def do_save(self):
        try:
            cfg = self.collect()
        except ValueError as ex:
            self.msg.setText('Not saved: %s' % ex)
            return False
        self.w.save_config(cfg)
        self.w.reload()
        self.msg.setText('Saved.')
        return True

    def do_size_walls(self):
        if self.do_save():
            self.w.strength_tab.run(apply_after=True)


class LoadsTab:
    def __init__(self, w):
        self.w = w
        self.page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(self.page)
        intro = QtWidgets.QLabel('What the case must take. Pick what it meets and where, then adjust the numbers '
                                 'if you like; the strength check sizes the walls from these. For connector '
                                 'insertion, withdrawal or cable pull, choose a resolved port and explicitly '
                                 'set the force, push direction, patch radius and (if needed) Z height. '
                                 'A generic thumb/grip preset is only a starting template, not a validated '
                                 'connector load case; CRADL does not invent connector forces.')
        intro.setWordWrap(True)
        lay.addWidget(intro)
        row = QtWidgets.QHBoxLayout()
        self.preset = QtWidgets.QComboBox()
        self.preset.addItems(list(w.cv.PRESETS))
        self.place = QtWidgets.QComboBox()
        self.add = QtWidgets.QPushButton('Add')
        row.addWidget(QtWidgets.QLabel('Add'))
        row.addWidget(self.preset)
        row.addWidget(QtWidgets.QLabel('at'))
        row.addWidget(self.place, 1)
        row.addWidget(self.add)
        lay.addLayout(row)
        self.what = QtWidgets.QLabel()
        self.what.setWordWrap(True)
        lay.addWidget(self.what)
        self.table = Table(w.sc, 'loads', w.piece_names())
        lay.addWidget(self.table.box, 1)
        bar = QtWidgets.QHBoxLayout()
        self.save = QtWidgets.QPushButton('Save')
        self.msg = QtWidgets.QLabel()
        bar.addWidget(self.save)
        bar.addWidget(self.msg, 1)
        lay.addLayout(bar)
        self.preset.currentTextChanged.connect(self.show_preset)
        self.add.clicked.connect(self.do_add)
        self.save.clicked.connect(self.do_save)

    def places(self):
        """where a load can go: the part selected in KiCad, each part, each pocket, the middle of the board"""
        out = []
        sel = self.w.part_ref
        if sel:
            out.append(('the selected part, %s' % sel, {'ref': sel}))
        b = self.w.board
        if b:
            for i, p in enumerate(b.get('pockets', [])):
                out.append(('over the %s' % p['name'], {'pocket': i}))
            o = b['board']['outline']
            out.append(('the middle of the board', [round((o[0] + o[2]) / 2, 2), round((o[1] + o[3]) / 2, 2)]))
            for f in b['footprints']:
                if f.get('ref') and not f['ref'].startswith(('R', 'C', 'H', 'D', 'Q')):
                    out.append(('part %s (%s)' % (f['ref'], f.get('value', '')), {'ref': f['ref']}))
        report_path = os.path.join(self.w.out_dir, 'report.json') if self.w.out_dir else ''
        if report_path and os.path.isfile(report_path):
            try:
                report = json.load(open(report_path))
                resolved_ports = report.get('connector_ports', [])
                has_translation = isinstance(report.get('case_step_translation_mm'), (list, tuple))
                if isinstance(resolved_ports, list) and resolved_ports:
                    for item in resolved_ports:
                        has_step_point = bool(item.get('actual_point_step_mm'))
                        has_transformable_point = bool(item.get('actual_point_cad_mm')) and has_translation
                        if item.get('ref') and (has_step_point or has_transformable_point):
                            label = 'cable exit' if item.get('kind') == 'cable_exit' else 'mating face'
                            axis = item.get('actual_outward_axis_step')
                            direction_label = ''
                            if isinstance(axis, (list, tuple)) and len(axis) == 3:
                                dominant = max(range(3), key=lambda index: abs(float(axis[index])))
                                if abs(abs(float(axis[dominant])) - 1.0) <= 1e-4:
                                    direction_label = ' (outward %s%s)' % (
                                        '+' if axis[dominant] >= 0 else '-', ('X', 'Y', 'Z')[dominant])
                            out.append(('%s %s%s (resolved STEP port)' % (label, item['ref'], direction_label),
                                        {'port': item['ref']}))
                else:
                    # Older reports are surfaced only when their source CAD point can be
                    # transformed into the case STEP frame with a recorded translation.
                    for kind, step_key, cad_key, label in (
                        ('cable_routes', 'actual_exit_step_mm', 'actual_exit_cad_mm', 'cable exit'),
                        ('mating_envelopes', 'actual_face_step_mm', 'actual_face_cad_mm', 'mating face'),
                    ):
                        for item in report.get(kind, []):
                            if item.get('ref') and (item.get(step_key) or (item.get(cad_key) and has_translation)):
                                out.append(('%s %s (resolved STEP port)' % (label, item['ref']),
                                            {'port': item['ref']}))
            except (OSError, ValueError, TypeError):
                pass
        return out

    def refresh_places(self):
        cur = self.place.currentText()
        self.place.clear()
        self._places = self.places()
        self.place.addItems([p[0] for p in self._places])
        i = self.place.findText(cur)
        if i >= 0:
            self.place.setCurrentIndex(i)

    def show_preset(self, name):
        p = self.w.cv.PRESETS.get(name)
        if p:
            self.what.setText('%s: %g N over a patch %g mm across, pushing %s on the %s; it sizes %s.' % (
                p[5].capitalize(), p[2], 2 * p[3], p[1], p[0], self.w.cv.WALL_WORDS[p[4]]))

    def do_add(self):
        i = self.place.currentIndex()
        at = self._places[i][1] if 0 <= i < len(self._places) else [0.0, 0.0]
        ld = self.w.cv.preset_load(self.preset.currentText(), at)
        # Grip presets normally target a case edge. An explicit resolved connector
        # port is more specific and must remain the selected physical load location.
        if isinstance(at, dict) and 'port' in at:
            ld['at'] = dict(at)
        place_label = self.place.currentText()
        if self.preset.currentText().startswith('grip') and not (isinstance(at, dict) and 'port' in at):
            place_label = 'across the case'
        ld['name'] = '%s, %s' % (self.preset.currentText(), place_label)
        self.table.append(ld)

    def load(self):
        self.table.load(self.w.config().get('loads', []))
        self.refresh_places()
        self.show_preset(self.preset.currentText())

    def do_save(self):
        try:
            rows = self.table.rows()
        except ValueError as ex:
            self.msg.setText('Not saved: %s' % ex)
            return
        cfg = self.w.config() or dict(self.w.starter())
        cfg['loads'] = rows
        self.w.save_config(cfg)
        self.msg.setText('Saved: %d load%s.' % (len(rows), '' if len(rows) == 1 else 's'))


class StrengthTab:
    def __init__(self, w):
        self.w = w
        self.page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(self.page)
        row = QtWidgets.QHBoxLayout()
        self.care = QtWidgets.QComboBox()
        self.care.addItems(['Quick (minutes)', 'Careful (finer at the joints and loads, about an hour)'])
        self.run_btn = QtWidgets.QPushButton('Check the strength')
        self.apply_btn = QtWidgets.QPushButton('Apply the fixes')
        row.addWidget(self.care)
        row.addWidget(self.run_btn)
        row.addWidget(self.apply_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.head = QtWidgets.QLabel()
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.list = QtWidgets.QListWidget()
        self.list.setWordWrap(True)
        lay.addWidget(self.list, 1)
        self.need = QtWidgets.QLabel()
        self.need.setWordWrap(True)
        lay.addWidget(self.need)
        self.run_btn.clicked.connect(lambda: self.run(apply_after=False))
        self.apply_btn.clicked.connect(self.do_apply)

    def path(self):
        return os.path.join(self.w.out_dir, 'strength.json')

    def run(self, apply_after=False):
        w = self.w
        if not os.path.exists(os.path.join(w.out_dir, 'report.json')):
            self.head.setText('Build the case first (Build tab): the check needs its pieces.')
            w.tabs.setCurrentWidget(self.page)
            return
        args = ['strength', w.cfg_path, w.out_dir, '--size', '2.0']
        if self.care.currentIndex() == 1:
            args += ['--fine', '0.6']
        w.tabs.setCurrentWidget(self.page)
        self.head.setText('Checking... (the log is on the Build tab)')

        def done(code):
            self.load()
            if code == 0 and apply_after:
                self.do_apply()
        w.start(args, after=done)

    def load(self):
        self.list.clear()
        self.apply_btn.setEnabled(False)
        if not os.path.exists(self.path()):
            self.head.setText('Not checked yet.')
            return
        st = json.load(open(self.path()))
        self.st = st
        vs = self.w.cv.verdicts(st)
        ok = all(v['ok'] for v in vs)
        self.head.setText('<b>%s</b> in %s, safety factor %g, mesh %g mm%s.' % (
            'The case takes every load' if ok else 'The case needs changes', st['material'], st['safety_factor'],
            st['mesh_size_mm'], ', %g mm fine' % st['fine_mm'] if st.get('fine_mm') else ''))
        for v in vs:
            it = QtWidgets.QListWidgetItem(('\u2713 ' if v['ok'] else '\u2717 ') + v['text'])
            self.list.addItem(it)
        self.apply_btn.setEnabled(True)                    # the walls it needs, thinner where there is room

    def do_apply(self):
        if not getattr(self, 'st', None):
            return
        cfg = self.w.cv.apply_walls(self.w.config(), self.st)
        self.w.save_config(cfg)
        self.head.setText(self.head.text() + '<br>Applied: back %.1f, front %.1f, sides %.1f mm, %d rib%s. Build again '
                          'and check again to confirm.' % (cfg.get('back_wall', 0), cfg.get('top_wall', 0), cfg.get('wall', 0),
                                                           len(cfg.get('ribs', [])), '' if len(cfg.get('ribs', [])) == 1 else 's'))
        self.w.reload()


class PrintTab:
    def __init__(self, w):
        self.w = w
        self.page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(self.page)
        cal = QtWidgets.QGroupBox('Calibration: print one small part, measure it, and CRADL scales the case to shrink to size')
        cl = QtWidgets.QVBoxLayout(cal)
        row = QtWidgets.QHBoxLayout()
        self.make = QtWidgets.QPushButton('1. Make the calibration print')
        self.open_cal = QtWidgets.QPushButton('Open its folder')
        row.addWidget(self.make)
        row.addWidget(self.open_cal)
        row.addStretch(1)
        cl.addLayout(row)
        cl.addWidget(QtWidgets.QLabel('2. Print it, cure it, measure each feature with calipers:'))
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Feature', 'Should be (mm)', 'Measured'])
        self.table.horizontalHeader().setStretchLastSection(True)
        cl.addWidget(self.table, 1)
        row2 = QtWidgets.QHBoxLayout()
        self.measure = QtWidgets.QPushButton('3. Work out the scale and use it')
        self.cal_msg = QtWidgets.QLabel()
        self.cal_msg.setWordWrap(True)
        row2.addWidget(self.measure)
        row2.addWidget(self.cal_msg, 1)
        cl.addLayout(row2)
        lay.addWidget(cal, 1)
        ex = QtWidgets.QGroupBox('The files to print')
        el = QtWidgets.QHBoxLayout(ex)
        self.export = QtWidgets.QPushButton('Write the print files (STL and STEP)')
        self.open_print = QtWidgets.QPushButton('Open their folder')
        self.ex_msg = QtWidgets.QLabel()
        el.addWidget(self.export)
        el.addWidget(self.open_print)
        el.addWidget(self.ex_msg, 1)
        lay.addWidget(ex)
        self.make.clicked.connect(self.do_make)
        self.measure.clicked.connect(self.do_measure)
        self.export.clicked.connect(self.do_export)
        self.open_cal.clicked.connect(lambda: self.w.open_folder(self.cal_dir()))
        self.open_print.clicked.connect(lambda: self.w.open_folder(os.path.join(self.w.out_dir, 'print')))

    def cal_dir(self):
        return os.path.join(self.w.out_dir, 'calibration')

    def cal_json(self):
        return os.path.join(self.cal_dir(), 'calibration.json')

    def do_make(self):
        if not os.path.exists(os.path.join(self.w.out_dir, 'board.json')):
            self.cal_msg.setText('Build the case first (Build tab): the print is made from the board CRADL read.')
            return
        self.w.start(['calibrate', 'make', os.path.join(self.w.out_dir, 'board.json'), self.w.cfg_path, self.cal_dir()],
                     after=lambda code: self.load())

    def load(self):
        self.table.setRowCount(0)
        self.feats = []
        has = os.path.exists(self.cal_json())
        self.measure.setEnabled(has)
        self.open_cal.setEnabled(os.path.isdir(self.cal_dir()))
        self.open_print.setEnabled(os.path.isdir(os.path.join(self.w.out_dir, 'print')))
        self.export.setEnabled(os.path.exists(os.path.join(self.w.out_dir, 'report.json')))
        scale = self.w.config().get('print_scale')
        self.ex_msg.setText('scaled by %s (calibrated)' % ', '.join('%g' % v for v in scale) if scale else
                            'not calibrated: the pieces would print a little small')
        if not has:
            return
        cal = json.load(open(self.cal_json()))
        self.feats = cal['features']
        for f in self.feats:
            r = self.table.rowCount()
            self.table.insertRow(r)
            it = QtWidgets.QTableWidgetItem(f['name'])
            it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
            self.table.setItem(r, 0, it)
            if f['axis'] == 'fit':
                nom = QtWidgets.QTableWidgetItem('slots %s' % ', '.join('%g' % v for v in f['slots_mm']))
                nom.setFlags(nom.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(r, 1, nom)
                cb = QtWidgets.QComboBox()
                cb.addItems(['not measured'] + ['the %g mm slot fits' % v for v in f['slots_mm']])
                if f.get('measured') is not None:
                    cb.setCurrentIndex(int(f['measured']) + 1)
                self.table.setCellWidget(r, 2, cb)
            else:
                nom = QtWidgets.QTableWidgetItem('%g' % f['nominal'])
                nom.setFlags(nom.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(r, 1, nom)
                self.table.setItem(r, 2, QtWidgets.QTableWidgetItem('' if f.get('measured') is None else '%g' % f['measured']))

    def save_measurements(self):
        cal = json.load(open(self.cal_json()))
        for r, f in enumerate(cal['features']):
            if f['axis'] == 'fit':
                i = self.table.cellWidget(r, 2).currentIndex()
                f['measured'] = None if i == 0 else i - 1
            else:
                text = (self.table.item(r, 2).text() if self.table.item(r, 2) else '').strip()
                if text:
                    try:
                        f['measured'] = float(text.replace(',', '.'))
                    except ValueError:
                        raise ValueError('%s: "%s" is not a number' % (f['name'], text))
                else:
                    f['measured'] = None
        json.dump(cal, open(self.cal_json(), 'w'), indent=1)
        return sum(1 for f in cal['features'] if f.get('measured') is not None)

    def do_measure(self):
        try:
            n = self.save_measurements()
        except ValueError as ex:
            self.cal_msg.setText('Not used: %s' % ex)
            return
        if not n:
            self.cal_msg.setText('Enter at least one measurement.')
            return

        def done(code):
            scale = self.w.config().get('print_scale')
            self.cal_msg.setText('Scale in use: %s.' % ', '.join('%g' % v for v in scale) if code == 0 and scale else
                                 'See the log on the Build tab.')
            self.load()
        self.w.start(['calibrate', 'measure', self.cal_json(), '--apply', self.w.cfg_path], after=done)

    def do_export(self):
        self.w.start(['export', self.w.out_dir, self.w.cfg_path, os.path.join(self.w.out_dir, 'print')],
                     after=lambda code: (self.load(), self.ex_msg.setText('Written to %s' % os.path.join(self.w.out_dir, 'print'))
                                         if code == 0 else None))


class SettingsDialog:
    """where the tools are, chosen with a file picker (remembered), and the strength check's Python
    installed with one click"""

    def __init__(self, w):
        self.w = w
        self.d = d = QtWidgets.QDialog(w.win)
        d.setWindowTitle('CRADL settings')
        lay = QtWidgets.QFormLayout(d)
        self.edits = {}
        s = settings()
        for key, label in (('kicad_cli', 'kicad-cli'), ('freecadcmd', 'FreeCAD (freecadcmd)'),
                           ('fem_python', 'Python for the strength check')):
            row = QtWidgets.QHBoxLayout()
            e = QtWidgets.QLineEdit(s.value(key, ''))
            e.setPlaceholderText('found by itself')
            pick = QtWidgets.QPushButton('Choose...')
            pick.clicked.connect(lambda _=False, e_=e, l_=label: self.choose(e_, l_))
            row.addWidget(e, 1)
            row.addWidget(pick)
            lay.addRow(label, row)
            self.edits[key] = e
        self.install = QtWidgets.QPushButton('Install the strength check\'s Python (gmsh, scikit-fem; a few hundred MB)')
        lay.addRow('', self.install)
        self.msg = QtWidgets.QLabel()
        self.msg.setWordWrap(True)
        lay.addRow('', self.msg)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        lay.addRow(bb)
        bb.accepted.connect(self.save)
        bb.rejected.connect(d.reject)
        self.install.clicked.connect(self.do_install)

    def choose(self, edit, label):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self.d, 'Where is %s?' % label, os.path.dirname(edit.text() or '/usr/bin'))
        if path:
            edit.setText(path)

    def save(self):
        s = settings()
        for key, e in self.edits.items():
            s.setValue(key, e.text().strip())
        self.d.accept()
        self.w.start(['tools'])

    def venv_dir(self):
        """beside CRADL (where `cradl` looks first) when that folder can be written, else the user's data folder"""
        home = self.w.home
        if home and os.access(home, os.W_OK):
            return os.path.join(home, 'fem-venv')
        base = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppDataLocation) or os.path.expanduser('~/.local/share/CRADL')
        return os.path.join(base, 'fem-venv')

    def do_install(self):
        py = shutil.which('python3') or shutil.which('python') or sys.executable
        venv = self.venv_dir()
        exe = os.path.join(venv, 'Scripts' if os.name == 'nt' else 'bin', 'python')
        self.msg.setText('Installing into %s (the log is on the Build tab)...' % venv)

        def step2(code):
            if code:
                self.msg.setText('Could not make the environment (see the log).')
                return
            self.w.run_program(exe, ['-m', 'pip', 'install', 'gmsh', 'scikit-fem', 'meshio', 'scipy', 'numpy', 'pyamg'],
                               after=step3)

        def step3(code):
            if code:
                self.msg.setText('The install failed (see the log).')
                return
            self.edits['fem_python'].setText(exe)
            settings().setValue('fem_python', exe)
            self.msg.setText('Installed: %s' % exe)
            self.w.start(['tools'])
        self.w.run_program(py, ['-m', 'venv', venv], after=step2)

    def exec(self):
        return self.d.exec()
