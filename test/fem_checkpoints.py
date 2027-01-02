#!/usr/bin/env python3
"""Integrity-checked, CI-only FEM level checkpoint helpers.

A checkpoint is a completed mesh-level strength report, never a partial Gmsh mesh,
stiffness matrix, or Krylov iteration state.
"""
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import re
import subprocess
import sys

SCHEMA_VERSION = 1
LOAD_NAME = 'test-only 1 N cable-pull solver probe'
EXCLUDED_OUTPUTS = {'strength.json'}


def level_profile(level):
    if isinstance(level, bool) or not isinstance(level, int) or level not in (0, 1, 2):
        raise ValueError('FEM level must be 0, 1, or 2')
    return {
        'global_size_mm': 1.6 * (0.8 ** level),
        'patch_size_mm': 0.6 * (0.75 ** level),
        'tunnel_size_mm': 0.4 * (0.5 ** level),
    }


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def runtime_signature(python_executable, env=None):
    probe = r"""
import importlib.metadata as metadata
import json
import platform
import sys
packages = ('numpy', 'scipy', 'gmsh', 'scikit-fem', 'meshio', 'pyamg')
versions = {name: metadata.version(name) for name in packages}
print(json.dumps({
    'python': sys.version,
    'platform': platform.platform(),
    'packages': versions,
}, sort_keys=True))
"""
    completed = subprocess.run(
        [python_executable, '-c', probe], capture_output=True, text=True, timeout=60,
        env=env)
    if completed.returncode:
        raise RuntimeError('Could not identify FEM runtime: %s' % completed.stderr[-1000:])
    return json.loads(completed.stdout)


def input_inventory(case_dir, config_path, source_paths, commit_sha, runtime):
    """Return deterministic per-file digests plus the unchanged aggregate identity hash."""
    entries = []

    def append_entry(label, path):
        if os.path.islink(path) or not os.path.isfile(path):
            raise ValueError('Checkpoint input is not a regular file: %s' % path)
        entries.append({
            'path': label,
            'size_bytes': os.path.getsize(path),
            'sha256': sha256_file(path),
        })

    for root, dirs, files in os.walk(case_dir):
        dirs[:] = sorted(name for name in dirs if name not in ('.git', '__pycache__'))
        for name in sorted(files):
            if name in EXCLUDED_OUTPUTS or re.fullmatch(r'strength\\.level-\\d+\\.json', name):
                continue
            path = os.path.join(root, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            append_entry(
                'fixture/' + os.path.relpath(path, case_dir).replace(os.sep, '/'), path)

    append_entry('fem-config/' + os.path.basename(config_path), config_path)
    for label, path in sorted(source_paths.items()):
        if not os.path.isfile(path):
            raise FileNotFoundError('Missing checkpoint source input %s: %s' % (label, path))
        append_entry('source/' + label, path)

    entries.sort(key=lambda item: item['path'])
    # Preserve the exact version-1 fingerprint payload. The extra file sizes belong
    # only to the diagnostic inventory and cannot change checkpoint compatibility.
    fingerprint_inputs = [
        {'path': entry['path'], 'sha256': entry['sha256']} for entry in entries
    ]
    payload = {
        'schema_version': SCHEMA_VERSION,
        'commit_sha': str(commit_sha),
        'runtime': runtime,
        'inputs': fingerprint_inputs,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return {
        'schema_version': SCHEMA_VERSION,
        'commit_sha': str(commit_sha),
        'runtime': runtime,
        'fingerprint': hashlib.sha256(encoded).hexdigest(),
        'input_count': len(entries),
        'inputs': entries,
    }


def input_fingerprint(case_dir, config_path, source_paths, commit_sha, runtime):
    """Return the strict aggregate identity hash used by checkpoint restore."""
    return input_inventory(case_dir, config_path, source_paths, commit_sha, runtime)['fingerprint']


def validate_strength_report(report, level):
    if not isinstance(report, dict) or not isinstance(report.get('loads'), list):
        raise ValueError('strength report has no loads array')
    load = next((item for item in report['loads']
                 if isinstance(item, dict) and item.get('load') == LOAD_NAME), None)
    if load is None:
        raise ValueError('strength report is missing the named CI cable-pull load')
    region = load.get('tunnel_region')
    if not isinstance(region, dict) or region.get('status') != 'sampled_refined':
        raise ValueError('strength report does not contain a completed refined tunnel region')
    if region.get('ref') != 'J10':
        raise ValueError('strength report tunnel region is not the J10 gauge')
    count = region.get('element_count')
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise ValueError('strength report tunnel element count is missing or invalid')
    for key in ('max_element_edge_mm', 'max_von_mises_mpa'):
        value = region.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError('strength report tunnel metric %s is missing or invalid' % key)
    level_profile(level)
    return load


def make_manifest(strength_path, level, commit_sha, run_id, profile, input_hash):
    with open(strength_path, encoding='utf-8') as stream:
        validate_strength_report(json.load(stream), level)
    return {
        'schema_version': SCHEMA_VERSION,
        'complete': True,
        'commit_sha': str(commit_sha),
        'run_id': str(run_id),
        'level': level,
        'profile': profile,
        'input_fingerprint': input_hash,
        'strength_file': os.path.basename(strength_path),
        'strength_sha256': sha256_file(strength_path),
    }


def load_checkpoint(checkpoint_dir, expected):
    manifest_path = os.path.join(checkpoint_dir, 'checkpoint.json')
    with open(manifest_path, encoding='utf-8') as stream:
        manifest = json.load(stream)
    if not isinstance(manifest, dict) or manifest.get('schema_version') != SCHEMA_VERSION:
        raise ValueError('unknown checkpoint schema')
    if manifest.get('complete') is not True:
        raise ValueError('checkpoint is not marked complete')
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise ValueError('checkpoint %s does not match this run' % key)
    level = expected['level']
    expected_name = 'strength.level-%d.json' % level
    if manifest.get('strength_file') != expected_name:
        raise ValueError('checkpoint strength filename is unexpected')
    report_path = os.path.join(checkpoint_dir, expected_name)
    if not os.path.isfile(report_path):
        raise ValueError('checkpoint strength report is missing')
    if sha256_file(report_path) != manifest.get('strength_sha256'):
        raise ValueError('checkpoint strength report checksum mismatch')
    with open(report_path, encoding='utf-8') as stream:
        report = json.load(stream)
    validate_strength_report(report, level)
    return report_path, report
