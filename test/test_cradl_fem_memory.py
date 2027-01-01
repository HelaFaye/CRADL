#!/usr/bin/env python3
"""Synthetic cgroup v1/v2 and /proc parser tests for CRADL FEM memory telemetry."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from cradl_fem_memory import memory_metrics


fails = 0


def check(name, condition, detail=''):
    global fails
    print('%s %s %s' % ('ok  ' if condition else 'FAIL', name, detail))
    fails += not condition


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write(content)


with tempfile.TemporaryDirectory(prefix='cradl-memory-v2-') as root:
    proc = os.path.join(root, 'proc')
    mount = os.path.join(root, 'cgroup mount')
    leaf = os.path.join(mount, 'runner', 'job')
    parent = os.path.join(mount, 'runner')
    write(os.path.join(proc, 'status'), 'Name:\tpython\nVmRSS:\t4096 kB\nVmHWM:\t8192 kB\nVmSwap:\t512 kB\n')
    write(os.path.join(proc, 'cgroup'), '0::/runner/job\n')
    escaped_mount = mount.replace(' ', r'\040')
    write(os.path.join(proc, 'mountinfo'),
          '29 23 0:26 / %s rw,nosuid,nodev,noexec,relatime - cgroup2 cgroup rw\n' % escaped_mount)
    write(os.path.join(proc, 'meminfo'),
          'MemTotal:       32768000 kB\nMemAvailable:   8192000 kB\nSwapFree:        1024 kB\n')
    write(os.path.join(leaf, 'memory.current'), '2097152\n')
    write(os.path.join(leaf, 'memory.peak'), '3145728\n')
    write(os.path.join(leaf, 'memory.max'), '8388608\n')
    write(os.path.join(leaf, 'memory.events'), 'low 0\nhigh 1\nmax 2\noom 3\noom_kill 4\n')
    write(os.path.join(leaf, 'memory.events.local'), 'low 0\nhigh 0\nmax 1\noom 1\noom_kill 1\n')
    write(os.path.join(parent, 'memory.current'), '4194304\n')
    write(os.path.join(parent, 'memory.max'), '6291456\n')
    write(os.path.join(parent, 'memory.events'), 'low 0\nhigh 2\nmax 2\noom 3\noom_kill 4\n')
    write(os.path.join(mount, 'memory.max'), 'max\n')
    metrics = memory_metrics(
        os.path.join(proc, 'status'), os.path.join(proc, 'cgroup'),
        os.path.join(proc, 'mountinfo'), os.path.join(proc, 'meminfo'))
    check('cgroup v2 mount is discovered from escaped mountinfo path',
          metrics['cgroup_version'] == 2 and metrics['cgroup_mountpoint'] == mount,
          str((metrics['cgroup_version'], metrics['cgroup_mountpoint'], metrics['cgroup_discovery_error'])))
    check('process RSS/HWM/swap and system available memory are parsed',
          metrics['process_rss_bytes'] == 4096 * 1024
          and metrics['process_peak_rss_bytes'] == 8192 * 1024
          and metrics['process_swap_bytes'] == 512 * 1024
          and metrics['system_available_bytes'] == 8192000 * 1024
          and metrics['system_total_bytes'] == 32768000 * 1024,
          str(metrics))
    check('cgroup current, peak and effective ancestor limit are discovered',
          metrics['cgroup_current_bytes'] == 2097152
          and metrics['cgroup_peak_bytes'] == 3145728
          and metrics['cgroup_limit_bytes'] == 6291456
          and len(metrics['cgroup_chain']) == 3,
          str(metrics))
    check('hierarchical and local OOM event counters are retained by path',
          metrics['cgroup_events'].get(leaf + ':events:oom_kill') == 4
          and metrics['cgroup_events'].get(leaf + ':events_local:oom_kill') == 1
          and metrics['cgroup_events'].get(parent + ':events:high') == 2,
          str(metrics['cgroup_events']))

with tempfile.TemporaryDirectory(prefix='cradl-memory-v1-') as root:
    proc = os.path.join(root, 'proc')
    mount = os.path.join(root, 'memory')
    leaf = os.path.join(mount, 'docker', 'job')
    write(os.path.join(proc, 'cgroup'), '5:cpu,memory:/docker/job\n')
    write(os.path.join(proc, 'mountinfo'),
          '30 23 0:27 / %s rw,relatime - cgroup cgroup rw,cpu,memory\n' % mount)
    write(os.path.join(leaf, 'memory.usage_in_bytes'), '1024\n')
    write(os.path.join(leaf, 'memory.max_usage_in_bytes'), '2048\n')
    write(os.path.join(leaf, 'memory.limit_in_bytes'), '4096\n')
    write(os.path.join(leaf, 'memory.failcnt'), '7\n')
    metrics = memory_metrics(
        cgroup_path_path=os.path.join(proc, 'cgroup'),
        mountinfo_path=os.path.join(proc, 'mountinfo'),
        proc_status_path=os.path.join(proc, 'missing-status'),
        meminfo_path=os.path.join(proc, 'missing-meminfo'))
    check('cgroup v1 memory controller mount and fail counter are discovered',
          metrics['cgroup_version'] == 1
          and metrics['cgroup_current_bytes'] == 1024
          and metrics['cgroup_peak_bytes'] == 2048
          and metrics['cgroup_limit_bytes'] == 4096
          and metrics['cgroup_events'].get(leaf + ':events_local:failcnt') == 7,
          str(metrics))

raise SystemExit(1 if fails else 0)
