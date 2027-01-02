#!/usr/bin/env python3
"""Focused tests for atomic, identity-checked LGMRES iterate checkpoints."""
import os
import sys
import tempfile
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import lgmres

import cradl_fem_iterate as iterate

failures = 0


def check(label, condition, detail=''):
    global failures
    print('%s %s %s' % ('ok  ' if condition else 'FAIL', label, detail), flush=True)
    failures += not condition


with tempfile.TemporaryDirectory(prefix='cradl-fem-iterate-test-') as temporary:
    matrix = csr_matrix(np.array([
        [4.0, 1.0, 0.0],
        [1.0, 3.0, 1.0],
        [0.0, 1.0, 2.0],
    ], dtype=np.float64))
    rhs = np.array([1.0, 2.0, 3.0], dtype=np.float64)
    solution = np.array([0.1, 0.2, 0.3], dtype=np.float64)
    outer_v = [
        (np.array([1.0, 0.0, 0.0]), np.array([4.0, 1.0, 0.0])),
        (np.array([0.0, 1.0, 0.0]), None),
    ]
    metadata = {
        'commit_sha': 'abc123',
        'run_id': '9001',
        'attempt': 1,
        'level': 1,
        'profile': {'global_size_mm': 1.28, 'patch_size_mm': 0.45, 'tunnel_size_mm': 0.2},
        'input_fingerprint': 'fixture-fingerprint',
        'runtime_signature': {'python': '3.x', 'scipy': 'test-version'},
    }
    solver = {
        'method': 'lgmres', 'rtol': 1e-9, 'atol': 0.0,
        'inner_m': 30, 'outer_k': 3, 'max_inner_iterations': 1500,
    }
    system_hash = iterate.system_fingerprint(matrix, rhs)
    manifest = iterate.write_checkpoint(
        temporary, solution, outer_v, metadata, solver, system_hash, 10, 4.0e-8)
    expected = {key: value for key, value in metadata.items() if key != 'attempt'}
    checked = iterate.validate_checkpoint(temporary, expected=expected, attempt_before=2)
    restored = iterate.load_checkpoint(
        temporary, expected, solver, system_hash, attempt_before=2)
    check('complete snapshot manifest and payload validate', checked == manifest)
    check('solution iterate restores exactly', np.array_equal(restored['solution'], solution))
    check('LGMRES augmentation directions restore with products safely marked for recomputation',
          len(restored['outer_v']) == 2
          and np.array_equal(restored['outer_v'][0][0], outer_v[0][0])
          and restored['outer_v'][0][1] is None
          and np.array_equal(restored['outer_v'][1][0], outer_v[1][0])
          and restored['outer_v'][1][1] is None)
    check('completed outer-cycle budget and true residual are preserved',
          restored['completed_outer_cycles'] == 10
          and restored['true_relative_residual'] == 4.0e-8
          and manifest['inner_iterations_used'] == 300)

    changed_matrix = matrix.copy()
    changed_matrix[0, 0] = 5.0
    changed_matrix_rejected = False
    try:
        iterate.load_checkpoint(
            temporary, expected, solver, iterate.system_fingerprint(changed_matrix, rhs),
            attempt_before=2)
    except ValueError:
        changed_matrix_rejected = True
    check('changed condensed matrix is rejected', changed_matrix_rejected)

    changed_rhs_rejected = False
    try:
        iterate.load_checkpoint(
            temporary, expected, solver,
            iterate.system_fingerprint(matrix, rhs + np.array([0.0, 0.0, 1.0])),
            attempt_before=2)
    except ValueError:
        changed_rhs_rejected = True
    check('changed right-hand side is rejected', changed_rhs_rejected)

    stale_identity_rejected = False
    try:
        iterate.validate_checkpoint(
            temporary, expected=dict(expected, commit_sha='different'), attempt_before=2)
    except ValueError:
        stale_identity_rejected = True
    check('different commit identity is rejected', stale_identity_rejected)

    same_attempt_rejected = False
    try:
        iterate.validate_checkpoint(temporary, expected=expected, attempt_before=1)
    except ValueError:
        same_attempt_rejected = True
    check('same-attempt snapshots cannot be resumed', same_attempt_rejected)

    with open(os.path.join(temporary, manifest['checkpoint_file']), 'ab') as stream:
        stream.write(b'corrupt')
    checksum_rejected = False
    try:
        iterate.validate_checkpoint(temporary, expected=expected)
    except ValueError:
        checksum_rejected = True
    check('truncated or modified iterate payload is rejected', checksum_rejected)

# Exercise the exact production snapshot cadence, including retries after only one
# or two new cycles. A fresh level is checkpointed before its fifth cycle; every
# retry advances the saved state even if it times out after two more cycles.
cadence_checks = [
    (0, 0, True, False),
    (1, 0, True, True),
    (2, 0, True, True),
    (5, 0, True, True),
    (6, 0, False, False),
    (10, 0, True, True),
    (5, 5, True, False),
    (6, 5, True, True),
    (7, 5, True, True),
    (8, 5, False, False),
    (10, 5, True, True),
    (7, 7, True, False),
    (8, 7, True, True),
    (9, 7, True, True),
    (10, 7, True, True),
]
for completed, resumed, report_expected, save_expected in cadence_checks:
    check('LGMRES cadence report=%d save=%d for completed=%d resumed=%d' % (
        report_expected, save_expected, completed, resumed),
        iterate.should_report_outer_cycle(completed, resumed) == report_expected
        and iterate.should_checkpoint_outer_cycle(completed, resumed) == save_expected)

# Exercise SciPy LGMRES's actual x0 + outer_v restart interface.
n = 80
diagonal = np.full(n, 4.0)
off_diagonal = np.full(n - 1, -0.7)
system = csr_matrix(np.diag(diagonal) + np.diag(off_diagonal, 1)
                    + np.diag(off_diagonal, -1))
load = np.linspace(1.0, 2.0, n)
full_solution, full_info = lgmres(
    system, load, rtol=1e-12, atol=0.0, maxiter=50,
    inner_m=8, outer_k=3)
partial_outer = []
partial_callback_solutions = []
partial_solution, partial_info = lgmres(
    system, load, rtol=1e-12, atol=0.0, maxiter=2,
    inner_m=8, outer_k=3, outer_v=partial_outer,
    callback=lambda current: partial_callback_solutions.append(np.array(current, copy=True)))
check('SciPy LGMRES callback marks each outer-cycle boundary',
      len(partial_callback_solutions) == 2
      and np.array_equal(partial_callback_solutions[0], np.zeros_like(load))
      and np.linalg.norm(partial_callback_solutions[1]) > 0.0,
      'callback_count=%d' % len(partial_callback_solutions))
check('partial LGMRES run leaves outstanding work at the simulated interruption',
      partial_info > 0, 'info=%s' % partial_info)
restart_dir = tempfile.mkdtemp(prefix='cradl-lgmres-restart-')
try:
    restart_meta = {
        'commit_sha': 'solver-test', 'run_id': '1', 'attempt': 1, 'level': 1,
        'profile': {'test': True}, 'input_fingerprint': 'solver-test',
        'runtime_signature': {'scipy': 'runtime'},
    }
    restart_solver = {
        'method': 'lgmres', 'rtol': 1e-12, 'atol': 0.0,
        'inner_m': 8, 'outer_k': 3, 'max_inner_iterations': 400,
    }
    restart_hash = iterate.system_fingerprint(system, load)
    iterate.write_checkpoint(
        restart_dir, partial_solution, partial_outer, restart_meta, restart_solver,
        restart_hash, 2, float(np.linalg.norm(load - system @ partial_solution)
                               / np.linalg.norm(load)))
    restored = iterate.load_checkpoint(
        restart_dir, {key: value for key, value in restart_meta.items() if key != 'attempt'},
        restart_solver, restart_hash, attempt_before=2)
    resumed_outer = restored['outer_v']
    resumed_solution, resumed_info = lgmres(
        system, load, x0=restored['solution'], rtol=1e-12, atol=0.0,
        maxiter=48, inner_m=8, outer_k=3, outer_v=resumed_outer)
    full_residual = np.linalg.norm(load - system @ full_solution) / np.linalg.norm(load)
    resumed_residual = np.linalg.norm(load - system @ resumed_solution) / np.linalg.norm(load)
    check('interrupted and resumed LGMRES reaches the same true-residual target',
          full_info == 0 and resumed_info == 0 and full_residual <= 1e-12
          and resumed_residual <= 1e-12,
          'full=%.3e resumed=%.3e' % (full_residual, resumed_residual))
    check('resumed LGMRES solution matches uninterrupted solution',
          np.linalg.norm(full_solution - resumed_solution) / np.linalg.norm(full_solution) <= 1e-10)
finally:
    shutil.rmtree(restart_dir, ignore_errors=True)

raise SystemExit(1 if failures else 0)
