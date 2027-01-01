#!/usr/bin/env python3
"""test_cradl_package.py -- tools/package.py: the Plugin and Content Manager archive and its metadata
against KiCad's own schema (KiCad 10.0.9's pcm.v2, copied into test/data), its layout (what is in it,
what is not), its repository entry (checksum and sizes true), reproducible builds, and an install done
the way the Plugin and Content Manager does it (plugins/ into its own folder) that runs: the plugin
finds CRADL beside itself, `cradl tools` and `cradl suggest` work from there.

    python3 test/test_cradl_package.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import package  # noqa: E402

fails = 0


def check(what, ok, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if ok else 'FAIL', what, detail))
    fails += not ok


schema = json.load(open(os.path.join(HERE, 'data', 'kicad-pcm.v2.schema.json')))
with tempfile.TemporaryDirectory() as d:
    r = package.build('0.1.0', 'testing', 'https://example.invalid/CRADL-0.1.0-pcm.zip', d)
    z = zipfile.ZipFile(r['zip'])
    names = z.namelist()
    meta = json.loads(z.read('metadata.json'))
    try:
        import jsonschema
        try:
            jsonschema.validate(meta, schema)
            check("metadata.json valid against KiCad's schema", True)
        except jsonschema.ValidationError as ex:
            check("metadata.json valid against KiCad's schema", False, str(ex)[:300])
        arr = json.load(open(r['packages']))
        try:
            jsonschema.validate(arr, dict(schema, **{'$ref': '#/definitions/PackageArray'}))
            check("packages.json valid against KiCad's schema (a repository's package list)", True)
        except jsonschema.ValidationError as ex:
            check("packages.json valid against KiCad's schema", False, str(ex)[:300])
    except ImportError:
        print('skip: the schema checks need jsonschema')
        arr = json.load(open(r['packages']))
    v = meta['versions'][0]
    check('an IPC plugin for KiCad 9 and later', meta['type'] == 'plugin' and v['runtime'] == 'ipc' and v['kicad_version'] == '9.0')
    plugin = json.loads(z.read('plugins/plugin.json'))
    check("the package's identifier is the plugin's", meta['identifier'] == plugin['identifier'] == package.IDENTIFIER)
    want = {'plugins/plugin.json', 'plugins/cradl_action.py', 'plugins/cradl_bridge.py', 'plugins/cradl_tabs.py',
            'plugins/requirements.txt', 'plugins/cradl', 'plugins/cradl_case.py', 'plugins/cradl_cable.py', 'plugins/cradl_kicad.py',
            'plugins/cradl_strength.py', 'plugins/cradl_resins.py', 'plugins/cradl_rules.py', 'plugins/cradl_access.py', 'plugins/cradl_assess.py', 'plugins/cradl_auto.py', 'plugins/cradl_verify.py', 'plugins/materials/resins.json', 'plugins/LICENSE',
            'resources/icon.png', 'metadata.json'}
    check('the plugin and CRADL side by side, the icon, the metadata', want <= set(names), str(sorted(want - set(names))))
    for a in plugin['actions']:
        files = [a['entrypoint']] + a.get('icons-light', []) + a.get('icons-dark', [])
        check('every file plugin.json names is in the package', all('plugins/' + f in names for f in files))
    check('no tests, CI, docs or caches', not any(n.startswith(('plugins/test', 'plugins/.github', 'plugins/doc')) or '__pycache__' in n
                                                 or n.endswith('.pyc') for n in names), str([n for n in names if 'test' in n]))
    check('every CRADL module the window imports is packaged', all('plugins/%s.py' % m in names for m in
          ('cradl_kicad', 'cradl_plan', 'cradl_rules', 'cradl_access', 'cradl_assess', 'cradl_auto', 'cradl_schema', 'cradl_suggest', 'cradl_verdict', 'cradl_render', 'cradl_resins')))
    from PIL import Image
    import io
    check('the icon: 64 x 64', Image.open(io.BytesIO(z.read('resources/icon.png'))).size == (64, 64))
    raw = open(r['zip'], 'rb').read()
    e = arr['packages'][0]['versions'][0]
    check("the repository entry: the archive's true checksum and size", e['download_sha256'] == hashlib.sha256(raw).hexdigest()
          and e['download_size'] == len(raw) and e['download_url'].endswith('CRADL-0.1.0-pcm.zip'))
    check('its installed size: what plugins/ unpacks to', e['install_size'] == sum(i.file_size for i in z.infolist() if i.filename.startswith('plugins/')))
    check('the cradl command executable once unpacked', (z.getinfo('plugins/cradl').external_attr >> 16) & 0o111)
    r2 = package.build('0.1.0', 'testing', None, os.path.join(d, 'again'))
    check('reproducible: the same archive built twice', open(r2['zip'], 'rb').read() == raw)
    check('and days apart: every entry dated the same fixed day', {i.date_time for i in z.infolist()} == {package.STAMP})

    # installed as the Plugin and Content Manager does: plugins/ into 3rdparty/plugins/<identifier, dots as _>
    inst = os.path.join(d, '3rdparty', 'plugins', package.IDENTIFIER.replace('.', '_'))
    for i in z.infolist():
        if i.filename.startswith('plugins/') and not i.is_dir():
            p = os.path.join(inst, i.filename[len('plugins/'):])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, 'wb').write(z.read(i))
    out = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import cradl_action; print(cradl_action.cradl_home())' % inst],
                         capture_output=True, text=True, cwd=d)
    check('installed: the plugin finds CRADL beside itself', out.stdout.strip() == inst, out.stdout + out.stderr[-300:])
    tools = subprocess.run([sys.executable, os.path.join(inst, 'cradl'), '--json', 'tools'], capture_output=True, text=True, cwd=d)
    check('installed: cradl tools runs', '"event": "tools"' in tools.stdout, tools.stdout[-300:] + tools.stderr[-300:])
    sug = subprocess.run([sys.executable, os.path.join(inst, 'cradl'), 'suggest', os.path.join(HERE, 'data', 'live.kicad_pcb')],
                         capture_output=True, text=True, cwd=d)
    check('installed: cradl suggest reads a board', sug.returncode == 0 and 'J1' in sug.stdout, sug.stdout[-300:] + sug.stderr[-300:])
    plan = subprocess.run([sys.executable, os.path.join(inst, 'cradl'), 'preview', os.path.join(HERE, 'data', 'live.kicad_pcb'),
                           os.path.join(HERE, 'data', 'live.cradl.json')], capture_output=True, text=True, cwd=d)
    check('installed: cradl preview, its defaults read from the packaged cradl_case.py', plan.returncode == 0 and 'case outline' in plan.stdout,
          plan.stdout[-300:] + plan.stderr[-300:])
    assessment = subprocess.run([sys.executable, os.path.join(inst, 'cradl'), 'assess',
                                 os.path.join(HERE, 'data', 'live.kicad_pcb'),
                                 os.path.join(HERE, 'data', 'live.cradl.json'), '--json'],
                                capture_output=True, text=True, cwd=d)
    try:
        readiness = json.loads(assessment.stdout)
        valid_assessment = (assessment.returncode == 0 and readiness.get('assessment_version') == 1
                            and isinstance(readiness.get('checks'), list)
                            and 'ready_to_print' in readiness)
    except (ValueError, TypeError):
        valid_assessment = False
    check('installed: cradl assess returns the readiness gates from the packaged module',
          valid_assessment, assessment.stdout[-500:] + assessment.stderr[-500:])
    auto_help = subprocess.run([sys.executable, os.path.join(inst, 'cradl'), 'auto', '--help'],
                               capture_output=True, text=True, cwd=d)
    check('installed: cradl auto exposes bounded strength sizing, mesh convergence and evidence-gated options',
          auto_help.returncode == 0 and '--max-strength-iterations' in auto_help.stdout
          and '--max-mesh-levels' in auto_help.stdout
          and '--mesh-tolerance-percent' in auto_help.stdout
          and '--tunnel-fine' in auto_help.stdout
          and '--no-auto-features' in auto_help.stdout and '--fine' in auto_help.stdout,
          auto_help.stdout[-700:] + auto_help.stderr[-700:])
sys.exit(1 if fails else 0)
