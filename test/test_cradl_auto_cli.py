#!/usr/bin/env python3
"""test_cradl_auto_cli.py -- an unresolved explicit exterior cable request must block case output."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from window_fixtures import BOARD  # noqa: E402

fails = 0


def check(name, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', name, detail), flush=True)
    fails += not ok


# Move the known USB-C footprint into the board interior and request external access without
# providing an actual model. The request must not be silently omitted by the CAD build.
board_text = BOARD.replace('(at 56 20)', '(at 30 20)', 1)
value_marker = '(property "Value" "USB_C")'
fields = '''(property "Value" "USB_C")
    (property "CRADL_ACCESS_INTENT" "external")
    (property "CRADL_CABLE_PROFILE" "usb-c-avpro-20gbps")
    (property "CRADL_CABLE_EXIT" "right")'''
if value_marker not in board_text:
    raise SystemExit('test fixture does not contain its USB-C connector')
board_text = board_text.replace(value_marker, fields, 1)

with tempfile.TemporaryDirectory() as tmp:
    board_path = os.path.join(tmp, 'external-connector.kicad_pcb')
    config_path = os.path.join(tmp, 'external-connector.cradl.json')
    out_dir = os.path.join(tmp, 'out')
    with open(board_path, 'w', encoding='utf-8') as stream:
        stream.write(board_text)
    with open(config_path, 'w', encoding='utf-8') as stream:
        json.dump({
            'fasten': 'screws',
            'material': {'catalog': os.path.join(ROOT, 'materials', 'resins.json'), 'name': 'Blu'},
        }, stream)
    before = open(board_path, 'rb').read()
    run = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'cradl'), 'build', board_path, config_path, out_dir],
        capture_output=True, text=True, cwd=tmp,
        env=dict(os.environ),
    )
    report_path = os.path.join(out_dir, 'auto.json')
    synthesis_path = os.path.join(out_dir, 'synthesis.json')
    report = json.load(open(report_path, encoding='utf-8')) if os.path.isfile(report_path) else {}
    synthesis = json.load(open(synthesis_path, encoding='utf-8')) if os.path.isfile(synthesis_path) else {}
    pending = report.get('pending_cable_routes', [])
    decisions = synthesis.get('decisions', [])
    check('automatic build returns the dedicated pending-cable-route status',
          run.returncode == 2 and report.get('status') == 'blocked_unresolved_cable_route_inputs',
          'returncode=%s status=%s stdout=%s stderr=%s' %
          (run.returncode, report.get('status'), run.stdout[-500:], run.stderr[-500:]))
    check('the missing STEP model is preserved as an explicit route blocker',
          len(pending) == 1 and pending[0].get('kind') == 'cable_route'
          and 'No connector STEP model' in pending[0].get('reason', ''),
          str(pending))
    check('route decision and evidence are saved in synthesis.json',
          any(d.get('kind') == 'cable_route' and d.get('status') == 'review'
              for d in decisions))
    check('preflight block occurs before any case build report or CAD tool lookup',
          not os.path.exists(os.path.join(out_dir, 'report.json'))
          and not report.get('build_exit_code'))
    check('source board and source configuration remain byte-for-byte unchanged',
          open(board_path, 'rb').read() == before)

sys.exit(1 if fails else 0)
