#!/usr/bin/env python3
"""Linux process, system and cgroup memory telemetry for expensive FEM stages.

The cgroup path is discovered from /proc/self/cgroup and /proc/self/mountinfo.
No third-party dependency is required; unavailable counters remain explicitly null.
"""
import os
import re


def _read(path):
    try:
        with open(path, encoding='utf-8') as stream:
            return stream.read()
    except OSError:
        return None


def _unescape_mount_field(value):
    return re.sub(r'\\([0-7]{3})',
                  lambda match: chr(int(match.group(1), 8)), value)


def _process_memory(path):
    result = {'rss_bytes': None, 'peak_rss_bytes': None, 'swap_bytes': None}
    content = _read(path)
    if content is None:
        return result
    names = {
        'VmRSS': 'rss_bytes',
        'VmHWM': 'peak_rss_bytes',
        'VmSwap': 'swap_bytes',
    }
    for line in content.splitlines():
        key, separator, value = line.partition(':')
        if not separator or key not in names:
            continue
        fields = value.split()
        if not fields:
            continue
        try:
            amount = int(fields[0])
        except ValueError:
            continue
        if len(fields) > 1 and fields[1].lower() == 'kb':
            amount *= 1024
        result[names[key]] = amount
    return result


def _system_memory(path):
    result = {'available_bytes': None, 'total_bytes': None, 'swap_free_bytes': None}
    content = _read(path)
    if content is None:
        return result
    names = {
        'MemAvailable': 'available_bytes',
        'MemTotal': 'total_bytes',
        'SwapFree': 'swap_free_bytes',
    }
    for line in content.splitlines():
        key, separator, value = line.partition(':')
        if not separator or key not in names:
            continue
        fields = value.split()
        if not fields:
            continue
        try:
            amount = int(fields[0])
        except ValueError:
            continue
        if len(fields) > 1 and fields[1].lower() == 'kb':
            amount *= 1024
        result[names[key]] = amount
    return result


def _cgroup_memberships(path):
    content = _read(path)
    if content is None:
        return []
    memberships = []
    for line in content.splitlines():
        fields = line.split(':', 2)
        if len(fields) != 3:
            continue
        hierarchy, controllers, group_path = fields
        memberships.append({
            'version': 2 if hierarchy == '0' and not controllers else 1,
            'controllers': tuple(item for item in controllers.split(',') if item),
            'path': group_path,
        })
    return memberships


def _mounts(path):
    content = _read(path)
    if content is None:
        return []
    result = []
    for line in content.splitlines():
        before, separator, after = line.partition(' - ')
        if not separator:
            continue
        fields = before.split()
        filesystem = after.split()
        if len(fields) < 6 or len(filesystem) < 3:
            continue
        result.append({
            'filesystem': filesystem[0],
            'root': os.path.normpath(_unescape_mount_field(fields[3])),
            'mountpoint': os.path.normpath(_unescape_mount_field(fields[4])),
            'options': ','.join(fields[5:]) + ',' + ','.join(filesystem[2:]),
        })
    return result


def _relative_group_path(group_path, mount_root):
    group_path = os.path.normpath(group_path)
    mount_root = os.path.normpath(mount_root)
    if mount_root == '/':
        return group_path.lstrip('/')
    if group_path == mount_root:
        return ''
    prefix = mount_root.rstrip('/') + '/'
    if group_path.startswith(prefix):
        return group_path[len(prefix):]
    return None


def _candidate_mounts(memberships, mounts, version):
    candidates = []
    for membership in memberships:
        if membership['version'] != version:
            continue
        for mount in mounts:
            if version == 2 and mount['filesystem'] != 'cgroup2':
                continue
            if version == 1:
                if mount['filesystem'] != 'cgroup' or 'memory' not in mount['options'].split(','):
                    continue
                if 'memory' not in membership['controllers']:
                    continue
            relative = _relative_group_path(membership['path'], mount['root'])
            if relative is None:
                continue
            target = os.path.normpath(os.path.join(mount['mountpoint'], relative))
            try:
                if os.path.commonpath((mount['mountpoint'], target)) != mount['mountpoint']:
                    continue
            except ValueError:
                continue
            candidates.append((len(mount['root']), membership, mount, target))
    return sorted(candidates, key=lambda item: item[0], reverse=True)


def _ancestor_directories(leaf, mountpoint):
    leaf = os.path.normpath(leaf)
    mountpoint = os.path.normpath(mountpoint)
    try:
        if os.path.commonpath((mountpoint, leaf)) != mountpoint:
            return []
    except ValueError:
        return []
    result = []
    current = leaf
    while True:
        result.append(current)
        if current == mountpoint:
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return result


def _integer_file(path, unlimited_tokens=('max', '')):
    content = _read(path)
    if content is None:
        return None
    value = content.strip()
    if value in unlimited_tokens:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _event_file(path):
    result = {}
    content = _read(path)
    if content is None:
        return result
    for line in content.splitlines():
        fields = line.split()
        if len(fields) != 2:
            continue
        try:
            result[fields[0]] = int(fields[1])
        except ValueError:
            continue
    return result


def _cgroup_node(directory, version):
    if version == 2:
        return {
            'path': directory,
            'current_bytes': _integer_file(os.path.join(directory, 'memory.current')),
            'peak_bytes': _integer_file(os.path.join(directory, 'memory.peak')),
            'limit_bytes': _integer_file(os.path.join(directory, 'memory.max')),
            'high_bytes': _integer_file(os.path.join(directory, 'memory.high')),
            'events': _event_file(os.path.join(directory, 'memory.events')),
            'events_local': _event_file(os.path.join(directory, 'memory.events.local')),
        }
    return {
        'path': directory,
        'current_bytes': _integer_file(os.path.join(directory, 'memory.usage_in_bytes')),
        'peak_bytes': _integer_file(os.path.join(directory, 'memory.max_usage_in_bytes')),
        'limit_bytes': _integer_file(os.path.join(directory, 'memory.limit_in_bytes')),
        'high_bytes': None,
        'events': {},
        'events_local': {'failcnt': _integer_file(os.path.join(directory, 'memory.failcnt'))}
                        if _integer_file(os.path.join(directory, 'memory.failcnt')) is not None else {},
    }


def _cgroup_memory(cgroup_path_file, mountinfo_path):
    memberships = _cgroup_memberships(cgroup_path_file)
    mounts = _mounts(mountinfo_path)
    failures = []
    for version in (2, 1):
        candidates = _candidate_mounts(memberships, mounts, version)
        for _, membership, mount, leaf in candidates:
            directories = _ancestor_directories(leaf, mount['mountpoint'])
            if not directories:
                continue
            chain = [_cgroup_node(directory, version) for directory in directories]
            if not any(any(node.get(key) is not None for key in
                           ('current_bytes', 'peak_bytes', 'limit_bytes', 'high_bytes'))
                       or node['events'] or node['events_local'] for node in chain):
                failures.append('matched cgroup mount but found no readable memory controller files at %s'
                                % leaf)
                continue
            finite_limits = [node['limit_bytes'] for node in chain
                             if isinstance(node.get('limit_bytes'), int) and node['limit_bytes'] > 0]
            effective_limit = min(finite_limits) if finite_limits else None
            return {
                'version': version,
                'path': membership['path'],
                'mountpoint': mount['mountpoint'],
                'mount_root': mount['root'],
                'current_bytes': next((node['current_bytes'] for node in chain
                                       if node['current_bytes'] is not None), None),
                'peak_bytes': max((node['peak_bytes'] for node in chain
                                   if node['peak_bytes'] is not None), default=None),
                'limit_bytes': effective_limit,
                'chain': chain,
                'discovery_error': None,
            }
    detail = '; '.join(failures) if failures else (
        'no matching cgroup memory mount for /proc/self/cgroup membership')
    return {
        'version': None, 'path': None, 'mountpoint': None, 'mount_root': None,
        'current_bytes': None, 'peak_bytes': None, 'limit_bytes': None,
        'chain': [], 'discovery_error': detail,
    }


def memory_metrics(proc_status_path='/proc/self/status',
                   cgroup_path_path='/proc/self/cgroup',
                   mountinfo_path='/proc/self/mountinfo',
                   meminfo_path='/proc/meminfo'):
    """Return process, host-visible memory and discovered cgroup memory metrics."""
    process = _process_memory(proc_status_path)
    system = _system_memory(meminfo_path)
    cgroup = _cgroup_memory(cgroup_path_path, mountinfo_path)
    event_counters = {}
    for node in cgroup['chain']:
        for source in ('events', 'events_local'):
            for name, value in node[source].items():
                event_counters['%s:%s:%s' % (node['path'], source, name)] = value
    return {
        'process_rss_bytes': process['rss_bytes'],
        'process_peak_rss_bytes': process['peak_rss_bytes'],
        'process_swap_bytes': process['swap_bytes'],
        'system_available_bytes': system['available_bytes'],
        'system_total_bytes': system['total_bytes'],
        'system_swap_free_bytes': system['swap_free_bytes'],
        'cgroup_current_bytes': cgroup['current_bytes'],
        'cgroup_peak_bytes': cgroup['peak_bytes'],
        'cgroup_limit_bytes': cgroup['limit_bytes'],
        'cgroup_version': cgroup['version'],
        'cgroup_path': cgroup['path'],
        'cgroup_mountpoint': cgroup['mountpoint'],
        'cgroup_chain': cgroup['chain'],
        'cgroup_events': event_counters,
        'cgroup_discovery_error': cgroup['discovery_error'],
    }
