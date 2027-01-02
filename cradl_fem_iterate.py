#!/usr/bin/env python3
"""Atomic, identity-checked LGMRES iterate snapshots for interrupted FEM solves.

Only the current solution and LGMRES augmentation directions are persisted. The
mesh, condensed sparse system, and AMG hierarchy are rebuilt on resume; an exact
fingerprint of the rebuilt condensed matrix and right-hand side is required.
"""
import hashlib
import json
import math
import os
import re

SCHEMA_VERSION = 1
CHECKPOINT_TYPE = 'lgmres-iterate'
MANIFEST_FILE = 'checkpoint.json'
PAYLOAD_PATTERN = re.compile(r'^iterate-cycle-([0-9]{6})[.]npz$')


def should_report_outer_cycle(completed_outer_cycles, resumed_outer_cycles):
    """Keep early LGMRES progress visible, then report each fifth completed cycle."""
    for label, value in (('completed', completed_outer_cycles), ('resumed', resumed_outer_cycles)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError('LGMRES %s outer-cycle count is invalid' % label)
    return (completed_outer_cycles <= 5
            or completed_outer_cycles <= resumed_outer_cycles + 2
            or completed_outer_cycles % 5 == 0)


def should_checkpoint_outer_cycle(completed_outer_cycles, resumed_outer_cycles):
    """Persist the first five cycles, two new cycles after each restore, then every fifth."""
    if (isinstance(completed_outer_cycles, bool) or not isinstance(completed_outer_cycles, int)
            or isinstance(resumed_outer_cycles, bool) or not isinstance(resumed_outer_cycles, int)
            or completed_outer_cycles < 0 or resumed_outer_cycles < 0):
        raise ValueError('LGMRES outer-cycle counts are invalid')
    return (completed_outer_cycles > resumed_outer_cycles
            and should_report_outer_cycle(completed_outer_cycles, resumed_outer_cycles))


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _digest_array(digest, label, values):
    import numpy as np
    array = np.asarray(values)
    if not array.flags.c_contiguous:
        array = np.ascontiguousarray(array)
    digest.update(label.encode('utf-8'))
    digest.update(array.dtype.str.encode('ascii'))
    digest.update(json.dumps(list(array.shape), separators=(',', ':')).encode('ascii'))
    digest.update(memoryview(array).cast('B'))


def system_fingerprint(matrix, rhs):
    """Hash the exact canonical CSR matrix and RHS, without copying canonical data."""
    import numpy as np
    if not callable(getattr(matrix, 'tocsr', None)):
        raise TypeError('restart fingerprint requires a SciPy sparse matrix')
    csr = matrix.tocsr(copy=False)
    if (getattr(csr, 'format', None) != 'csr'
            or not getattr(csr, 'has_sorted_indices', False)
            or not getattr(csr, 'has_canonical_format', False)):
        csr = matrix.tocsr(copy=True)
        csr.sum_duplicates()
        csr.sort_indices()
    vector = np.asarray(rhs)
    if vector.ndim == 2 and vector.shape[1] == 1:
        vector = vector.reshape(-1)
    if vector.ndim != 1:
        raise ValueError('restart right-hand side must be one-dimensional')
    digest = hashlib.sha256()
    digest.update(json.dumps({
        'shape': list(csr.shape),
        'format': 'csr',
        'dtype': np.dtype(csr.dtype).str,
    }, sort_keys=True, separators=(',', ':')).encode('utf-8'))
    _digest_array(digest, 'indptr', csr.indptr)
    _digest_array(digest, 'indices', csr.indices)
    _digest_array(digest, 'data', csr.data)
    _digest_array(digest, 'rhs', vector)
    return digest.hexdigest()


def validate_checkpoint(checkpoint_dir, expected=None, attempt_before=None):
    """Validate manifest identity and payload checksum without loading NumPy arrays."""
    manifest_path = os.path.join(checkpoint_dir, MANIFEST_FILE)
    with open(manifest_path, encoding='utf-8') as stream:
        manifest = json.load(stream)
    if not isinstance(manifest, dict) or manifest.get('schema_version') != SCHEMA_VERSION:
        raise ValueError('unknown FEM iterate checkpoint schema')
    if manifest.get('checkpoint_type') != CHECKPOINT_TYPE or manifest.get('complete') is not True:
        raise ValueError('FEM iterate checkpoint is not complete or has the wrong type')
    payload_name = manifest.get('checkpoint_file')
    if not isinstance(payload_name, str) or not PAYLOAD_PATTERN.fullmatch(payload_name):
        raise ValueError('FEM iterate checkpoint filename is unexpected')
    if expected:
        for key, value in expected.items():
            if manifest.get(key) != value:
                raise ValueError('FEM iterate checkpoint %s does not match this run' % key)
    attempt = manifest.get('attempt')
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise ValueError('FEM iterate checkpoint attempt is missing or invalid')
    if attempt_before is not None:
        if (isinstance(attempt_before, bool) or not isinstance(attempt_before, int)
                or attempt >= attempt_before):
            raise ValueError('FEM iterate checkpoint is not from an earlier attempt')
    level = manifest.get('level')
    if isinstance(level, bool) or not isinstance(level, int) or level not in (0, 1, 2):
        raise ValueError('FEM iterate checkpoint level is missing or invalid')
    cycles = manifest.get('completed_outer_cycles')
    if isinstance(cycles, bool) or not isinstance(cycles, int) or cycles <= 0:
        raise ValueError('FEM iterate checkpoint has no completed outer cycles')
    solver = manifest.get('solver')
    if not isinstance(solver, dict) or solver.get('method') != 'lgmres':
        raise ValueError('FEM iterate checkpoint has no LGMRES solver identity')
    inner_m = solver.get('inner_m')
    outer_k = solver.get('outer_k')
    if isinstance(inner_m, bool) or not isinstance(inner_m, int) or inner_m <= 0:
        raise ValueError('FEM iterate checkpoint inner_m is invalid')
    if isinstance(outer_k, bool) or not isinstance(outer_k, int) or outer_k < 0:
        raise ValueError('FEM iterate checkpoint outer_k is invalid')
    inner_iterations = manifest.get('inner_iterations_used')
    if (isinstance(inner_iterations, bool) or not isinstance(inner_iterations, int)
            or inner_iterations != cycles * inner_m):
        raise ValueError('FEM iterate checkpoint inner-iteration accounting is inconsistent')
    count = manifest.get('outer_v_count')
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 3:
        raise ValueError('FEM iterate checkpoint has an invalid LGMRES augmentation count')
    if count > outer_k:
        raise ValueError('FEM iterate checkpoint exceeds the configured outer_k')
    fingerprint = manifest.get('matrix_rhs_fingerprint')
    if not isinstance(fingerprint, str) or len(fingerprint) != 64 or any(
            character not in '0123456789abcdef' for character in fingerprint):
        raise ValueError('FEM iterate checkpoint system fingerprint is invalid')
    vector_size = manifest.get('vector_size')
    if isinstance(vector_size, bool) or not isinstance(vector_size, int) or vector_size <= 0:
        raise ValueError('FEM iterate checkpoint vector size is invalid')
    residual = manifest.get('true_relative_residual')
    if (isinstance(residual, bool) or not isinstance(residual, (int, float))
            or not math.isfinite(float(residual)) or residual < 0):
        raise ValueError('FEM iterate checkpoint true residual is invalid')
    checksum = manifest.get('checkpoint_sha256')
    if not isinstance(checksum, str) or len(checksum) != 64 or any(
            character not in '0123456789abcdef' for character in checksum):
        raise ValueError('FEM iterate checkpoint payload checksum is invalid')
    if manifest.get('outer_v_products_stored') is not False:
        raise ValueError('FEM iterate checkpoint product-storage mode is unsupported')
    path = os.path.join(checkpoint_dir, payload_name)
    if not os.path.isfile(path):
        raise ValueError('FEM iterate checkpoint payload is missing')
    if sha256_file(path) != manifest.get('checkpoint_sha256'):
        raise ValueError('FEM iterate checkpoint payload checksum mismatch')
    return manifest


def write_checkpoint(checkpoint_dir, solution, outer_v, metadata, solver,
                     system_hash, completed_outer_cycles, true_relative_residual):
    """Atomically persist one complete outer-iteration boundary."""
    import numpy as np
    required = ('commit_sha', 'run_id', 'attempt', 'level', 'profile',
                'input_fingerprint', 'runtime_signature')
    if not isinstance(metadata, dict) or any(key not in metadata for key in required):
        raise ValueError('FEM iterate checkpoint identity metadata is incomplete')
    if not isinstance(solver, dict) or solver.get('method') != 'lgmres':
        raise ValueError('FEM iterate checkpoint requires the configured LGMRES solver')
    inner_m = solver.get('inner_m')
    outer_k = solver.get('outer_k')
    if (isinstance(inner_m, bool) or not isinstance(inner_m, int) or inner_m <= 0
            or isinstance(outer_k, bool) or not isinstance(outer_k, int) or outer_k < 0):
        raise ValueError('FEM iterate checkpoint has invalid LGMRES dimensions')
    if (isinstance(completed_outer_cycles, bool) or not isinstance(completed_outer_cycles, int)
            or completed_outer_cycles <= 0):
        raise ValueError('FEM iterate checkpoint must contain completed outer cycles')
    if (isinstance(true_relative_residual, bool)
            or not isinstance(true_relative_residual, (int, float))
            or not np.isfinite(float(true_relative_residual)) or true_relative_residual < 0):
        raise ValueError('FEM iterate checkpoint true residual is invalid')
    if not isinstance(system_hash, str) or len(system_hash) != 64:
        raise ValueError('FEM iterate checkpoint system fingerprint is invalid')

    x = np.asarray(solution)
    if x.ndim != 1 or not np.issubdtype(x.dtype, np.number) or not np.isfinite(x).all():
        raise ValueError('FEM iterate checkpoint solution is not a finite numeric vector')
    if not isinstance(outer_v, list) or len(outer_v) > outer_k:
        raise ValueError('FEM iterate checkpoint augmentation vectors exceed outer_k')

    arrays = {'x': np.ascontiguousarray(x)}
    for index, pair in enumerate(outer_v):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError('FEM iterate checkpoint augmentation entry is malformed')
        vector = np.asarray(pair[0])
        if (vector.shape != x.shape or not np.issubdtype(vector.dtype, np.number)
                or not np.isfinite(vector).all()):
            raise ValueError('FEM iterate checkpoint augmentation vector is invalid')
        # LGMRES accepts (v, None) and recomputes A @ v. Omitting the product halves
        # snapshot size while preserving augmentation directions and solver behavior.
        arrays['outer_v_%d_v' % index] = np.ascontiguousarray(vector)

    os.makedirs(checkpoint_dir, exist_ok=True)
    payload_name = 'iterate-cycle-%06d.npz' % completed_outer_cycles
    payload_path = os.path.join(checkpoint_dir, payload_name)
    temporary_path = payload_path + '.tmp'
    try:
        with open(temporary_path, 'wb') as stream:
            np.savez(stream, **arrays)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, payload_path)
    finally:
        try:
            os.remove(temporary_path)
        except FileNotFoundError:
            pass

    manifest = dict(metadata)
    manifest.update({
        'schema_version': SCHEMA_VERSION,
        'checkpoint_type': CHECKPOINT_TYPE,
        'complete': True,
        'checkpoint_file': payload_name,
        'checkpoint_sha256': sha256_file(payload_path),
        'matrix_rhs_fingerprint': system_hash,
        'solver': dict(solver),
        'vector_size': int(x.size),
        'vector_dtype': x.dtype.str,
        'completed_outer_cycles': completed_outer_cycles,
        'inner_iterations_used': completed_outer_cycles * inner_m,
        'true_relative_residual': float(true_relative_residual),
        'outer_v_count': len(outer_v),
        'outer_v_products_stored': False,
    })
    manifest_path = os.path.join(checkpoint_dir, MANIFEST_FILE)
    temporary_manifest = manifest_path + '.tmp'
    try:
        with open(temporary_manifest, 'w', encoding='utf-8') as stream:
            json.dump(manifest, stream, indent=2, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_manifest, manifest_path)
    finally:
        try:
            os.remove(temporary_manifest)
        except FileNotFoundError:
            pass
    return manifest


def load_checkpoint(checkpoint_dir, expected, solver, system_hash, attempt_before=None):
    """Restore the solution and LGMRES augmentation directions after system verification."""
    import numpy as np
    manifest = validate_checkpoint(
        checkpoint_dir, expected=expected, attempt_before=attempt_before)
    if manifest.get('solver') != solver:
        raise ValueError('FEM iterate checkpoint solver settings do not match')
    if manifest.get('matrix_rhs_fingerprint') != system_hash:
        raise ValueError('FEM iterate checkpoint condensed system fingerprint does not match')
    payload_path = os.path.join(checkpoint_dir, manifest['checkpoint_file'])
    with np.load(payload_path, allow_pickle=False) as saved:
        if 'x' not in saved.files:
            raise ValueError('FEM iterate checkpoint has no solution vector')
        x = np.array(saved['x'], copy=True)
        if (x.ndim != 1 or x.size != manifest.get('vector_size')
                or x.dtype.str != manifest.get('vector_dtype') or not np.isfinite(x).all()):
            raise ValueError('FEM iterate checkpoint solution vector failed validation')
        outer_v = []
        for index in range(manifest['outer_v_count']):
            vector_key = 'outer_v_%d_v' % index
            if vector_key not in saved.files:
                raise ValueError('FEM iterate checkpoint augmentation vector is missing')
            vector = np.array(saved[vector_key], copy=True)
            if vector.shape != x.shape or not np.isfinite(vector).all():
                raise ValueError('FEM iterate checkpoint augmentation state failed validation')
            outer_v.append((vector, None))
    return {
        'solution': x,
        'outer_v': outer_v,
        'completed_outer_cycles': manifest['completed_outer_cycles'],
        'true_relative_residual': manifest['true_relative_residual'],
        'manifest': manifest,
    }
