#!/usr/bin/env python3
"""Focused integrity tests for reusable CI FEM level checkpoints."""
import hashlib
import json
import os
import sys
import tempfile

import fem_checkpoints as checkpoints

failures = 0


def check(label, condition, detail=''):
    global failures
    print('%s %s %s' % ('ok  ' if condition else 'FAIL', label, detail), flush=True)
    failures += not condition


def sample_report():
    return {
        'loads': [{
            'load': checkpoints.LOAD_NAME,
            'tunnel_region': {
                'status': 'sampled_refined',
                'ref': 'J10',
                'element_count': 123,
                'max_element_edge_mm': 0.12,
                'max_von_mises_mpa': 8.5,
            },
        }],
    }


with tempfile.TemporaryDirectory(prefix='cradl-fem-checkpoint-test-') as temporary:
    fixture = os.path.join(temporary, 'fixture')
    checkpoint_dir = os.path.join(temporary, 'checkpoint')
    os.makedirs(fixture)
    os.makedirs(checkpoint_dir)
    with open(os.path.join(fixture, 'case.step'), 'wb') as stream:
        stream.write(b'case geometry')
    # These generated reports were excluded by the original version-1 fingerprint.
    with open(os.path.join(fixture, 'strength.json'), 'w', encoding='utf-8') as stream:
        stream.write('{}')
    with open(os.path.join(fixture, 'strength.level-2.json'), 'w', encoding='utf-8') as stream:
        stream.write('{}')
    config = os.path.join(temporary, 'cable.cradl.json')
    with open(config, 'w', encoding='utf-8') as stream:
        json.dump({'loads': [{'force': 1.0}]}, stream)
    source = os.path.join(temporary, 'cradl_strength.py')
    with open(source, 'w', encoding='utf-8') as stream:
        stream.write('# solver version one\n')
    source_paths = {'cradl_strength.py': source}
    runtime = {'python': '3.x', 'scipy': 'test-version'}
    fingerprint = checkpoints.input_fingerprint(
        fixture, config, source_paths, 'abc123', runtime)
    fingerprint_again = checkpoints.input_fingerprint(
        fixture, config, source_paths, 'abc123', runtime)
    check('input fingerprint is deterministic', fingerprint == fingerprint_again)
    legacy_entries = sorted([
        {'path': 'fixture/case.step',
         'sha256': checkpoints.sha256_file(os.path.join(fixture, 'case.step'))},
        {'path': 'fem-config/cable.cradl.json', 'sha256': checkpoints.sha256_file(config)},
        {'path': 'source/cradl_strength.py', 'sha256': checkpoints.sha256_file(source)},
    ], key=lambda item: item['path'])
    legacy_payload = {
        'schema_version': checkpoints.SCHEMA_VERSION,
        'commit_sha': 'abc123',
        'runtime': runtime,
        'inputs': legacy_entries,
    }
    legacy_fingerprint = hashlib.sha256(json.dumps(
        legacy_payload, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    check('diagnostic inventory preserves the exact prior version-1 aggregate fingerprint',
          fingerprint == legacy_fingerprint)
    inventory = checkpoints.input_inventory(
        fixture, config, source_paths, 'abc123', runtime)
    inventory_again = checkpoints.input_inventory(
        fixture, config, source_paths, 'abc123', runtime)
    inventory_by_path = {item['path']: item for item in inventory['inputs']}
    check('per-file input inventory is deterministic and retains the aggregate identity',
          inventory == inventory_again and inventory['fingerprint'] == fingerprint
          and checkpoints.input_fingerprint(
              fixture, config, source_paths, 'abc123', runtime) == fingerprint)
    check('per-file inventory is sorted and records fixture, config and source provenance',
          list(inventory_by_path) == sorted(inventory_by_path)
          and set(inventory_by_path) == {
              'fixture/case.step', 'fem-config/cable.cradl.json',
              'source/cradl_strength.py'})
    check('diagnostic inventory preserves the original generated-report exclusions',
          'fixture/strength.json' not in inventory_by_path
          and 'fixture/strength.level-2.json' not in inventory_by_path)
    check('per-file inventory records exact byte sizes and SHA-256 digests',
          inventory_by_path['fixture/case.step']['size_bytes'] == len(b'case geometry')
          and inventory_by_path['fixture/case.step']['sha256']
          == checkpoints.sha256_file(os.path.join(fixture, 'case.step'))
          and inventory_by_path['fem-config/cable.cradl.json']['size_bytes']
          == os.path.getsize(config)
          and inventory_by_path['source/cradl_strength.py']['sha256']
          == checkpoints.sha256_file(source))
    profile = checkpoints.level_profile(1)
    check('CI profile values remain pinned to the test mesh schedule',
          abs(profile['global_size_mm'] - 1.28) < 1e-12
          and abs(profile['patch_size_mm'] - 0.45) < 1e-12
          and abs(profile['tunnel_size_mm'] - 0.2) < 1e-12, str(profile))
    report_path = os.path.join(checkpoint_dir, 'strength.level-1.json')
    with open(report_path, 'w', encoding='utf-8') as stream:
        json.dump(sample_report(), stream, sort_keys=True)
    manifest = checkpoints.make_manifest(
        report_path, 1, 'abc123', '9001', profile, fingerprint)
    with open(os.path.join(checkpoint_dir, 'checkpoint.json'), 'w', encoding='utf-8') as stream:
        json.dump(manifest, stream)
    expected = {
        'commit_sha': 'abc123',
        'run_id': '9001',
        'level': 1,
        'profile': profile,
        'input_fingerprint': fingerprint,
    }
    restored_path, restored_report = checkpoints.load_checkpoint(checkpoint_dir, expected)
    check('complete checkpoint restores after identity, profile and checksum validation',
          os.path.isfile(restored_path) and restored_report == sample_report())
    with open(os.path.join(fixture, 'case.step'), 'ab') as stream:
        stream.write(b' changed')
    changed_input = checkpoints.input_fingerprint(
        fixture, config, source_paths, 'abc123', runtime)
    try:
        checkpoints.load_checkpoint(checkpoint_dir, dict(expected, input_fingerprint=changed_input))
        stale_rejected = False
    except ValueError:
        stale_rejected = True
    check('checkpoint from different regenerated geometry is rejected', stale_rejected)
    with open(report_path, 'a', encoding='utf-8') as stream:
        stream.write(' ')
    try:
        checkpoints.load_checkpoint(checkpoint_dir, expected)
        checksum_rejected = False
    except ValueError:
        checksum_rejected = True
    check('modified or partial strength JSON is rejected by checksum', checksum_rejected)
    with open(report_path, 'w', encoding='utf-8') as stream:
        json.dump(sample_report(), stream, sort_keys=True)
    manifest['complete'] = False
    with open(os.path.join(checkpoint_dir, 'checkpoint.json'), 'w', encoding='utf-8') as stream:
        json.dump(manifest, stream)
    try:
        checkpoints.load_checkpoint(checkpoint_dir, expected)
        incomplete_rejected = False
    except ValueError:
        incomplete_rejected = True
    check('checkpoint without completed marker is rejected', incomplete_rejected)
    try:
        checkpoints.level_profile(3)
        invalid_level_rejected = False
    except ValueError:
        invalid_level_rejected = True
    check('unsupported refinement levels cannot be checkpointed', invalid_level_rejected)

sys.exit(1 if failures else 0)
