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

SCHEMA_VERSION = 2
RAW_FINGERPRINT_SCHEMA_VERSION = 1
WORKSPACE_TOKEN = '$CRADL_WORKSPACE'
STEP_FILE_NAME_TIMESTAMP = re.compile(
    rb"(FILE_NAME\s*\(\s*'[^']*'\s*,\s*)'(\d{4}-\d{2}-\d{2}T[^']*)'",
    re.IGNORECASE,
)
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


def _normalize_workspace_string(value, workspace_root):
    """Replace only this build's temporary root, preserving the relative path."""
    root = os.path.normpath(os.path.abspath(workspace_root)).replace('\\', '/')
    if value == root:
        return WORKSPACE_TOKEN
    return value.replace(root.rstrip('/') + '/', WORKSPACE_TOKEN + '/')


def _canonical_input_bytes(path, scope, workspace_root):
    """Normalize only known non-semantic metadata in generated fixture outputs."""
    with open(path, 'rb') as stream:
        raw = stream.read()
    extension = os.path.splitext(path)[1].lower()
    root = os.path.normpath(os.path.abspath(workspace_root)).replace('\\', '/')
    root_bytes = root.encode('utf-8')
    token_bytes = WORKSPACE_TOKEN.encode('ascii')

    if scope == 'fixture' and extension == '.json':
        try:
            value = json.loads(raw.decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError):
            return raw, 'raw-v1'

        def normalize(value):
            if isinstance(value, str):
                return _normalize_workspace_string(value, workspace_root)
            if isinstance(value, list):
                return [normalize(item) for item in value]
            if isinstance(value, dict):
                return {key: normalize(item) for key, item in value.items()}
            return value

        canonical = json.dumps(
            normalize(value), sort_keys=True, separators=(',', ':'), ensure_ascii=False
        ).encode('utf-8')
        return canonical, 'json-workspace-paths-and-key-order-v1'

    if scope == 'fixture' and extension in ('.step', '.stp'):
        canonical = raw
        path_replaced = False
        needle = root_bytes.rstrip(b'/') + b'/'
        if needle in canonical:
            canonical = canonical.replace(needle, token_bytes + b'/')
            path_replaced = True
        canonical, timestamp_count = STEP_FILE_NAME_TIMESTAMP.subn(
            rb"\1'1970-01-01T00:00:00'", canonical, count=1)
        if timestamp_count:
            method = ('step-workspace-path-and-file-name-timestamp-v1'
                      if path_replaced else 'step-file-name-timestamp-v1')
            return canonical, method
        if path_replaced:
            return canonical, 'step-workspace-path-v1'
    return raw, 'raw-v1'


def input_inventory(case_dir, config_path, source_paths, commit_sha, runtime):
    """Return raw and canonical per-file digests; preserve raw hashes for audit."""
    entries = []
    workspace_root = os.path.dirname(os.path.abspath(case_dir))

    def append_entry(label, path, scope='raw'):
        if not os.path.isfile(path):
            raise FileNotFoundError('Missing checkpoint input: %s' % path)
        canonical, normalization = _canonical_input_bytes(path, scope, workspace_root)
        entries.append({
            'path': label,
            'size_bytes': os.path.getsize(path),
            'sha256': sha256_file(path),
            'identity_sha256': hashlib.sha256(canonical).hexdigest(),
            'canonicalization': normalization,
        })

    for root, dirs, files in os.walk(case_dir):
        dirs[:] = sorted(name for name in dirs if name not in ('.git', '__pycache__'))
        for name in sorted(files):
            if name in EXCLUDED_OUTPUTS or re.fullmatch(r'strength\.level-\d+\.json', name):
                continue
            path = os.path.join(root, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            append_entry(
                'fixture/' + os.path.relpath(path, case_dir).replace(os.sep, '/'),
                path, scope='fixture')

    append_entry('fem-config/' + os.path.basename(config_path), config_path)
    for label, path in sorted(source_paths.items()):
        if not os.path.isfile(path):
            raise FileNotFoundError('Missing checkpoint source input %s: %s' % (label, path))
        append_entry('source/' + label, path)

    entries.sort(key=lambda item: item['path'])
    raw_inputs = [
        {'path': entry['path'], 'sha256': entry['sha256']} for entry in entries
    ]
    identity_inputs = [
        {'path': entry['path'], 'sha256': entry['identity_sha256']} for entry in entries
    ]
    raw_payload = {
        'schema_version': RAW_FINGERPRINT_SCHEMA_VERSION,
        'commit_sha': str(commit_sha),
        'runtime': runtime,
        'inputs': raw_inputs,
    }
    identity_payload = {
        'schema_version': SCHEMA_VERSION,
        'commit_sha': str(commit_sha),
        'runtime': runtime,
        'inputs': identity_inputs,
    }
    raw_encoded = json.dumps(
        raw_payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    identity_encoded = json.dumps(
        identity_payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return {
        'schema_version': SCHEMA_VERSION,
        'commit_sha': str(commit_sha),
        'runtime': runtime,
        'fingerprint': hashlib.sha256(identity_encoded).hexdigest(),
        'raw_fingerprint': hashlib.sha256(raw_encoded).hexdigest(),
        'input_count': len(entries),
        'inputs': entries,
    }


def input_fingerprint(case_dir, config_path, source_paths, commit_sha, runtime):
    """Return the strict canonical aggregate identity hash used by checkpoint restore."""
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
