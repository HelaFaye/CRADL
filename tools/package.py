#!/usr/bin/env python3
"""package.py -- CRADL as a KiCad Plugin and Content Manager package (KiCad 9 and 10, IPC plugin).

    python3 tools/package.py [--version 0.1.0] [--status testing] [--url https://.../CRADL-0.1.0-pcm.zip] [--out dist]

Writes OUT/CRADL-VERSION-pcm.zip, the archive KiCad's Plugin and Content Manager installs ("Install
from File...", or from a repository), laid out as it expects:

    metadata.json          the package: name, identifier, licence, versions (KiCad's pcm.v2 schema)
    plugins/               installed as <KiCad 3rdparty>/plugins/<identifier, dots as underscores>/:
        plugin.json, cradl_action.py, cradl_bridge.py, cradl_tabs.py, requirements.txt, the icons
                           the KiCad plugin (kicad-plugin/), and beside it
        cradl, cradl_*.py, cradl.sh, materials/, LICENSE, README.md
                           CRADL itself, so the installed plugin finds it beside itself (cradl_home)
    resources/icon.png     64 x 64, shown in the Plugin and Content Manager

With --url, also OUT/packages.json: the package's entry for a repository, with the download's
address, SHA-256, size and installed size filled in (KiCad's PackageArray), to host beside the zip
and add to KiCad as a repository. The archive is reproducible: fixed timestamps, sorted entries.
"""
import argparse
import hashlib
import io
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDENTIFIER = 'com.github.helafaye.cradl'
PLUGIN_FILES = ['plugin.json', 'cradl_action.py', 'cradl_bridge.py', 'cradl_tabs.py', 'requirements.txt',
                'icon-light.png', 'icon-light@2x.png', 'icon-dark.png', 'icon-dark@2x.png']
CORE_FILES = ['cradl', 'cradl.sh', 'cradl_board.py', 'cradl_calibrate.py', 'cradl_case.py', 'cradl_cable.py', 'cradl_export.py',
              'cradl_kicad.py', 'cradl_plan.py', 'cradl_render.py', 'cradl_resins.py', 'cradl_rules.py', 'cradl_access.py', 'cradl_assess.py', 'cradl_auto.py', 'cradl_verify.py', 'cradl_schema.py',
              'cradl_strength.py', 'cradl_suggest.py', 'cradl_verdict.py', 'LICENSE', 'README.md']
CORE_DIRS = ['materials']
STAMP = (2026, 12, 30, 0, 0, 0)

DESCRIPTION_FULL = """CRADL (Conformal Relief and Direct Contact Layout) builds a 3D-printed case from the board: a
close-fitting pocket for every part, openings for connectors, windows for screens, air over antennas,
flaps to press buttons through, and pieces that snap together on a lip with pins through the board's
holes. Its walls are sized for the resin it is printed in by a finite-element strength check under the
loads it meets (a thumb, a finger, a grip), with each verdict in plain words and its fix applied in one
click; a calibration print scales the case for the resin's shrinkage.

The window works in what you want, not in settings: CRADL proposes what it sees on the board, you
click a part to choose what the case does there, and the plan is drawn on a user layer of the board in
a second. Nothing needs writing by hand.

Needs FreeCAD (an installed one is found) to build the case; the strength check installs its own
Python packages from the window's Settings. GPL-3.0."""


def metadata(version, status, url=None, sha=None, size=None, install=None):
    v = {'version': version, 'status': status, 'kicad_version': '9.0', 'runtime': 'ipc', 'platforms': ['linux']}
    if url:
        v.update({'download_url': url, 'download_sha256': sha, 'download_size': size, 'install_size': install})
    return {
        '$schema': 'https://go.kicad.org/pcm/schemas/v2',
        'name': 'CRADL case',
        'description': 'A 3D-printed case from the board: close-fitting, snapped together, walls sized for the resin',
        'description_full': DESCRIPTION_FULL,
        'identifier': IDENTIFIER,
        'type': 'plugin',
        'author': {'name': 'HelaFaye', 'contact': {'github': 'https://github.com/HelaFaye'}},
        'license': 'GPL-3.0',
        'resources': {'homepage': 'https://github.com/HelaFaye/CRADL'},
        'tags': ['enclosure', 'case', 'printing', 'mechanical', 'fem'],
        'versions': [v],
    }


def icon_png():
    """the toolbar icon's drawing at 64 x 64 (a board held in a curved shell)"""
    from PIL import Image, ImageDraw
    size, fg = 64, (40, 40, 40, 255)
    im = Image.new('RGBA', (size, size), (255, 255, 255, 0))
    d = ImageDraw.Draw(im)
    s = size / 24
    d.arc([2 * s, -6 * s, 22 * s, 20 * s], 30, 150, fill=fg, width=int(2 * s))
    d.rectangle([5 * s, 10 * s, 19 * s, 12 * s], fill=fg)
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


def entries(version, status):
    """(name in the archive, bytes) for everything the package holds, sorted"""
    out = [('metadata.json', (json.dumps(metadata(version, status), indent=2) + '\n').encode())]
    for f in PLUGIN_FILES:
        out.append(('plugins/' + f, open(os.path.join(ROOT, 'kicad-plugin', f), 'rb').read()))
    for f in CORE_FILES:
        out.append(('plugins/' + f, open(os.path.join(ROOT, f), 'rb').read()))
    for d in CORE_DIRS:
        for base, _, files in os.walk(os.path.join(ROOT, d)):
            for f in files:
                p = os.path.join(base, f)
                out.append(('plugins/' + os.path.relpath(p, ROOT).replace(os.sep, '/'), open(p, 'rb').read()))
    out.append(('resources/icon.png', icon_png()))
    return sorted(out)


def build(version='0.1.0', status='testing', url=None, out_dir=None):
    out_dir = out_dir or os.path.join(ROOT, 'dist')
    os.makedirs(out_dir, exist_ok=True)
    zpath = os.path.join(out_dir, 'CRADL-%s-pcm.zip' % version)
    items = entries(version, status)
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in items:
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if name.endswith(('/cradl', '.sh')) else 0o644) << 16
            z.writestr(info, data)
    raw = open(zpath, 'rb').read()
    result = {'zip': zpath, 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw),
              'install_size': sum(len(d) for n, d in items if n.startswith('plugins/')), 'files': len(items)}
    if url:
        pk = metadata(version, status, url, result['sha256'], result['size'], result['install_size'])
        pk.pop('$schema')
        result['packages'] = os.path.join(out_dir, 'packages.json')
        json.dump({'packages': [pk]}, open(result['packages'], 'w'), indent=2)
    return result


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--version', default='0.1.0')
    ap.add_argument('--status', default='testing', choices=['stable', 'testing', 'development', 'deprecated'])
    ap.add_argument('--url')
    ap.add_argument('--out')
    a = ap.parse_args(argv[1:])
    r = build(a.version, a.status, a.url, a.out)
    print('%s: %d files, %d bytes (%d installed), sha256 %s' % (r['zip'], r['files'], r['size'], r['install_size'], r['sha256']))
    if 'packages' in r:
        print('%s: the repository entry' % r['packages'])
    print('install it in KiCad: Plugin and Content Manager > Install from File...')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
