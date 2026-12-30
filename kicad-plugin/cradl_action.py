#!/usr/bin/env python3
"""cradl_action.py -- CRADL's window in KiCad (doc/PLUGIN.md).

KiCad starts this from the PCB editor's toolbar (plugin.json), in the plugin's own Python environment
(requirements.txt: kicad-python, PySide6), with KICAD_API_SOCKET and KICAD_API_TOKEN set. The window
talks to KiCad through cradl_bridge.py and runs the long jobs (build, render) as `cradl --json`
subprocesses, so KiCad is never held up.

    python3 cradl_action.py [--board BOARD.kicad_pcb]     (outside KiCad: a look, nothing changed)

Task first: nobody needs CRADL's field names, rule areas or JSON.

  - Suggestions: what CRADL proposes for the board (cradl_suggest.py), each in plain words with why,
    Accept or Skip; what is already set, listed. Accepting makes the change in KiCad (a field, a rule
    area) or in the config (a flap), each an undo step in KiCad.
  - Selected part: click a footprint in KiCad and choose what the case does there: cover it, an
    opening in a wall (shaped to it or not), a window, an air pocket; a flap to press it; how loose
    it fits.
  - Show the plan on the board: the case's shapes (cradl_plan.py) drawn on a user layer of the board
    in a second, redrawn after each change, removed again with one click.
  - Build: the case into cradl-out beside the board, with its log and a render.

The config is BOARD.cradl.json beside the board; the numbers in it stay editable for anyone who wants
them, and the command line reads the same file.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))   # through a symlink in KiCad's plugins folder
sys.path.insert(0, HERE)
SOURCE_ROOT = os.path.dirname(HERE)
if os.path.isfile(os.path.join(SOURCE_ROOT, 'cradl_rules.py')):
    sys.path.insert(0, SOURCE_ROOT)
import cradl_bridge  # noqa: E402
import cradl_rules  # noqa: E402

STARTER = {
    "_note": "a starter CRADL config (the window wrote it): two pieces parted at the board's front, a skin round the "
             "parts, snapped together with a lip and pins, Siraya Tech Blu Clear V2. See CRADL's README for every setting.",
    "splits": [0.0], "clear": 0.25, "edge_clear": 0.3, "wall": 1.8, "back_wall": 1.2, "top_wall": 1.2,
    "material": {"catalog": "materials/resins.json", "name": "Blu"},
    "fasten": "snap", "lip": {"height": 1.5, "clear": 0.1, "thickness": 0.6},
    "peg": {"clear": 0.2, "collar": None, "tip": 0.8, "boss": 5.6}, "snap": {"style": "inside"},
}
FITS = [('Standard', None), ('Loose (+0.3 mm)', '0.3'), ('Very loose (+0.6 mm)', '0.6'), ('Per axis', 'axes')]
DIRECTIONS = [('toward the board\'s middle', None), ('toward +X (right)', (1, 0)), ('toward -X (left)', (-1, 0)),
              ('toward +Y (down)', (0, 1)), ('toward -Y (up)', (0, -1))]
WALLS = ['top', 'bottom', 'left', 'right']
ROLE_CHOICES = [
    ('Automatic (infer from board)', ''),
    ('Ignore for automatic case design', 'ignore'),
    ('Connector / cable interface', 'connector'),
    ('Push button', 'button'),
    ('Radio / antenna module', 'radio'),
    ('Display / screen', 'display'),
]


def cradl_home():
    for cand in (os.environ.get('CRADL_HOME'), os.path.dirname(HERE), HERE):
        if cand and os.path.isfile(os.path.join(cand, 'cradl')):
            return cand
    return None


def opening_spec(wall, shaped, size=None, part=None):
    """a CRADL_OPENING from the panel's choices"""
    words = [wall] + (['shape+0.5'] if shaped else [])
    if size:
        words.append('%gx%g' % tuple(size))
    if part:
        words.append(':' + part)
    return ' '.join(words)


def tolerance_text(x, y, z):
    """a CRADL_TOLERANCE from three axes (zeros left out; None if all are)"""
    if x == y == z and x:
        return '%g' % x
    words = ['%s %g' % (a, v) for a, v in zip('xyz', (x, y, z)) if v]
    return ' '.join(words) or None


def opening_value(old, wall, shaped):
    """a CRADL_OPENING for that wall, shaped or not, keeping the old one's size and :part"""
    keep = [w for w in (old or '').split()[1:] if not w.startswith('shape')]
    return ' '.join([wall] + (['shape+0.5'] if shaped else []) + keep)


class Window:
    def __init__(self, bridge, home, app=None):
        from PySide6 import QtCore, QtGui, QtWidgets
        self.Qt, self.QtGui, self.W = QtCore, QtGui, QtWidgets
        self.bridge, self.home = bridge, home
        if home:
            sys.path.insert(0, home)
        import cradl_kicad
        import cradl_plan
        import cradl_schema
        import cradl_suggest
        import cradl_verdict
        self.ck, self.cp, self.cs, self.sc, self.cv = cradl_kicad, cradl_plan, cradl_suggest, cradl_schema, cradl_verdict
        self._resins = None
        self.board_path = bridge.name() if bridge else None
        self.cfg_path = os.path.splitext(self.board_path)[0] + '.cradl.json' if self.board_path else ''
        self.out_dir = os.path.join(os.path.dirname(self.board_path), 'cradl-out') if self.board_path else ''
        self.kicad_cli = bridge.kicad_cli() if bridge and hasattr(bridge, 'kicad_cli') else None
        self.preview_ids, self.part_ref = [], None
        self.board, self.res = None, {'suggestions': [], 'covered': []}
        self._build_ui()
        self.reload()

    # ---------------------------------------------------------------- helpers the tabs use
    def starter(self):
        return STARTER

    def piece_names(self):
        rep = os.path.join(self.out_dir, 'report.json') if self.out_dir else ''
        if rep and os.path.exists(rep):
            return json.load(open(rep))['files']
        n = len(self.sc.effective(self.config(), 'splits') or [0]) + 1
        return ['back'] + ['middle%d' % i for i in range(1, n - 1)] + ['front']

    def resins_all(self):
        if self._resins is None:
            cat = os.path.join(self.home or '', 'materials', 'resins.json')
            try:
                import cradl_resins
                self._resins = cradl_resins.resins(cat)
            except Exception:                              # an unreadable catalog: the names alone
                try:
                    self._resins = [{'name': '%s %s' % (r['maker'], r['name']), 'strength': 0, 'modulus': 0}
                                    for r in json.load(open(cat))['resins']]
                except Exception:
                    self._resins = []
        return self._resins

    def resin_names(self):
        return [r['name'] for r in self.resins_all()]

    def resin(self, name):
        return next((r for r in self.resins_all() if r['name'] == name and r.get('modulus')), None)

    def open_folder(self, path):
        if os.path.isdir(path):
            self.QtGui.QDesktopServices.openUrl(self.Qt.QUrl.fromLocalFile(path))

    # ---------------------------------------------------------------- layout
    def _build_ui(self):
        QtCore, QtWidgets = self.Qt, self.W
        self.win = win = QtWidgets.QMainWindow()
        win.setWindowTitle('CRADL')
        win.resize(1100, 780)
        central = QtWidgets.QWidget()
        win.setCentralWidget(central)
        lay = QtWidgets.QVBoxLayout(central)
        form = QtWidgets.QFormLayout()
        self.board_lbl = QtWidgets.QLabel(self.board_path or 'no board')
        self.board_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.cfg_lbl = QtWidgets.QLabel()
        self.tools_lbl = QtWidgets.QLabel('looking...')
        form.addRow('Board', self.board_lbl)
        form.addRow('Config', self.cfg_lbl)
        tools_row = QtWidgets.QHBoxLayout()
        tools_row.addWidget(self.tools_lbl, 1)
        self.settings_btn = QtWidgets.QPushButton('Settings...')
        tools_row.addWidget(self.settings_btn)
        form.addRow('Tools', tools_row)
        lay.addLayout(form)

        plan_bar = QtWidgets.QHBoxLayout()
        self.plan_btn = QtWidgets.QPushButton('Show the plan on the board')
        self.plan_btn.setCheckable(True)
        self.plan_layer = QtWidgets.QComboBox()
        self.plan_layer.setToolTip('the user layer the plan is drawn on')
        plan_bar.addWidget(self.plan_btn)
        plan_bar.addWidget(QtWidgets.QLabel('on'))
        plan_bar.addWidget(self.plan_layer)
        plan_bar.addStretch(1)
        lay.addLayout(plan_bar)

        self.tabs = QtWidgets.QTabWidget()
        lay.addWidget(self.tabs, 1)
        import cradl_tabs
        self.ct = cradl_tabs
        self.case_tab = cradl_tabs.CaseTab(self)
        self.tabs.addTab(self.case_tab.page, 'Case')

        # suggestions
        sug = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(sug)
        top = QtWidgets.QHBoxLayout()
        self.sug_head = QtWidgets.QLabel()
        self.accept_all = QtWidgets.QPushButton('Accept all verified')
        top.addWidget(self.sug_head, 1)
        top.addWidget(self.accept_all)
        sl.addLayout(top)
        self.sug_list = QtWidgets.QListWidget()
        self.sug_list.setWordWrap(True)
        sl.addWidget(self.sug_list, 3)
        cov_row = QtWidgets.QHBoxLayout()
        cov_row.addWidget(QtWidgets.QLabel('Already set'), 1)
        self.restore_btn = QtWidgets.QPushButton('Show skipped suggestions again')
        cov_row.addWidget(self.restore_btn)
        sl.addLayout(cov_row)
        self.cov_list = QtWidgets.QListWidget()
        sl.addWidget(self.cov_list, 2)
        self.tabs.addTab(sug, 'Suggestions')

        # the selected part
        part = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(part)
        self.part_lbl = QtWidgets.QLabel('Select a footprint in KiCad.')
        self.part_lbl.setWordWrap(True)
        pl.addWidget(self.part_lbl)
        role_row = QtWidgets.QHBoxLayout()
        role_row.addWidget(QtWidgets.QLabel('Interpret this part as'))
        self.role_box = QtWidgets.QComboBox()
        for label, value in ROLE_CHOICES:
            self.role_box.addItem(label, value)
        self.role_box.setToolTip('Explicit component role overrides library-name heuristics. It does not replace geometric or mechanical verification.')
        role_row.addWidget(self.role_box, 1)
        pl.addLayout(role_row)
        box = QtWidgets.QGroupBox('Where the case meets it')
        bl = QtWidgets.QGridLayout(box)
        self.r_cover = QtWidgets.QRadioButton('Cover it')
        self.r_open = QtWidgets.QRadioButton('An opening in the')
        self.wall_box = QtWidgets.QComboBox()
        self.wall_box.addItems(WALLS)
        self.shaped = QtWidgets.QCheckBox('shaped to the part')
        self.r_window = QtWidgets.QRadioButton('A window over it (a screen)')
        self.r_pocket = QtWidgets.QRadioButton('An air pocket over it (an antenna)')
        bl.addWidget(self.r_cover, 0, 0, 1, 3)
        bl.addWidget(self.r_open, 1, 0)
        bl.addWidget(self.wall_box, 1, 1)
        bl.addWidget(QtWidgets.QLabel('wall,'), 1, 2)
        bl.addWidget(self.shaped, 1, 3)
        det = QtWidgets.QHBoxLayout()
        self.size_box = QtWidgets.QComboBox()
        self.size_box.addItems(['sized to the part', 'this size:'])
        self.size_w, self.size_h = QtWidgets.QDoubleSpinBox(), QtWidgets.QDoubleSpinBox()
        for sp, suf in ((self.size_w, ' mm wide'), (self.size_h, ' mm high')):
            sp.setRange(0.5, 200)
            sp.setDecimals(2)
            sp.setSuffix(suf)
        self.model_part = QtWidgets.QComboBox()
        self.model_part.setToolTip('cut for one file of the part\'s 3D model only (a module with several)')
        det.addWidget(self.size_box)
        det.addWidget(self.size_w)
        det.addWidget(self.size_h)
        det.addWidget(QtWidgets.QLabel('for'))
        det.addWidget(self.model_part, 1)
        bl.addLayout(det, 2, 1, 1, 3)
        bl.addWidget(self.r_window, 3, 0, 1, 3)
        bl.addWidget(self.r_pocket, 4, 0, 1, 3)
        pl.addWidget(box)
        flap = QtWidgets.QHBoxLayout()
        self.reach = QtWidgets.QCheckBox('Reach it from outside (an open hole over it; jumpers have one unless turned off)')
        pl.addWidget(self.reach)

        access_box = QtWidgets.QGroupBox('External connector cable access')
        access_grid = QtWidgets.QGridLayout(access_box)
        self.access_intent_box = QtWidgets.QComboBox()
        self.access_intent_box.addItem('Automatic / not specified', '')
        self.access_intent_box.addItem('Accessible from outside', 'external')
        self.access_intent_box.addItem('Internal only', 'internal')
        self.cable_profile_box = QtWidgets.QComboBox()
        self.cable_profile_box.addItem('Select a cable profile', '')
        for profile_id, profile in sorted(cradl_rules.CONNECTOR_CABLE_PROFILES.items()):
            self.cable_profile_box.addItem('%s — %s' % (profile['connector_family'], profile_id), profile_id)
        self.cable_profile_box.addItem('Custom cable dimensions', 'custom')
        self.cable_exit_box = QtWidgets.QComboBox()
        self.cable_exit_box.addItems(['left', 'right', 'top', 'bottom'])
        self.cable_exit_box.setToolTip('The direction the cable physically leaves the connector, in KiCad board coordinates.')
        self.cable_diameter_box = QtWidgets.QDoubleSpinBox()
        self.cable_diameter_box.setRange(0.0, 100.0)
        self.cable_diameter_box.setDecimals(2)
        self.cable_diameter_box.setSuffix(' mm OD')
        self.cable_diameter_box.setSpecialValueText('diameter required')
        self.cable_bend_box = QtWidgets.QDoubleSpinBox()
        self.cable_bend_box.setRange(0.0, 500.0)
        self.cable_bend_box.setDecimals(2)
        self.cable_bend_box.setSuffix(' mm minimum bend radius')
        self.cable_bend_box.setSpecialValueText('bend radius required')
        self.cable_clearance_box = QtWidgets.QDoubleSpinBox()
        self.cable_clearance_box.setRange(0.0, 5.0)
        self.cable_clearance_box.setDecimals(2)
        self.cable_clearance_box.setSuffix(' mm radial clearance')
        self.mating_model_box = QtWidgets.QLineEdit()
        self.mating_model_box.setPlaceholderText('relative or absolute STEP path; local X=0 mating plane, +X outward')
        self.mating_model_box.setToolTip('Optional physical plug STEP envelope. Its mating datum must be local X=0, the plug extends in +X, and the mating-plane centre is Y=Z=0. Relative paths are resolved from the board folder.')
        self.mating_roll_box = QtWidgets.QDoubleSpinBox()
        self.mating_roll_box.setRange(-360.0, 360.0)
        self.mating_roll_box.setDecimals(1)
        self.mating_roll_box.setSuffix(' deg roll around port axis')
        self.cable_profile_box.currentIndexChanged.connect(lambda _=0: self.update_cable_profile_controls())
        access_grid.addWidget(QtWidgets.QLabel('Exterior access'), 0, 0)
        access_grid.addWidget(self.access_intent_box, 0, 1, 1, 2)
        access_grid.addWidget(QtWidgets.QLabel('Cable profile'), 1, 0)
        access_grid.addWidget(self.cable_profile_box, 1, 1, 1, 2)
        access_grid.addWidget(QtWidgets.QLabel('Cable exits connector toward'), 2, 0)
        access_grid.addWidget(self.cable_exit_box, 2, 1)
        access_grid.addWidget(self.cable_diameter_box, 2, 2)
        access_grid.addWidget(self.cable_bend_box, 3, 2)
        access_grid.addWidget(self.cable_clearance_box, 3, 1)
        access_grid.addWidget(QtWidgets.QLabel('Physical plug envelope (optional STEP)'), 4, 0)
        access_grid.addWidget(self.mating_model_box, 4, 1, 1, 2)
        access_grid.addWidget(QtWidgets.QLabel('Plug model orientation'), 5, 0)
        access_grid.addWidget(self.mating_roll_box, 5, 1, 1, 2)
        pl.addWidget(access_box)
        self.press = QtWidgets.QCheckBox('Press it through the case (a flap over it), its free end')
        self.flap_dir = QtWidgets.QComboBox()
        self.flap_wr, self.flap_wf = QtWidgets.QDoubleSpinBox(), QtWidgets.QDoubleSpinBox()
        for sp, suf in ((self.flap_wr, ' mm at the hinge'), (self.flap_wf, ' mm at the free end')):
            sp.setRange(1.0, 20)
            sp.setDecimals(2)
            sp.setSuffix(suf)
        flap.addWidget(self.press)
        flap.addWidget(self.flap_dir)
        flap.addWidget(self.flap_wr)
        flap.addWidget(self.flap_wf)
        flap.addStretch(1)
        pl.addLayout(flap)
        fit_row = QtWidgets.QHBoxLayout()
        fit_row.addWidget(QtWidgets.QLabel('Fit'))
        self.fit = QtWidgets.QComboBox()
        self.fit.addItems([f[0] for f in FITS])
        fit_row.addWidget(self.fit)
        self.tol = []
        for a in 'xyz':
            sp = QtWidgets.QDoubleSpinBox()
            sp.setRange(0, 5)
            sp.setDecimals(2)
            sp.setSingleStep(0.1)
            sp.setPrefix('%s +' % a)
            sp.setSuffix(' mm')
            fit_row.addWidget(sp)
            self.tol.append(sp)
        fit_row.addStretch(1)
        pl.addLayout(fit_row)
        self.part_apply = QtWidgets.QPushButton('Apply')
        pl.addWidget(self.part_apply)
        pl.addStretch(1)
        self.part_widgets = [self.role_box, box, self.reach, access_box, self.access_intent_box, self.cable_profile_box, self.cable_exit_box, self.cable_diameter_box, self.cable_bend_box, self.cable_clearance_box, self.mating_model_box, self.mating_roll_box, self.press, self.flap_dir, self.flap_wr, self.flap_wf, self.fit, self.part_apply] + self.tol
        self.fit.currentIndexChanged.connect(lambda i: [sp.setVisible(i == len(FITS) - 1) for sp in self.tol])
        self.size_box.currentIndexChanged.connect(lambda i: [sp.setEnabled(i == 1) for sp in (self.size_w, self.size_h)])
        self.tabs.addTab(part, 'Selected part')

        # build
        bld = QtWidgets.QWidget()
        bdl = QtWidgets.QVBoxLayout(bld)
        bar = QtWidgets.QHBoxLayout()
        self.new_cfg = QtWidgets.QPushButton('Start a config')
        self.build = QtWidgets.QPushButton('Build the case')
        self.view = QtWidgets.QComboBox()
        self.view.addItems(['front', 'back', 'exploded'])
        self.render = QtWidgets.QPushButton('Render')
        self.cancel = QtWidgets.QPushButton('Cancel')
        self.open_out = QtWidgets.QPushButton('Open the output folder')
        for w_ in (self.new_cfg, self.build, self.view, self.render, self.cancel, self.open_out):
            bar.addWidget(w_)
        bar.addStretch(1)
        bdl.addLayout(bar)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.pic = QtWidgets.QLabel('no render yet')
        self.pic.setAlignment(QtCore.Qt.AlignCenter)
        self.pic.setMinimumWidth(420)
        split.addWidget(self.log)
        split.addWidget(self.pic)
        split.setSizes([500, 600])
        bdl.addWidget(split, 1)
        self.build_page = bld
        self.tabs.addTab(bld, 'Build')
        self.loads_tab = cradl_tabs.LoadsTab(self)
        self.tabs.addTab(self.loads_tab.page, 'Loads')
        self.strength_tab = cradl_tabs.StrengthTab(self)
        self.tabs.addTab(self.strength_tab.page, 'Strength')
        self.print_tab = cradl_tabs.PrintTab(self)
        self.tabs.addTab(self.print_tab.page, 'Print')
        order = [(sug, 'Suggestions'), (part, 'Selected part'), (self.case_tab.page, 'Case'), (self.loads_tab.page, 'Loads'),
                 (bld, 'Build'), (self.strength_tab.page, 'Strength'), (self.print_tab.page, 'Print')]
        while self.tabs.count():
            self.tabs.removeTab(0)
        for page, name in order:
            self.tabs.addTab(page, name)
        self.status = QtWidgets.QStatusBar()
        win.setStatusBar(self.status)

        self.proc = QtCore.QProcess(win)
        self.pstate = {'buf': b'', 'after': None, 'png': None}
        self.proc.readyReadStandardOutput.connect(self.on_output)
        self.proc.readyReadStandardError.connect(
            lambda: self.say(bytes(self.proc.readAllStandardError()).decode('utf-8', 'replace').rstrip()))
        self.proc.finished.connect(self.on_finished)
        self.accept_all.clicked.connect(self.do_accept_all)
        self.settings_btn.clicked.connect(lambda: self.ct.SettingsDialog(self).exec())
        self.restore_btn.clicked.connect(self.do_restore)
        self.plan_btn.toggled.connect(self.do_plan)
        self.part_apply.clicked.connect(self.do_part_apply)
        self.new_cfg.clicked.connect(self.do_new_cfg)
        self.build.clicked.connect(self.do_build)
        self.render.clicked.connect(self.do_render)
        self.cancel.clicked.connect(self.do_cancel)
        self.open_out.clicked.connect(lambda: self.QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(self.out_dir)))
        win.resizeEvent = lambda e: (QtWidgets.QMainWindow.resizeEvent(win, e), self.fit_pic())
        layers = self.bridge.user_layers() if self.bridge else []
        self.plan_layer.addItems(layers or ['(open in KiCad)'])
        want = self.config().get('preview_layer')
        if want in layers:
            self.plan_layer.setCurrentText(want)
        elif layers:
            self.plan_layer.setCurrentText(layers[-1])          # the last user layer: the least likely in use
        if self.bridge and self.bridge.live:
            self.timer = QtCore.QTimer(win)
            self.timer.timeout.connect(self.poll_selection)
            self.timer.start(800)

    # ---------------------------------------------------------------- state
    def config(self):
        return cradl_bridge.config_load(self.cfg_path)

    def save_config(self, cfg):
        cradl_bridge.config_save(self.cfg_path, cfg)

    def ensure_config(self):
        cfg = self.config()
        if not cfg:
            cfg = dict(STARTER)
            self.save_config(cfg)
            self.say('wrote a starter config: %s' % self.cfg_path)
        return cfg

    def say(self, text):
        self.log.appendPlainText(text)

    def note(self, text):
        self.status.showMessage(text, 10000)

    def reload(self):
        """the live board read again, the suggestions and the part redone, the plan redrawn if shown"""
        if not self.bridge:
            self.refresh_buttons()
            return
        try:
            self.board = self.ck.read_board_text(self.bridge.text(), self.board_path)
        except SystemExit as ex:
            self.board = None
            self.note(str(ex))
        cfg = self.config()
        self.res = self.cs.suggest(self.board, cfg) if self.board else {'suggestions': [], 'covered': []}
        skipped = set(cfg.get('_skip', []))
        self.fill_suggestions([s for s in self.res['suggestions'] if s['id'] not in skipped], skipped)
        self.show_part(self.part_ref)
        if self.plan_btn.isChecked():
            self.draw_plan()
        for t in ('case_tab', 'loads_tab', 'strength_tab', 'print_tab'):
            if hasattr(self, t):
                getattr(self, t).load()
        self.refresh_buttons()

    def refresh_buttons(self):
        QtCore = self.Qt
        have_cfg = bool(self.cfg_path) and os.path.isfile(self.cfg_path)
        self.cfg_lbl.setText(self.cfg_path + ('' if have_cfg else '  (none yet: accepting a suggestion starts one)')
                             if self.cfg_path else '-')
        busy = self.proc.state() != QtCore.QProcess.NotRunning
        ok = bool(self.board_path and self.home)
        self.new_cfg.setEnabled(ok and not have_cfg and not busy)
        self.build.setEnabled(ok and have_cfg and not busy)
        have_case = bool(self.out_dir) and os.path.isfile(os.path.join(self.out_dir, 'report.json'))
        self.render.setEnabled(ok and have_case and not busy)
        self.cancel.setEnabled(busy)
        self.open_out.setEnabled(bool(self.out_dir) and os.path.isdir(self.out_dir))
        live = bool(self.bridge and self.bridge.live)
        self.plan_btn.setEnabled(live and self.board is not None)
        self.accept_all.setEnabled(live and any(not s.get('review_required', True) for s in self.shown))
        self.accept_all.setToolTip('Bulk acceptance only applies to suggestions that do not require review.')

    # ---------------------------------------------------------------- suggestions
    def fill_suggestions(self, items, skipped):
        QtWidgets = self.W
        self.sug_list.clear()
        self.cov_list.clear()
        self.shown = items
        live = bool(self.bridge and self.bridge.live)
        for s in items:
            w = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(w)
            classification_confidence = s.get('classification_confidence', s.get('confidence', 'unrated'))
            geometry_confidence = s.get('geometry_confidence', 'unrated')
            review = s.get('review_required', True)
            decision = 'REVIEW REQUIRED' if review else 'verified for bulk acceptance'
            rule_id = s.get('rule', 'unregistered rule')
            evidence = '; '.join(s.get('evidence', []))
            detail = '<br><small>Classification: %s · geometry: %s · %s · rule %s</small>' % (
                classification_confidence, geometry_confidence, decision, rule_id)
            if evidence:
                detail += '<br><small>Evidence: %s</small>' % evidence
            if review and s.get('review_reason'):
                detail += '<br><small>Review: %s</small>' % s['review_reason']
            txt = QtWidgets.QLabel('<b>%s</b><br><small>%s</small>%s' % (s['title'], s['why'], detail))
            txt.setWordWrap(True)
            h.addWidget(txt, 1)
            show = QtWidgets.QPushButton('Show')
            pending_cable_route = s.get('kind') == 'cable_route'
            acc = QtWidgets.QPushButton('CAD route pending' if pending_cable_route else
                                        'Review & accept' if review else 'Accept')
            if pending_cable_route:
                acc.setToolTip('The centerline is a review-only candidate. FreeCAD swept-solid routing and the case slot cut are not implemented yet.')
            elif review:
                acc.setToolTip(s.get('review_reason', 'This heuristic needs human review.'))

            skip = QtWidgets.QPushButton('Skip')
            show.setEnabled(live)
            acc.setEnabled((live or 'config' in s['change']) and not pending_cable_route)
            show.clicked.connect(lambda _=False, r=s['ref']: self.bridge.select(r))
            acc.clicked.connect(lambda _=False, s_=s: self.accept(s_))
            skip.clicked.connect(lambda _=False, s_=s: self.skip(s_['id']))
            for b in (show, acc, skip):
                h.addWidget(b)
            it = QtWidgets.QListWidgetItem()
            it.setSizeHint(w.sizeHint())
            it.setData(self.Qt.Qt.UserRole, s['id'])
            self.sug_list.addItem(it)
            self.sug_list.setItemWidget(it, w)
        n = len(items)
        self.sug_head.setText('Nothing to add: every part CRADL recognises is covered.' if not n else
                              '%d suggestion%s for this board.' % (n, '' if n == 1 else 's'))
        for c in self.res['covered']:
            self.cov_list.addItem('%s%s: %s' % (c['kind'], (' ' + c['ref']) if c['ref'] else '', c['what']))
        for sid in sorted(skipped):
            self.cov_list.addItem('skipped: %s' % sid)
        self.restore_btn.setEnabled(bool(skipped))

    def apply_change(self, s):
        ch = s['change']
        if 'field' in ch:
            f = ch['field']
            self.bridge.set_field(f['ref'], f['name'], f['value'])
        if 'zone' in ch:
            z = ch['zone']
            self.bridge.add_rule_area(z['name'], z['layer'], z['box'])
        if 'config' in ch:
            self.save_config(self.cs.apply_config(self.ensure_config(), s))

    def accept(self, s):
        try:
            self.apply_change(s)
            self.note('accepted: %s' % s['title'])
        except (cradl_bridge.NotInKiCad, ValueError) as ex:
            self.note(str(ex))
        self.reload()

    def do_accept_all(self):
        eligible = [s for s in self.shown if not s.get('review_required', True)]
        for s in eligible:
            try:
                self.apply_change(s)
            except cradl_bridge.NotInKiCad as ex:
                self.note(str(ex))
                break
        self.reload()

    def do_restore(self):
        cfg = self.config()
        if cfg.pop('_skip', None) is not None:
            self.save_config(cfg)
        self.reload()

    def skip(self, sid):
        cfg = self.ensure_config()
        cfg['_skip'] = sorted(set(cfg.get('_skip', [])) | {sid})
        self.save_config(cfg)
        self.reload()

    # ---------------------------------------------------------------- the selected part
    def update_cable_profile_controls(self):
        profile_id = self.cable_profile_box.currentData()
        custom = profile_id == 'custom'
        self.cable_diameter_box.setEnabled(custom)
        self.cable_bend_box.setEnabled(custom)
        # Known profiles show their sourced dimensions read-only; custom profiles expose
        # editable values. This prevents a selected profile from looking like an unknown 0 mm cable.
        profile = cradl_rules.CONNECTOR_CABLE_PROFILES.get(profile_id)
        if profile and not custom:
            self.cable_diameter_box.setValue(float(profile['cable_diameter_mm']))
            self.cable_bend_box.setValue(float(profile['minimum_bend_radius_mm']))

    def poll_selection(self):
        try:
            refs = self.bridge.selection()
        except Exception:
            return
        ref = refs[0] if len(refs) == 1 else None
        if ref != self.part_ref:
            self.part_ref = ref
            self.show_part(ref)

    def part_state(self, ref):
        """what the case does at this footprint now"""
        fp = next((f for f in self.board['footprints'] if f['ref'] == ref), None) if self.board else None
        if fp is None:
            return None
        cfg = self.config()
        op = fp['fields'].get('CRADL_OPENING')
        windows = [z for z in self.board['windows'] if z['name'] == 'CRADL window (%s)' % ref]
        pockets = [z for z in self.board['pockets'] if z['name'].startswith('CRADL pocket (%s' % ref)]
        mode = 'opening' if op else 'window' if windows else 'pocket' if pockets else 'cover'
        gaps = self.cs.edge_gaps(fp['courtyard'], self.board['board']['outline'])
        wall = op.split()[0] if op else min(gaps, key=gaps.get)
        flaps = [i for i, b in enumerate(cfg.get('buttons', [])) if self.cs.inside(b['at'], fp['courtyard'], 1.0)]
        tol = fp['fields'].get('CRADL_TOLERANCE')
        size, part = None, None
        for w_ in (op or '').split()[1:]:
            if w_.startswith(':'):
                part = w_[1:]
            elif 'x' in w_ and not w_.startswith('shape'):
                size = [float(v) for v in w_.split('x')]
        return {'fp': fp, 'mode': mode, 'opening': op, 'wall': wall, 'shaped': bool(op and 'shape' in op),
                'size': size, 'part': part,
                'window': windows[0]['name'] if windows else None, 'pocket': pockets[0]['name'] if pockets else None,
                'flaps': flaps, 'flap': cfg['buttons'][flaps[0]] if flaps else None, 'tolerance': tol,
                'role': fp.get('role', ''), 'reach': (fp.get('access') != 'none') if fp.get('jumper') else bool(fp.get('access'))}

    def show_part(self, ref):
        st = self.part_state(ref) if ref else None
        for w in self.part_widgets:
            w.setEnabled(st is not None)
        if st is None:
            self.part_lbl.setText('Select one footprint in KiCad to choose what the case does there.')
            return
        fp = st['fp']
        self.part_lbl.setText('<b>%s</b> (%s), on the %s' % (ref, fp.get('value') or fp.get('lib', ''), fp['side']))
        role = st['role']
        role_index = next((i for i in range(self.role_box.count()) if self.role_box.itemData(i) == role), -1)
        if role_index < 0 and role:
            self.role_box.addItem('Unrecognized role: %s (select a valid role to replace)' % role, role)
            role_index = self.role_box.count() - 1
        self.role_box.setCurrentIndex(max(0, role_index))
        {'cover': self.r_cover, 'opening': self.r_open, 'window': self.r_window, 'pocket': self.r_pocket}[st['mode']].setChecked(True)
        self.wall_box.setCurrentText(st['wall'])
        self.shaped.setChecked(st['shaped'])
        self.size_box.setCurrentIndex(1 if st['size'] else 0)
        cy = fp['courtyard']
        w0, h0 = st['size'] if st['size'] else (round(cy[2] - cy[0], 2), 3.0)
        self.size_w.setValue(w0)
        self.size_h.setValue(h0)
        for sp in (self.size_w, self.size_h):
            sp.setEnabled(bool(st['size']))
        self.model_part.clear()
        self.model_part.addItem('the whole part')
        self.model_part.addItems(fp.get('models', []))
        if st['part']:
            i = next((k for k in range(1, self.model_part.count()) if st['part'] in self.model_part.itemText(k)), -1)
            if i < 0:
                self.model_part.addItem(st['part'])
                i = self.model_part.count() - 1
            self.model_part.setCurrentIndex(i)
            self._part_text = st['part']
        else:
            self._part_text = None
        self.reach.setChecked(st['reach'])
        fields = fp.get('fields', {})
        intent = fields.get('CRADL_ACCESS_INTENT', '')
        intent_index = self.access_intent_box.findData(intent)
        self.access_intent_box.setCurrentIndex(max(0, intent_index))
        profile_id = fields.get('CRADL_CABLE_PROFILE', '')
        profile_index = self.cable_profile_box.findData(profile_id)
        if profile_id and profile_index < 0:
            self.cable_profile_box.addItem('Unknown profile: %s' % profile_id, profile_id)
            profile_index = self.cable_profile_box.count() - 1
        self.cable_profile_box.setCurrentIndex(max(0, profile_index))
        exit_direction = fields.get('CRADL_CABLE_EXIT', 'right')
        exit_index = self.cable_exit_box.findText(exit_direction)
        self.cable_exit_box.setCurrentIndex(max(0, exit_index))
        for widget, key, default in (
                (self.cable_diameter_box, 'CRADL_CABLE_DIAMETER', 0.0),
                (self.cable_bend_box, 'CRADL_CABLE_BEND_RADIUS', 0.0),
                (self.cable_clearance_box, 'CRADL_CABLE_CLEARANCE',
                 cradl_rules.DESIGN_DEFAULTS['cable_access.v1']['radial_clearance_mm'])):
            try:
                widget.setValue(float(fields.get(key, default) or 0.0))
            except (TypeError, ValueError):
                widget.setValue(0.0)
        self.update_cable_profile_controls()
        self.mating_model_box.setText(fields.get('CRADL_MATING_MODEL', ''))
        try:
            self.mating_roll_box.setValue(float(fields.get('CRADL_MATING_ROLL', 0.0) or 0.0))
        except (TypeError, ValueError):
            self.mating_roll_box.setValue(0.0)
        def connector_number(name, default=0.0):
            try:
                return float(fields.get(name, default) or default)
            except (TypeError, ValueError):
                return float(default)

        self._connector_access_snapshot = {
            'intent': fields.get('CRADL_ACCESS_INTENT', ''),
            'profile': fields.get('CRADL_CABLE_PROFILE', ''),
            'exit': fields.get('CRADL_CABLE_EXIT', 'right'),
            'diameter': connector_number('CRADL_CABLE_DIAMETER'),
            'bend': connector_number('CRADL_CABLE_BEND_RADIUS'),
            'clearance': connector_number(
                'CRADL_CABLE_CLEARANCE',
                cradl_rules.DESIGN_DEFAULTS['cable_access.v1']['radial_clearance_mm']),
            'mating_model': fields.get('CRADL_MATING_MODEL', ''),
            'mating_roll': connector_number('CRADL_MATING_ROLL'),
        }
        self.press.setChecked(bool(st['flaps']))
        self.flap_dir.clear()
        if st['flap']:
            self.flap_dir.addItem('as it is now')
        elif any(s_['id'] == 'button:%s' % ref for s_ in self.res['suggestions']):
            self.flap_dir.addItem('as suggested')
        self.flap_dir.addItems([d[0] for d in DIRECTIONS])
        wr, wf = (st['flap'] or {}).get('width', self.sc.TABLES['buttons'][3]['width'])
        self.flap_wr.setValue(wr)
        self.flap_wf.setValue(wf)
        names = [f[1] for f in FITS[:-1]]
        tol = st['tolerance']
        if tol in names:
            self.fit.setCurrentIndex(names.index(tol))
            vals = [0.0, 0.0, 0.0]
        else:
            self.fit.setCurrentIndex(len(FITS) - 1)
            vals = self.ck.parse_tolerance(tol)
        for sp, v in zip(self.tol, vals):
            sp.setValue(v)
            sp.setVisible(self.fit.currentIndex() == len(FITS) - 1)

    def do_part_apply(self):
        ref = self.part_ref
        st = self.part_state(ref)
        if st is None:
            return
        fp = st['fp']
        try:
            role = self.role_box.currentData()
            if role != st['role']:
                self.bridge.set_field(ref, 'CRADL_ROLE', role or None)
            want = ('opening' if self.r_open.isChecked() else 'window' if self.r_window.isChecked()
                    else 'pocket' if self.r_pocket.isChecked() else 'cover')
            if want == 'opening':
                k = self.model_part.currentIndex()
                part = None if k <= 0 else (self._part_text if self._part_text and self._part_text in
                                            self.model_part.currentText() else self.model_part.currentText())
                size = [round(self.size_w.value(), 2), round(self.size_h.value(), 2)] if self.size_box.currentIndex() == 1 else None
                val = opening_spec(self.wall_box.currentText(), self.shaped.isChecked(), size, part)
                if val != st['opening']:
                    self.bridge.set_field(ref, 'CRADL_OPENING', val)
            elif st['opening']:
                self.bridge.set_field(ref, 'CRADL_OPENING', None)
            layer = 'B.Cu' if fp['side'] == 'back' else 'F.Cu'
            if want == 'window' and not st['window']:
                self.bridge.add_rule_area('CRADL window (%s)' % ref, layer, fp['courtyard'])
            elif want != 'window' and st['window']:
                self.bridge.remove_rule_area(st['window'])
            if want == 'pocket' and not st['pocket']:
                self.bridge.add_rule_area('CRADL pocket (%s)' % ref, layer, fp['courtyard'])
            elif want != 'pocket' and st['pocket']:
                self.bridge.remove_rule_area(st['pocket'])
            i = self.fit.currentIndex()
            tol = FITS[i][1] if i < len(FITS) - 1 else tolerance_text(*[round(sp.value(), 2) for sp in self.tol])
            if tol != st['tolerance']:
                self.bridge.set_field(ref, 'CRADL_TOLERANCE', tol)
            if self.reach.isChecked() != st['reach']:      # jumper/service access remains separate from connector cable routing
                self.bridge.set_field(ref, 'CRADL_ACCESS', ('none' if not self.reach.isChecked() else None) if fp.get('jumper')
                                      else ('open' if self.reach.isChecked() else None))

            def set_connector_field(name, value):
                value = None if value is None or value == '' else str(value)
                old_value = fp.get('fields', {}).get(name)
                if old_value != value:
                    self.bridge.set_field(ref, name, value)

            snapshot = getattr(self, '_connector_access_snapshot', {})
            access_intent = self.access_intent_box.currentData()
            intent_changed = access_intent != snapshot.get('intent', '')
            if intent_changed:
                set_connector_field('CRADL_ACCESS_INTENT', access_intent)
            profile_id = self.cable_profile_box.currentData()
            exit_direction = self.cable_exit_box.currentText()
            if access_intent == 'external':
                # Only write connector-access fields whose controls actually changed. Editing
                # a window, pocket or flap must not create unrelated KiCad undo operations.
                if intent_changed or exit_direction != snapshot.get('exit', 'right'):
                    set_connector_field('CRADL_CABLE_EXIT', exit_direction)
                profile_changed = profile_id != snapshot.get('profile', '')
                if profile_changed:
                    if profile_id == 'custom':
                        set_connector_field('CRADL_CABLE_PROFILE', 'custom')
                    else:
                        set_connector_field('CRADL_CABLE_PROFILE', profile_id or None)
                if profile_changed and profile_id != 'custom':
                    set_connector_field('CRADL_CABLE_DIAMETER', None)
                    set_connector_field('CRADL_CABLE_BEND_RADIUS', None)
                if profile_id == 'custom':
                    diameter = self.cable_diameter_box.value()
                    bend_radius = self.cable_bend_box.value()
                    if diameter <= 0 or bend_radius <= 0:
                        raise ValueError('Custom cable routing requires a positive outside diameter and minimum bend radius.')
                    if abs(diameter - snapshot.get('diameter', 0.0)) > 1e-6:
                        set_connector_field('CRADL_CABLE_DIAMETER', round(diameter, 3))
                    if abs(bend_radius - snapshot.get('bend', 0.0)) > 1e-6:
                        set_connector_field('CRADL_CABLE_BEND_RADIUS', round(bend_radius, 3))
                clearance = self.cable_clearance_box.value()
                if (abs(clearance - snapshot.get('clearance', clearance)) > 1e-6
                        or (intent_changed and profile_id)):
                    set_connector_field('CRADL_CABLE_CLEARANCE', round(clearance, 3))
                plug_model = self.mating_model_box.text().strip()
                if plug_model != snapshot.get('mating_model', ''):
                    set_connector_field('CRADL_MATING_MODEL', plug_model)
                roll = round(self.mating_roll_box.value(), 1)
                if plug_model and (plug_model != snapshot.get('mating_model', '')
                                   or abs(roll - snapshot.get('mating_roll', 0.0)) > 1e-6):
                    set_connector_field('CRADL_MATING_ROLL', roll)
                elif not plug_model and snapshot.get('mating_model', ''):
                    set_connector_field('CRADL_MATING_ROLL', None)
            self.apply_flap(st, fp, ref)
            self.note('%s: applied' % ref)
        except (cradl_bridge.NotInKiCad, ValueError) as ex:
            self.note(str(ex))
        self.reload()

    def apply_flap(self, st, fp, ref):
        """the flap over this part as the panel has it: added, changed (direction, widths) or removed"""
        want = self.press.isChecked()
        if not want and not st['flaps']:
            return
        cfg = self.ensure_config()
        buttons = list(cfg.get('buttons', []))
        if not want:
            cfg['buttons'] = [b for k, b in enumerate(buttons) if k not in st['flaps']]
            self.save_config(cfg)
            return
        if st['flaps']:
            entry = dict(buttons[st['flaps'][0]])
        else:
            entry = next((s['change']['config']['buttons'] for s in self.res['suggestions']
                          if s['id'] == 'button:%s' % ref), None)
            entry = dict(entry) if entry else {'piece': fp['side'], 'at': list(fp['pos']), 'name': ref,
                                               'free_toward': self.cs.toward_middle(fp['pos'], self.board['board']['outline'])}
        choice = self.flap_dir.currentText()
        d = dict(DIRECTIONS).get(choice, 'keep')
        if choice in dict(DIRECTIONS):
            p = entry['at']
            entry['free_toward'] = (self.cs.toward_middle(p, self.board['board']['outline']) if d is None else
                                    [round(p[0] + 9.0 * d[0], 3), round(p[1] + 9.0 * d[1], 3)])
        width = [round(self.flap_wr.value(), 2), round(self.flap_wf.value(), 2)]
        if width != self.sc.TABLES['buttons'][3]['width'] or 'width' in entry:
            entry['width'] = width
        if st['flaps']:
            buttons[st['flaps'][0]] = entry
        else:
            buttons.append(entry)
        if buttons != cfg.get('buttons', []):
            cfg['buttons'] = buttons
            self.save_config(cfg)

    # ---------------------------------------------------------------- the plan on the board
    def ids_file(self):
        return os.path.join(self.out_dir, 'preview-ids.json')

    def erase_plan(self):
        ids = self.preview_ids
        if not ids and os.path.exists(self.ids_file()):          # left by an earlier window
            ids = json.load(open(self.ids_file()))
        if ids:
            try:
                self.bridge.erase(ids)
            except Exception as ex:
                self.note('could not remove the old plan: %s' % ex)
        self.preview_ids = []
        if os.path.exists(self.ids_file()):
            os.remove(self.ids_file())

    def draw_plan(self):
        self.erase_plan()
        rep = os.path.join(self.out_dir, 'report.json')
        report = json.load(open(rep)) if os.path.exists(rep) else None
        shapes = self.cp.plan(self.board, self.config(), report)
        layer = self.plan_layer.currentText()
        self.preview_ids = self.bridge.draw(shapes, layer)
        os.makedirs(self.out_dir, exist_ok=True)
        json.dump(self.preview_ids, open(self.ids_file(), 'w'))
        cfg = self.config()
        if cfg and cfg.get('preview_layer') != layer:
            cfg['preview_layer'] = layer
            self.save_config(cfg)
        self.note('the plan is on %s: %d shapes' % (layer, len(shapes)))

    def do_plan(self, on):
        try:
            if on:
                self.draw_plan()
                self.plan_btn.setText('Hide the plan')
            else:
                self.erase_plan()
                self.plan_btn.setText('Show the plan on the board')
        except cradl_bridge.NotInKiCad as ex:
            self.note(str(ex))

    # ---------------------------------------------------------------- build and render
    def on_output(self):
        self.pstate['buf'] += bytes(self.proc.readAllStandardOutput())
        *lines, self.pstate['buf'] = self.pstate['buf'].split(b'\n')
        for raw in lines:
            line = raw.decode('utf-8', 'replace').strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                self.say(line)
                continue
            kind = ev.get('event')
            if kind == 'step':
                self.say('== %s' % ev.get('name'))
                self.status.showMessage(ev.get('name', ''))
            elif kind == 'log':
                self.say(ev.get('line', ''))
            elif kind == 'done' and ev.get('code'):
                self.say('== %s failed (%s)' % (ev.get('name'), ev.get('code')))
            elif kind == 'tools':
                found = {k: v for k, v in ev.items() if k != 'event'}
                self.tools_lbl.setText('   '.join('%s: %s' % (k, (' '.join(v) if isinstance(v, list) else v) or 'not found')
                                                  for k, v in found.items()))

    def on_finished(self, code, _status):
        self.on_output()
        self.status.showMessage('finished (%s)' % code if code else 'done', 8000)
        after, self.pstate['after'] = self.pstate['after'], None
        if after:
            after(code)
        self.refresh_buttons()

    def start(self, args, after=None):
        """a `cradl` command, its progress in the log"""
        self.run_program(sys.executable, ['-u', os.path.join(self.home, 'cradl'), '--json'] + args, after)

    def run_program(self, program, args, after=None):
        if self.proc.state() != self.Qt.QProcess.NotRunning:
            self.note('busy: wait for the running job, or Cancel it on the Build tab')
            return False
        env = self.Qt.QProcessEnvironment.systemEnvironment()
        for k, v in self.ct.tool_env().items():            # the tools chosen in Settings
            env.insert(k, v)
        if self.kicad_cli and not env.contains('CRADL_KICAD_CLI'):
            env.insert('CRADL_KICAD_CLI', self.kicad_cli)      # the running KiCad's own kicad-cli
        self.proc.setProcessEnvironment(env)
        self.pstate['after'] = after
        self.say('$ %s %s' % (os.path.basename(program), ' '.join(args[1:] if args and args[0] == '-u' else args)))
        self.proc.start(program, args)
        self.refresh_buttons()
        return True

    def do_new_cfg(self):
        self.ensure_config()
        self.reload()

    def do_build(self):
        W = self.W
        if self.bridge.live:
            ask = W.QMessageBox.question(self.win, 'CRADL', 'CRADL builds from the saved board file. Save the board in '
                                         'KiCad first?', W.QMessageBox.Save | W.QMessageBox.Ignore | W.QMessageBox.Cancel)
            if ask == W.QMessageBox.Cancel:
                return
            if ask == W.QMessageBox.Save:
                self.bridge.save()
        if self.plan_btn.isChecked():                       # the plan is drawing, not board: off while it builds
            self.plan_btn.setChecked(False)
        self.log.clear()
        self.tabs.setCurrentWidget(self.build_page)
        self.start(['build', self.board_path, self.cfg_path, self.out_dir])

    def do_render(self):
        png = os.path.join(self.out_dir, 'render-%s.png' % self.view.currentText())

        def show(code):
            if code == 0 and os.path.isfile(png):
                self.pstate['png'] = png
                self.fit_pic()
        self.start(['render', self.board_path, self.out_dir, png, '--view', self.view.currentText()], after=show)

    def fit_pic(self):
        if self.pstate['png']:
            pm = self.QtGui.QPixmap(self.pstate['png'])
            self.pic.setPixmap(pm.scaled(self.pic.size(), self.Qt.Qt.KeepAspectRatio, self.Qt.Qt.SmoothTransformation))

    def do_cancel(self):
        if self.proc.state() != self.Qt.QProcess.NotRunning:
            self.proc.kill()
            self.say('== cancelled')


def main(argv, bridge=None):
    from PySide6 import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv[:1])
    home = cradl_home()
    why = None
    if bridge is None:
        if '--board' in argv:
            bridge = cradl_bridge.FileBridge(os.path.abspath(argv[argv.index('--board') + 1]))
        else:
            try:
                bridge = cradl_bridge.KiCadBridge()
            except Exception as ex:                          # not started by KiCad, or no board open
                why = str(ex)
    w = Window(bridge, home, app)
    if not home:
        w.say('CRADL not found beside the plugin: set CRADL_HOME to the folder holding the cradl command')
    if not bridge:
        w.say('No board: %s' % (why or 'open a board in the PCB editor and start CRADL from its toolbar'))
        w.board_lbl.setText('no board: %s' % why if why else 'no board')
    w.win.show()
    if home:
        w.start(['tools'])
    if os.environ.get('CRADL_WINDOW_SELFTEST'):            # tests: report what the window shows, then close
        def report():
            print(json.dumps({'board': w.board_lbl.text(), 'config': w.cfg_lbl.text(), 'tools': w.tools_lbl.text(),
                              'buttons': {b_.text(): b_.isEnabled() for b_ in (w.new_cfg, w.build, w.render, w.cancel, w.open_out)},
                              'suggestions': w.sug_head.text(), 'log': w.log.toPlainText()}), flush=True)
            app.quit()
        QtCore.QTimer.singleShot(int(os.environ['CRADL_WINDOW_SELFTEST']), report)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main(sys.argv))
