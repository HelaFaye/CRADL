#!/usr/bin/env python3
"""cradl_action.py -- CRADL's window in KiCad (doc/PLUGIN.md, step 2: the skeleton).

KiCad starts this from the PCB editor's toolbar (plugin.json), in the plugin's own Python
environment (requirements.txt: kicad-python, PySide6), with KICAD_API_SOCKET and KICAD_API_TOKEN
set; kicad-python's KiCad() connects with them and names the open board. The window runs the
`cradl` command (cradl --json ...) as a subprocess and shows its progress, so a long build never
holds KiCad up, and a failed one costs a run, not the board.

    python3 cradl_action.py [--board BOARD.kicad_pcb]     (outside KiCad, for testing)

What it does now: shows the board, its CRADL config (BOARD.cradl.json beside it; it offers to start
one), the tools `cradl tools` finds; builds the case into OUTDIR (cradl-out beside the board) with a
live log and Cancel; renders it (front, back, exploded) and shows the picture; opens the output
folder. The editing tabs (parts, features, loads) and strength come in the next steps.

CRADL itself is found beside the plugin (the plugin folder inside CRADL's tree, or CRADL_HOME).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))   # through a symlink in KiCad's plugins folder


def cradl_home():
    for cand in (os.environ.get('CRADL_HOME'), os.path.dirname(HERE), HERE):
        if cand and os.path.isfile(os.path.join(cand, 'cradl')):
            return cand
    return None


def board_from_kicad():
    """the open board's file, from KiCad over its IPC API; (None, reason) outside KiCad"""
    try:
        from kipy import KiCad
        kicad = KiCad()
        board = kicad.get_board()
        doc = board.document
        path = os.path.join(doc.project.path, board.name) if getattr(doc, 'project', None) else board.name
        kc = None
        try:
            kc = kicad.get_kicad_binary_path('kicad-cli')
        except Exception:
            pass
        return path, kc, None
    except Exception as ex:                                   # not started by KiCad, or no board open
        return None, None, str(ex)


STARTER = {
    "_note": "a starter CRADL config (the window wrote it): two pieces parted at the board's front, a skin round the "
             "parts, snapped together with a lip and pins, Siraya Tech Blu Clear V2. See CRADL's README for every setting.",
    "splits": [0.0], "clear": 0.25, "edge_clear": 0.3, "wall": 1.8, "back_wall": 1.2, "top_wall": 1.2,
    "material": {"catalog": "materials/resins.json", "name": "Blu"},
    "fasten": "snap", "lip": {"height": 1.5, "clear": 0.1, "thickness": 0.6},
    "peg": {"clear": 0.2, "collar": None, "tip": 0.8, "boss": 5.6}, "snap": {"style": "inside"},
}


def main(argv):
    from PySide6 import QtCore, QtGui, QtWidgets

    board_arg = None
    if '--board' in argv:
        board_arg = os.path.abspath(argv[argv.index('--board') + 1])
    home = cradl_home()
    board, kicad_cli, why = (board_arg, None, None) if board_arg else board_from_kicad()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv[:1])
    win = QtWidgets.QMainWindow()
    win.setWindowTitle('CRADL')
    win.resize(1100, 760)
    central = QtWidgets.QWidget()
    win.setCentralWidget(central)
    lay = QtWidgets.QVBoxLayout(central)

    form = QtWidgets.QFormLayout()
    board_lbl = QtWidgets.QLabel(board or ('no board: %s' % why if why else 'no board'))
    board_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    cfg_path = (os.path.splitext(board)[0] + '.cradl.json') if board else ''
    out_dir = os.path.join(os.path.dirname(board), 'cradl-out') if board else ''
    cfg_lbl = QtWidgets.QLabel()
    tools_lbl = QtWidgets.QLabel('looking...')
    form.addRow('Board', board_lbl)
    form.addRow('Config', cfg_lbl)
    form.addRow('Output', QtWidgets.QLabel(out_dir or '-'))
    form.addRow('Tools', tools_lbl)
    lay.addLayout(form)

    bar = QtWidgets.QHBoxLayout()
    new_cfg = QtWidgets.QPushButton('Start a config')
    build = QtWidgets.QPushButton('Build the case')
    view = QtWidgets.QComboBox()
    view.addItems(['front', 'back', 'exploded'])
    render = QtWidgets.QPushButton('Render')
    cancel = QtWidgets.QPushButton('Cancel')
    open_out = QtWidgets.QPushButton('Open the output folder')
    for w_ in (new_cfg, build, view, render, cancel, open_out):
        bar.addWidget(w_)
    bar.addStretch(1)
    lay.addLayout(bar)

    split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
    log = QtWidgets.QPlainTextEdit()
    log.setReadOnly(True)
    log.setMaximumBlockCount(5000)
    pic = QtWidgets.QLabel('no render yet')
    pic.setAlignment(QtCore.Qt.AlignCenter)
    pic.setMinimumWidth(420)
    split.addWidget(log)
    split.addWidget(pic)
    split.setSizes([500, 600])
    lay.addWidget(split, 1)
    status = QtWidgets.QStatusBar()
    win.setStatusBar(status)

    proc = QtCore.QProcess(win)
    state = {'buf': b'', 'after': None, 'png': None}

    def say(text):
        log.appendPlainText(text)

    def refresh():
        have_cfg = bool(cfg_path) and os.path.isfile(cfg_path)
        cfg_lbl.setText(cfg_path + ('' if have_cfg else '  (none yet)') if cfg_path else '-')
        busy = proc.state() != QtCore.QProcess.NotRunning
        ok = bool(board and home)
        new_cfg.setEnabled(ok and not have_cfg and not busy)
        build.setEnabled(ok and have_cfg and not busy)
        have_case = bool(out_dir) and os.path.isfile(os.path.join(out_dir, 'report.json'))
        render.setEnabled(ok and have_case and not busy)
        view.setEnabled(not busy)
        cancel.setEnabled(busy)
        open_out.setEnabled(bool(out_dir) and os.path.isdir(out_dir))

    def on_output():
        state['buf'] += bytes(proc.readAllStandardOutput())
        *lines, state['buf'] = state['buf'].split(b'\n')
        for raw in lines:
            line = raw.decode('utf-8', 'replace').strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                say(line)
                continue
            kind = ev.get('event')
            if kind == 'step':
                say('== %s' % ev.get('name'))
                status.showMessage(ev.get('name', ''))
            elif kind == 'log':
                say(ev.get('line', ''))
            elif kind == 'done':
                if ev.get('code'):
                    say('== %s failed (%s)' % (ev.get('name'), ev.get('code')))
            elif kind == 'tools':
                found = {k: v for k, v in ev.items() if k != 'event'}
                tools_lbl.setText('   '.join('%s: %s' % (k, (' '.join(v) if isinstance(v, list) else v) or 'not found')
                                             for k, v in found.items()))

    def on_finished(code, _status):
        on_output()
        status.showMessage('finished (%s)' % code if code else 'done', 8000)
        after, state['after'] = state['after'], None
        if after:
            after(code)
        refresh()

    proc.readyReadStandardOutput.connect(on_output)
    proc.readyReadStandardError.connect(lambda: say(bytes(proc.readAllStandardError()).decode('utf-8', 'replace').rstrip()))
    proc.finished.connect(on_finished)

    def start(args, after=None):
        env = QtCore.QProcessEnvironment.systemEnvironment()
        if kicad_cli and not env.contains('CRADL_KICAD_CLI'):
            env.insert('CRADL_KICAD_CLI', kicad_cli)      # the running KiCad's own kicad-cli
        proc.setProcessEnvironment(env)
        state['after'] = after
        proc.start(sys.executable, ['-u', os.path.join(home, 'cradl'), '--json'] + args)
        refresh()

    def do_new_cfg():
        with open(cfg_path, 'w') as fh:
            json.dump(STARTER, fh, indent=1)
            fh.write('\n')
        say('wrote a starter config: %s' % cfg_path)
        refresh()

    def do_build():
        log.clear()
        start(['build', board, cfg_path, out_dir])

    def do_render():
        png = os.path.join(out_dir, 'render-%s.png' % view.currentText())

        def show(code):
            if code == 0 and os.path.isfile(png):
                state['png'] = png
                fit()
        start(['render', board, out_dir, png, '--view', view.currentText()], after=show)

    def fit():
        if state['png']:
            pm = QtGui.QPixmap(state['png'])
            pic.setPixmap(pm.scaled(pic.size(), QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))

    def do_cancel():
        if proc.state() != QtCore.QProcess.NotRunning:
            proc.kill()
            say('== cancelled')

    def do_open():
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(out_dir))

    new_cfg.clicked.connect(do_new_cfg)
    build.clicked.connect(do_build)
    render.clicked.connect(do_render)
    cancel.clicked.connect(do_cancel)
    open_out.clicked.connect(do_open)
    win.resizeEvent = lambda e: (QtWidgets.QMainWindow.resizeEvent(win, e), fit())

    if not home:
        say('CRADL not found beside the plugin: set CRADL_HOME to the folder holding the cradl command')
    if not board:
        say('No board: %s' % (why or 'open a board in the PCB editor and start CRADL from its toolbar'))
    refresh()
    win.show()
    if home:
        start(['tools'])
    if os.environ.get('CRADL_WINDOW_SELFTEST'):            # tests: report what the window shows, then close
        def report():
            print(json.dumps({'board': board_lbl.text(), 'config': cfg_lbl.text(), 'tools': tools_lbl.text(),
                              'buttons': {b_.text(): b_.isEnabled() for b_ in (new_cfg, build, render, cancel, open_out)},
                              'log': log.toPlainText()}), flush=True)
            app.quit()
        QtCore.QTimer.singleShot(int(os.environ['CRADL_WINDOW_SELFTEST']), report)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main(sys.argv))
