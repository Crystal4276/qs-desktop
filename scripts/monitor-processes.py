#!/usr/bin/env python3
"""Short-lived /proc sampler and identity-checked signal sender. JSON on stdin/stdout."""
import json
import os
from pathlib import Path
import pwd
import shlex
import signal
import sys
import subprocess


def arguments(raw):
    args = raw.decode(errors='replace').rstrip('\0').split('\0')
    # Chromium rewrites its process title into a single argv slot.
    if len(args) == 1:
        try:
            return shlex.split(args[0])
        except ValueError:
            return []
    return args


def options(args):
    result = {}
    for i, arg in enumerate(args):
        if arg.startswith('--'):
            key, sep, value = arg.partition('=')
            result[key] = value if sep else (args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith('-') else '')
    return result


def executable(args):
    args = list(args)
    # Office web apps: dotfiles/webapps/open-file [file] -- <command>.
    if args and os.path.basename(args[0]) == 'open-file' and '--' in args:
        args = args[args.index('--') + 1:]
    if args and os.path.basename(args[0]) == 'env':
        args.pop(0)
        while args and ('=' in args[0] or args[0].startswith('-')):
            args.pop(0)
    return os.path.basename(args[0]) if args else ''


def snapshot():
    rows = []
    names = {}
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal() or int(path.name) == os.getpid():
            continue
        try:
            stat = (path / 'stat').read_text()
            left, right = stat.index('('), stat.rindex(')')
            fields = stat[right + 2:].split()
            if fields[0] == 'Z':
                continue
            uid = path.stat().st_uid
            if uid not in names:
                try:
                    names[uid] = pwd.getpwuid(uid).pw_name
                except KeyError:
                    names[uid] = str(uid)
            pid, start = int(path.name), fields[19]
            args = arguments((path / 'cmdline').read_bytes()) if uid == os.getuid() else []
            rows.append(dict(pid=pid, key=f'{pid}:{start}', start=start, ppid=int(fields[1]), uid=uid,
                             user=names[uid], name=stat[left + 1:right], ticks=int(fields[11]) + int(fields[12]),
                             memory=int(fields[21]) * os.sysconf('SC_PAGE_SIZE'), args=args))
        except (OSError, ValueError, IndexError):
            continue
    return rows


def identify(rows, entries, previous, windows=()):
    """Specific launch arguments outrank executable matches; ambiguity never merges apps."""
    by_exe = {}
    for idx, entry in enumerate(entries):
        args = entry.get('command', [])
        exe = executable(args)
        if not exe:
            continue
        flags = options(args)
        discriminants = tuple(k for k in ('--user-data-dir', '--class', '--name', '--app-id', '--app') if k in flags)
        # The URL may change (deep links); profile is the webapp identity.
        if '--user-data-dir' in flags:
            discriminants = ('--user-data-dir',)
        by_exe.setdefault(exe, []).append((idx, entry, flags, discriminants))
    current_uid = os.getuid()
    assigned = {}
    bypid = {p['pid']: p for p in rows}
    labels = {}
    proc_opts = {}
    proc_exe = {}
    for p in rows:
        if p['uid'] != current_uid:
            continue
        key = p['key']
        args = p['args']
        opts = options(args)
        exe = executable(args)
        proc_opts[key] = opts
        proc_exe[key] = exe
        # A worker's launch command must not make it an independent application.
        if '--type' in opts:
            continue
        pool_exe = by_exe.get(exe)
        pool_name = by_exe.get(p['name']) if p['name'] != exe else None
        if pool_exe or pool_name:
            has_profile_opt = '--app' in opts or '--app-id' in opts or '--user-data-dir' in opts
            best_score = -1
            best_id = None
            best_idx = None
            best_entry = None
            ambiguous = False
            for pool in (pool_exe, pool_name):
                if not pool:
                    continue
                for idx, entry, flags, discriminants in pool:
                    if discriminants:
                        if any(opts.get(k) != flags[k] for k in discriminants):
                            continue
                    elif has_profile_opt:
                        # Generic Chromium launcher cannot claim an unknown webapp/profile.
                        continue
                    score = len(discriminants)
                    if score > best_score:
                        best_score = score
                        best_id = entry['id']
                        best_idx = idx
                        best_entry = entry
                        ambiguous = False
                    elif score == best_score:
                        if entry['id'] != best_id:
                            ambiguous = True
                        elif idx < best_idx:
                            best_idx = idx
                            best_entry = entry
            if best_entry is not None and not ambiguous:
                assigned[key] = best_id
                labels[best_id] = best_entry['name']
        if key not in assigned and ('--app' in opts or '--app-id' in opts) and opts.get('--user-data-dir'):
            identity = 'profile:' + opts['--user-data-dir']
            assigned[key] = identity
            labels[identity] = 'Web app (' + os.path.basename(opts['--user-data-dir']) + ')'
    verified = windows is not None
    window_list = windows if verified else ()
    # Window PID is authoritative for wrappers (terminal server, Steam, scripts).
    if window_list:
        by_app_id = {}
        for entry in entries:
            id_key = entry['id'].removesuffix('.desktop').lower()
            by_app_id.setdefault(id_key, []).append(entry)
            cls_key = entry.get('startupClass', '').lower()
            if cls_key != id_key:
                by_app_id.setdefault(cls_key, []).append(entry)
        for window in window_list:
            p = bypid.get(window['pid'])
            if not p or p['uid'] != current_uid or p['key'] in assigned:
                continue
            app = window['appId']
            matches = by_app_id.get(app.lower(), ())
            identity = matches[0]['id'] if len(matches) == 1 else 'window:' + app
            assigned[p['key']] = identity
            labels[identity] = matches[0]['name'] if len(matches) == 1 else app
    # Crash handlers may be reparented before the very first sample.
    profiles = {}
    default_chromium_profile = str(Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'chromium')
    for p in rows:
        key = p['key']
        if key not in assigned:
            continue
        profile = proc_opts[key].get('--user-data-dir')
        if not profile and proc_exe[key] == 'chromium':
            profile = default_chromium_profile
        if profile:
            profiles[profile] = assigned[key]
    if profiles:
        profile_prefixes = [(profile.rstrip('/') + '/', identity) for profile, identity in profiles.items()]
        for p in rows:
            key = p['key']
            if p['uid'] != current_uid or key in assigned:
                continue
            opts = proc_opts[key]
            udir = opts.get('--user-data-dir')
            db = opts.get('--database', '')
            if not udir and not db:
                continue
            matches = set()
            if udir in profiles:
                matches.add(profiles[udir])
            if db:
                for prefix, identity in profile_prefixes:
                    if db.startswith(prefix):
                        matches.add(identity)
            if len(matches) == 1:
                assigned[key] = matches.pop()
    # Recover known orphans, preserving start time as part of their identity.
    for p in rows:
        key = p['key']
        old = previous.get(key)
        if old and p['uid'] == current_uid and key not in assigned:
            assigned[key] = old['id']
            labels.setdefault(old['id'], old['name'])
    def owner(p, seen):
        key = p['key']
        if key in assigned:
            return assigned[key]
        if key in seen or p['uid'] != current_uid:
            return None
        parent = bypid.get(p['ppid'])
        result = owner(parent, seen | {key}) if parent else None
        if result:
            assigned[key] = result
        return result
    for p in rows:
        owner(p, set())
    groups = {}
    for p in rows:
        key = p['key']
        identity = assigned.get(key)
        if not identity:
            continue
        group = groups.setdefault(identity, dict(id=identity, name=labels[identity], members=[], roots=[]))
        group['members'].append(key)
        parent = bypid.get(p['ppid'])
        if not parent or assigned.get(parent['key']) != identity:
            group['roots'].append(key)
    window_apps = {}
    for window in window_list:
        window_apps.setdefault(window['pid'], set()).add(window['appId'])
    shared_pids = {pid for pid, apps in window_apps.items() if len(apps) > 1}
    for group in groups.values():
        group['blocked'] = any(int(key.split(':')[0]) in shared_pids for key in group['members'])
        group['sharingUnverified'] = not verified
    return list(groups.values())


def send_one(member, force):
    pid, start = member.split(':')
    fd = os.pidfd_open(int(pid))
    try:
        path = Path('/proc') / pid
        if path.stat().st_uid != os.getuid() or path.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19] != start:
            raise PermissionError('Process identity changed')
        signal.pidfd_send_signal(fd, signal.SIGKILL if force else signal.SIGTERM)
    finally:
        os.close(fd)


def stop(request, rows, groups, windows_verified=True):
    allowed = {p['key'] for p in rows if p['uid'] == os.getuid()}
    targets = set(request['members']) & allowed
    if request.get('application'):
        if not windows_verified:
            return ['Unable to verify whether processes are shared across applications; grouped termination is unavailable']
        group = next((g for g in groups if g['id'] == request['application']), None)
        if group and group.get('sharingUnverified'):
            return ['Unable to verify whether processes are shared across applications; grouped termination is unavailable']
        if group and group.get('blocked'):
            return ['This process hosts multiple applications; grouped termination is unavailable']
        targets &= set(group['members']) if group else set()
        if group:
            bykey = {p['key']: p for p in rows}
            bypid = {p['pid']: p for p in rows}
            roots = set(request['roots'])
            # Fresh descendants of confirmed roots, excluding newly launched instances.
            for key in group['members']:
                p, seen = bykey[key], set()
                while p and p['key'] not in seen:
                    if p['key'] in roots:
                        targets.add(key)
                        break
                    seen.add(p['key'])
                    p = bypid.get(p['ppid'])
    errors = []
    for key in sorted(targets, key=lambda k: k in request.get('roots', [])):
        try:
            send_one(key, request.get('force', False))
        except ProcessLookupError:
            pass
        except OSError as error:
            errors.append(f'{key.split(":")[0]}: {error.strerror or str(error)}')
    return errors


def windows(request):
    if os.environ.get('SWAYSOCK'):
        try:
            result = subprocess.run(['swaymsg', '-t', 'get_tree', '-r'], capture_output=True, timeout=2, check=True)
            tree = json.loads(result.stdout)
            if not isinstance(tree, dict):
                return None
            found = []
            def walk(node):
                if not isinstance(node, dict):
                    return
                app = node.get('app_id') or (node.get('window_properties') or {}).get('class')
                if app and node.get('pid'):
                    found.append(dict(pid=node['pid'], appId=app))
                for child in (node.get('nodes') or []) + (node.get('floating_nodes') or []):
                    walk(child)
            walk(tree)
            return found
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            return None
    provided = request.get('windows', [])
    return provided if isinstance(provided, list) else None


def cpu_total(text):
    # guest/guest_nice are subsets of user/nice, not additional elapsed time.
    return sum(map(int, text.splitlines()[0].split()[1:9]))


def main():
    request = json.load(sys.stdin)
    rows = snapshot()
    win = windows(request)
    groups = identify(rows, request.get('entries', []), request.get('previous', {}), win)
    if request.get('action') == 'stop':
        print(json.dumps(dict(errors=stop(request, rows, groups, windows_verified=win is not None))))
    else:
        total = cpu_total(Path('/proc/stat').read_text())
        # Raw arguments never leave the helper.
        print(json.dumps(dict(total=total, windowsVerified=win is not None,
                              processes=[{k: v for k, v in p.items() if k != 'args'} for p in rows],
                              applications=groups)))


if __name__ == '__main__':
    main()
