#!/usr/bin/env python3
"""test_cradl_plugin.py -- the KiCad plugin: plugin.json against KiCad's own schema (copied from
KiCad 10.0.9's /usr/share/kicad/schemas/api.v1.schema.json into test/data), its entrypoint and
icons present; and the window, offscreen on a board with no config: what it shows and which
buttons it offers. Skips the parts whose packages are missing (jsonschema, PySide6).

    python3 test/test_cradl_plugin.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(ROOT, 'kicad-plugin')
fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


meta = json.load(open(os.path.join(PLUGIN, 'plugin.json')))
for a in meta['actions']:
    files = [a['entrypoint']] + a.get('icons-light', []) + a.get('icons-dark', [])
    check('action %s: its entrypoint and icons are there' % a['identifier'],
          all(os.path.isfile(os.path.join(PLUGIN, f)) for f in files))
    check('action %s: in the PCB editor, on the toolbar' % a['identifier'], a.get('scopes') == ['pcb'] and a.get('show-button'))
try:
    import jsonschema
    schema = json.load(open(os.path.join(HERE, 'data', 'kicad-api.v1.schema.json')))
    try:
        jsonschema.validate(meta, schema)
        check("plugin.json valid against KiCad's schema", True)
    except jsonschema.ValidationError as ex:
        check("plugin.json valid against KiCad's schema", False, str(ex)[:200])
except ImportError:
    print('skip: the schema check needs jsonschema')
reqs = open(os.path.join(PLUGIN, 'requirements.txt')).read()
check('requirements: kicad-python and PySide6', 'kicad-python' in reqs and 'PySide6' in reqs)

try:
    import PySide6  # noqa: F401
except ImportError:
    print('skip: the window needs PySide6')
    sys.exit(1 if fails else 0)
with tempfile.TemporaryDirectory() as d:
    board = os.path.join(d, 'b.kicad_pcb')
    open(board, 'w').write('(kicad_pcb (version 20240108) (general (thickness 1.6))\n'
                           '  (gr_rect (start 0 0) (end 50 30) (stroke (width 0.1)) (layer "Edge.Cuts")))\n')
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', CRADL_WINDOW_SELFTEST='3000')
    out = subprocess.run([sys.executable, os.path.join(PLUGIN, 'cradl_action.py'), '--board', board],
                         capture_output=True, text=True, env=env, timeout=120).stdout
    rep = json.loads([l for l in out.splitlines() if l.startswith('{')][-1])
    check('the window names the board', rep['board'] == board)
    check('and its config beside it, not yet there', rep['config'].startswith(os.path.join(d, 'b.cradl.json')) and 'none yet' in rep['config'])
    check('the tools, from cradl tools over --json', all(k in rep['tools'] for k in ('kicad-cli', 'freecadcmd', 'fem python')), rep['tools'])
    b = rep['buttons']
    check('with no config: it offers to start one, not to build', b['Start a config'] and not b['Build the case'] and not b['Render'])
    check('nothing running: Cancel off', not b['Cancel'])
sys.exit(1 if fails else 0)
