#!/usr/bin/env python3
"""test_cradl_live.py -- CRADL's KiCad window against a real KiCad, start to finish, with no one at the
keyboard: KiCad's PCB editor started on an invisible display (Xvfb) with a copy of a board, the window
started as KiCad's toolbar button starts it, and driven as a person would, every change read back
through KiCad's API and undone with KiCad's own undo.

    python3 test/test_cradl_live.py BOARD.kicad_pcb [CRADL.json]
    CRADL_PLUGIN_DIR=INSTALLED/plugins/com_github_helafaye_cradl python3 test/test_cradl_live.py ...
                                                 (the window from an installed package, not the source)

Run it with a Python that has kicad-python and PySide6 (the plugin's environment). It touches nothing
of the user's: the board and config are copied to a temporary folder (the board without its
CRADL_OPENING fields, so there are openings to suggest), KiCad runs with a copy of the user's KiCad
settings (the API server turned on there) and its own temporary folder (its API socket inside it, so
an editor already open elsewhere is not disturbed); nothing is saved, and the editor it started is
stopped at the end. Skips (exit 0) where pcbnew, Xvfb, kicad-python or PySide6 is missing. If KiCad does
not answer, the windows on its screen are listed and a screenshot is kept (CRADL_LIVE_ARTIFACTS, a
folder; CI uploads it): a dialog at KiCad's first start shows there.

Checked: the open board is the copy; a suggested opening accepted is on the board, one undo takes it
off and redo puts it back; the selected part's panel follows a selection made in KiCad, and choosing
a window there removes the opening and adds the rule area, one undo taking the rule area off; the
plan drawn on a user layer and erased again, the board's own drawing on that layer left as it was.
"""
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.environ.get('CRADL_PLUGIN_DIR') or os.path.join(ROOT, 'kicad-plugin')   # an installed package's folder, or the source
sys.path.insert(0, PLUGIN)
if not os.environ.get('CRADL_PLUGIN_DIR'):
    sys.path.insert(0, ROOT)
fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail), flush=True)
    fails += not ok


def skip(why):
    print('skip: %s' % why)
    sys.exit(0)


def without_property(text, name):
    """the board's text without every (property "NAME" ...), its brackets matched (strings respected)"""
    out, i, n = [], 0, 0
    key = '(property "%s"' % name
    while True:
        j = text.find(key, i)
        if j < 0:
            out.append(text[i:])
            return ''.join(out), n
        start = text.rfind('\n', 0, j)
        if start < i or text[start:j].strip():            # not alone on its line: just the property
            start = j
        out.append(text[i:start])
        depth, q = 0, j
        while q < len(text):
            c = text[q]
            if c == '"':
                q += 1
                while text[q] != '"':
                    q += 2 if text[q] == '\\' else 1
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    break
            q += 1
        i, n = q + 1, n + 1


if len(sys.argv) < 2:
    print(__doc__)
    sys.exit(2)
for tool in ('pcbnew', 'Xvfb'):
    if not shutil.which(tool):
        skip('%s not found' % tool)
try:
    import kipy  # noqa: F401
    from PySide6 import QtWidgets
except ImportError as ex:
    skip('needs kicad-python and PySide6 (%s)' % ex)

board_src = os.path.abspath(sys.argv[1])
cfg_src = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.splitext(board_src)[0] + '.cradl.json'
T = tempfile.mkdtemp(prefix='cradl-live-')
proc = xvfb = None
display = None


def free_display():
    for n in range(99, 160):
        if not os.path.exists('/tmp/.X11-unix/X%d' % n) and not os.path.exists('/tmp/.X%d-lock' % n):
            return ':%d' % n
    raise SystemExit('no free X display')


def show_screen(why):
    """what KiCad's invisible screen shows: its windows' names in the log, a screenshot kept"""
    print('KiCad is not answering (%s); its screen:' % why, flush=True)
    try:
        tree = subprocess.run(['xwininfo', '-root', '-tree', '-display', display], capture_output=True, text=True, timeout=20).stdout
        names = sorted({l.split('"')[1] for l in tree.splitlines() if l.count('"') >= 2 and l.split('"')[1].strip()})
        for nm in names:
            print('    window: %s' % nm, flush=True)
    except Exception as ex:
        print('    (no xwininfo: %s)' % ex)
    keep = os.environ.get('CRADL_LIVE_ARTIFACTS')
    if keep:
        os.makedirs(keep, exist_ok=True)
        for cmd in (['import', '-display', display, '-window', 'root', os.path.join(keep, 'kicad-screen.png')],
                    ['xwd', '-root', '-display', display, '-out', os.path.join(keep, 'kicad-screen.xwd')]):
            try:
                if subprocess.run(cmd, timeout=30).returncode == 0:
                    print('    screenshot: %s' % cmd[-1], flush=True)
                    break
            except Exception:
                pass
        shutil.copy(os.path.join(T, 'pcbnew.log'), os.path.join(keep, 'pcbnew.log'))


try:
    # the copies: the board without its openings marked, the config, KiCad's settings with the API on
    text = open(board_src, encoding='utf-8').read()
    text, n_marks = without_property(text, 'CRADL_OPENING')
    board = os.path.join(T, 'live.kicad_pcb')
    open(board, 'w', encoding='utf-8').write(text)
    pro = os.path.splitext(board_src)[0] + '.kicad_pro'
    if os.path.exists(pro):
        shutil.copy(pro, os.path.join(T, 'live.kicad_pro'))
    if os.path.exists(cfg_src):
        shutil.copy(cfg_src, os.path.join(T, 'live.cradl.json'))
    user_cfg = os.environ.get('KICAD_CONFIG_HOME') or os.path.expanduser('~/.config/kicad')
    cfg_home = os.path.join(T, 'kicad-config')
    vers = sorted(d for d in glob.glob(os.path.join(user_cfg, '[0-9]*.[0-9]*')) if os.path.isdir(d))
    if vers:
        for v in vers:
            shutil.copytree(v, os.path.join(cfg_home, os.path.basename(v)))
    else:                                              # a fresh machine (CI): settings for KiCad 9 and 10
        for v in ('9.0', '10.0'):
            os.makedirs(os.path.join(cfg_home, v))
    for v in glob.glob(os.path.join(cfg_home, '[0-9]*.[0-9]*')):
        for table, head in (('fp-lib-table', '(fp_lib_table\n  (version 7)\n)\n'), ('sym-lib-table', '(sym_lib_table\n  (version 7)\n)\n'),
                            ('design-block-lib-table', '(design_block_lib_table\n  (version 7)\n)\n')):   # KiCad 10's too
            if not os.path.exists(os.path.join(v, table)):  # else KiCad asks about library tables at its first start
                open(os.path.join(v, table), 'w').write(head)
    for common in [os.path.join(v, 'kicad_common.json') for v in glob.glob(os.path.join(cfg_home, '[0-9]*.[0-9]*'))]:
        c = json.load(open(common)) if os.path.exists(common) else {}
        c.setdefault('api', {})['enable_server'] = True
        ask = c.setdefault('do_not_show_again', {})       # KiCad 10's setup wizard asks these at a first start
        ask.setdefault('data_collection_prompt', True)
        ask.setdefault('update_check_prompt', True)
        json.dump(c, open(common, 'w'), indent=2)
    tmp = os.path.join(T, 'tmp')
    os.makedirs(tmp)
    env = dict(os.environ, KICAD_CONFIG_HOME=cfg_home, KICAD_CACHE_HOME=os.path.join(T, 'kicad-cache'), TMPDIR=tmp)
    env.pop('WAYLAND_DISPLAY', None)
    display = free_display()
    xvfb = subprocess.Popen(['Xvfb', display, '-screen', '0', '1600x1000x24', '-nolisten', 'tcp'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(2)
    env['DISPLAY'] = display
    proc = subprocess.Popen(['pcbnew', board], env=env,
                            stdout=open(os.path.join(T, 'pcbnew.log'), 'w'), stderr=subprocess.STDOUT, start_new_session=True)
    sock = None
    for _ in range(240):                                   # KiCad's socket, in its own temporary folder
        found = glob.glob(os.path.join(tmp, 'kicad', 'api*.sock'))
        if found:
            sock = found[0]
            break
        time.sleep(0.5)
    if not sock:
        show_screen('no API socket')
        check('KiCad started with its API server', False, open(os.path.join(T, 'pcbnew.log')).read()[-800:])
        sys.exit(1)
    os.environ['KICAD_API_SOCKET'] = 'ipc://' + sock      # as KiCad sets it for the plugin it starts
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from kipy import KiCad
    k, last = None, None
    for _ in range(360):                                   # the board loaded and the editor answering (3 minutes)
        try:
            k = KiCad()
            k.get_board()
            last = None
            break
        except Exception as ex:
            last = ex
            time.sleep(0.5)
    if last is not None:
        show_screen(str(last))
        check('KiCad answering with the board open', False, str(last))
        sys.exit(1)
    import cradl_action
    import cradl_bridge
    sys.path.insert(0, cradl_action.cradl_home() or ROOT)  # CRADL where the plugin finds it (beside it, or one up)
    import cradl_kicad
    br = cradl_bridge.KiCadBridge()
    check('KiCad started on the copy, the API answering', os.path.realpath(br.name()) == os.path.realpath(board), br.name())
    if os.path.realpath(br.name()) != os.path.realpath(board):
        sys.exit(1)

    def fields(ref):
        bd = cradl_kicad.read_board_text(br.text())
        return next(f for f in bd['footprints'] if f['ref'] == ref)['fields']

    def zones():
        bd = cradl_kicad.read_board_text(br.text())
        return [z['name'] for z in bd['windows'] + bd['pockets']]

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(['test'])
    w = cradl_action.Window(br, cradl_action.cradl_home(), app)   # CRADL found as the plugin finds it
    check('CRADL found beside the plugin: %s' % cradl_action.cradl_home(), bool(cradl_action.cradl_home()))
    opens = [s for s in w.shown if s['kind'] == 'opening']
    check('suggestions made from the live board (%d CRADL_OPENING fields taken off the copy)' % n_marks, bool(opens),
          str([s['id'] for s in w.shown]))
    if opens:
        s = opens[0]
        ref, value = s['ref'], s['change']['field']['value']
        w.accept(s)
        check('accept %s: its opening on the board' % s['id'], fields(ref).get('CRADL_OPENING') == value, str(fields(ref)))
        check('and no longer suggested', s['id'] not in [x['id'] for x in w.shown])
        k.run_action('common.Interactive.undo')
        time.sleep(0.5)
        check('one undo in KiCad takes it off', 'CRADL_OPENING' not in fields(ref), str(fields(ref)))
        k.run_action('common.Interactive.redo')
        time.sleep(0.5)
        check('redo puts it back', fields(ref).get('CRADL_OPENING') == value, str(fields(ref)))

        br.select(ref)
        w.poll_selection()
        check('select %s in KiCad: the panel follows, its opening shown' % ref, w.part_ref == ref and w.r_open.isChecked()
              and w.part_apply.isEnabled())
        w.r_window.setChecked(True)
        w.part_apply.click()
        name = 'CRADL window (%s)' % ref
        check('choose a window: the opening off, the rule area on', 'CRADL_OPENING' not in fields(ref) and name in zones(),
              '%s %s' % (fields(ref), zones()))
        k.run_action('common.Interactive.undo')
        time.sleep(0.5)
        check('one undo takes the rule area off, the opening still off', name not in zones() and 'CRADL_OPENING' not in fields(ref),
              '%s %s' % (fields(ref), zones()))

    layer = w.plan_layer.currentText()
    before = br.text().count('(layer "%s")' % layer)
    w.plan_btn.setChecked(True)
    during = br.text().count('(layer "%s")' % layer)
    check('show the plan: drawn on %s' % layer, during > before and len(w.preview_ids) > 0, '%d -> %d items' % (before, during))
    w.plan_btn.setChecked(False)
    after = br.text().count('(layer "%s")' % layer)
    check('hide the plan: gone, the layer as it was', after == before, '%d -> %d -> %d' % (before, during, after))
finally:
    for p_ in (proc, xvfb):                                # the editor this test started, then its display
        if p_ is not None:
            try:
                os.killpg(p_.pid, signal.SIGTERM)
                p_.wait(timeout=15)
            except Exception:
                try:
                    os.killpg(p_.pid, signal.SIGKILL)
                except Exception:
                    pass
    shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if fails else 0)
