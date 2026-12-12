#!/usr/bin/env python3
"""Coding agent subscription limits as NDJSON on stdout (services/AgentUsage.qml).

    agent-usage.py [claude|codex|agy|grok ...]   (default: all four in parallel)

Sources from Omarchy (basecamp/omarchy, MIT, bin/omarchy-agent-usage-*). Codex and Antigravity
use their CLI; Claude Code and Grok read their saved token (never written or refreshed) and send
it only to its own host, refusing redirects.
"""
import base64, json, math, os, select, shutil, signal, subprocess, sys, tempfile, threading, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

NAMES = {'claude': 'Claude', 'codex': 'Codex', 'agy': 'Antigravity', 'grok': 'Grok'}
HOSTS = {'claude': 'https://api.anthropic.com', 'grok': 'https://cli-chat-proxy.grok.com'}
PAID_CLAUDE = {'pro', 'max', 'team', 'enterprise'}
# Plan names as Codex's /status displays them (team -> Business, business -> Enterprise; Omarchy).
CODEX_PLANS = {'free': 'Free', 'go': 'Go', 'plus': 'Plus', 'pro': 'Pro', 'prolite': 'Pro 100', 'promax': 'Pro 500',
               'team': 'Business', 'business': 'Enterprise', 'enterprise': 'Enterprise', 'edu': 'Edu'}
NETWORK = ('no such host', 'timeout', 'timed out', 'network', 'connection refused', 'dial tcp', 'unreachable')
SIGNIN = ('unauthenticated', 'unauthorized', 'not authenticated', 'not logged in', 'authentication required',
          'login required', 'invalid_grant', '401', '403')

_lock, _out_lock = threading.Lock(), threading.Lock()
_children, _stopping, _opener = set(), False, None

class Failure(Exception): pass   # args = (status, help_text)
as_dict = lambda v: v if isinstance(v, dict) else {}

def host(agent):
    # Tests may redirect an agent to loopback only; tokens never go anywhere else.
    try:   # parsed, not a prefix: http://127.0.0.1:1@evil.example/ would reach evil.example
        u = urlsplit(os.environ.get(f'QS_AGENT_USAGE_{agent.upper()}_URL', ''))
        if u.scheme == 'http' and u.hostname == '127.0.0.1' and u.port and u.username is None:
            return f'http://127.0.0.1:{u.port}'
    except ValueError: pass
    return HOSTS[agent]

def read_json(path):
    try: return as_dict(json.loads(Path(path).read_text(encoding='utf-8')))
    except (OSError, ValueError): return {}

def number(value):
    if isinstance(value, bool): return None
    try:
        n = float(str(value).strip().rstrip('%'))
        return n if math.isfinite(n) else None
    except (TypeError, ValueError): return None

def parse_time(value):
    """Epoch (s or ms) or ISO timestamp -> UTC datetime, else None."""
    n = number(value)
    try:
        if n is not None: return datetime.fromtimestamp(n / 1000 if n >= 1e12 else n, timezone.utc)
        if value:
            dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (OSError, OverflowError, ValueError): pass
    return None

def limit(title, used, resets):
    dt = parse_time(resets)
    if dt and dt.timestamp() <= time.time():
        return {'title': title, 'percent': 0.0, 'resetsAt': ''}
    return {'title': title, 'percent': round(max(0.0, min(1.0, used)), 4), 'resetsAt': dt.isoformat() if dt else ''}

def classify(text):
    low = text.lower()
    return 'offline' if any(w in low for w in NETWORK) else 'signin' if any(w in low for w in SIGNIN) else 'unavailable'

def check_token(rec, path, token, expires, refresh_ok, cli, label, login_cmd=None):
    if not token: raise Failure('signin', f'Run `{cli}` to sign in.')
    if expires and expires.timestamp() <= time.time():
        if refresh_ok:   # the agent renews it only when used; AgentUsage.qml re-checks as soon as the file changes
            rec['watch'] = str(path)
            raise Failure('paused', f'Token expired: {label} renews it on its next use.')
        raise Failure('signin', f'Sign-in expired: run `{login_cmd or cli}`.')

def start_proc(cmd, **kw):
    with _lock:
        if _stopping: raise SystemExit(143)
        proc = subprocess.Popen(cmd, **kw)
        _children.add(proc)
        return proc

def stop_proc(proc):
    try:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    finally:
        with _lock: _children.discard(proc)

def get_json(agent, path, token, headers=None):
    global _opener
    import urllib.error, urllib.request
    with _lock:
        if _opener is None:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                redirect_request = lambda *a, **kw: None   # redirects would carry the token elsewhere
            _opener = urllib.request.build_opener(NoRedirect)
        opener = _opener
    req = urllib.request.Request(host(agent) + path, headers={
        'Authorization': f'Bearer {token}', 'Accept': 'application/json', **(headers or {})})
    name = NAMES[agent]
    try:
        with opener.open(req, timeout=10) as reply:
            data = json.loads(reply.read(1 << 20))
            if not isinstance(data, dict): raise ValueError
            return data
    except urllib.error.HTTPError as e:
        raise Failure(
            *('signin', f'{name} refused its saved sign-in: sign in again.') if e.code in (401, 403)
            else ('busy', f'{name} is rate limiting usage checks: try again later.') if e.code == 429
            else ('unavailable', f'{name} usage check answered status {e.code}.')) from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise Failure('offline', f'Could not reach {name}.') from e
    except (OSError, ValueError) as e:
        raise Failure('unavailable', f'{name} sent an answer that could not be read.') from e

def claude(rec):
    home = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    path = home / '.credentials.json'
    login = read_json(path).get('claudeAiOauth')
    if not isinstance(login, dict): return
    rec['ready'] = True
    plan, tier = str(login.get('subscriptionType') or ''), str(login.get('rateLimitTier') or '')
    mult = next((p for p in tier.split('_') if p.endswith('x') and p[:-1].isdigit()), '')
    rec['plan'] = ' '.join(filter(None, [plan[:1].upper() + plan[1:], mult]))
    low = plan.lower()
    rec['subscribed'] = False if low in ('', 'free') else True if low in PAID_CLAUDE else None
    if rec['subscribed'] is False: return
    refresh = parse_time(login.get('refreshTokenExpiresAt'))
    check_token(rec, path, str(login.get('accessToken') or ''), parse_time(login.get('expiresAt')),
                refresh is None or refresh.timestamp() > time.time(), 'claude', 'Claude Code', 'claude auth login')
    data = get_json('claude', '/api/oauth/usage', str(login['accessToken']), {'anthropic-beta': 'oauth-2025-04-20'})
    for key, title in (('five_hour', '5h'), ('seven_day', 'Week')):
        b = as_dict(data.get(key))
        used = number(b.get('utilization'))
        if used is not None and used >= 0:
            rec['limits'].append(limit(title, used / 100, b.get('resets_at')))

def codex(rec):
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    binary, auth = shutil.which('codex'), read_json(home / 'auth.json')
    if not binary or not (auth.get('tokens') or os.environ.get('CODEX_ACCESS_TOKEN')): return
    rec['ready'] = True

    def set_plan(plan):
        if isinstance(plan, str) and plan:
            key = plan.lower()
            rec['plan'], rec['subscribed'] = CODEX_PLANS.get(key, plan.capitalize()), key != 'free'

    try:   # unverified JWT payload: plan label only
        seg = str(auth['tokens']['id_token']).split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(seg + '=' * (-len(seg) % 4)))
        set_plan(as_dict(claims.get('https://api.openai.com/auth')).get('chatgpt_plan_type'))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError): pass
    if rec['subscribed'] is False: return

    proc = start_proc([binary, '-s', 'read-only', '-a', 'on-request', 'app-server'],
                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    pending, deadline = b'', time.monotonic() + 15

    def rpc(method, params=None, req_id=None):
        nonlocal pending
        msg = {'method': method, 'params': params or {}, **({'id': req_id} if req_id else {})}
        proc.stdin.write((json.dumps(msg) + '\n').encode())
        proc.stdin.flush()
        if not req_id: return None
        while True:   # raw reads: notifications may share a write with the reply (select misses buffered data)
            while b'\n' in pending:
                line, pending = pending.split(b'\n', 1)
                try: reply = json.loads(line)
                except ValueError: continue
                if isinstance(reply, dict) and reply.get('id') == req_id: return reply
            rem = deadline - time.monotonic()
            if rem <= 0 or not select.select([proc.stdout], [], [], rem)[0]:
                raise Failure('unavailable', f'Codex did not answer {method}.')
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk: raise Failure('unavailable', f'Codex exited before {method}.')
            pending += chunk

    try:
        rpc('initialize', {'clientInfo': {'name': 'qs-desktop', 'version': '1'}}, 1)
        rpc('initialized')
        answer = rpc('account/rateLimits/read', req_id=2)
    except OSError as e: raise Failure('unavailable', 'Codex exited before answering.') from e
    finally: stop_proc(proc)

    if isinstance(answer.get('error'), dict):
        msg = str(answer['error'].get('message') or 'no limits')[:200]
        raise Failure(classify(msg), f'Codex: {msg}')
    res = as_dict(answer.get('result'))
    bucket = as_dict(res.get('rateLimitsByLimitId')).get('codex') or res.get('rateLimits')
    if not isinstance(bucket, dict): raise Failure('unavailable', 'Codex answered without its limits.')
    set_plan(bucket.get('planType'))
    for w in (as_dict(bucket.get('primary')), as_dict(bucket.get('secondary'))):
        used, mins = number(w.get('usedPercent')), number(w.get('windowDurationMins'))
        if used is not None and mins:
            m = int(mins)
            title = {300: '5h', 10080: 'Week'}.get(m) or (f'{m // 1440}d' if m >= 1440 and m % 1440 == 0 else f'{max(1, round(m / 60))}h')
            rec['limits'].append(limit(title, used / 100, w.get('resetsAt')))

def keyring_ready():
    """True only if Secret Service is running and unlocked (avoids triggering a password prompt)."""
    def gdbus(dest, path, method, *args):
        try: return subprocess.run(['gdbus', 'call', '--session', '--dest', dest, '--object-path', path,
                                    '--method', method, *args], capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError): return ''
    return (gdbus('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus.NameHasOwner', 'org.freedesktop.secrets') == '(true,)'
            and gdbus('org.freedesktop.secrets', '/org/freedesktop/secrets/aliases/default',
                      'org.freedesktop.DBus.Properties.Get', 'org.freedesktop.Secret.Collection', 'Locked') == '(<false>,)')

def agy(rec):
    binary = shutil.which('agy')
    if not binary or not Path(os.environ.get('AGY_DIR') or Path.home() / '.gemini' / 'antigravity-cli').is_dir(): return
    rec['ready'] = True
    if not keyring_ready():   # without keyring, agy writes a marker and asks to sign in again
        raise Failure('unavailable', 'Keyring not running or locked: Antigravity was not asked.')
    true_bin = shutil.which('true') or '/usr/bin/true'
    with tempfile.TemporaryDirectory(prefix='qs-agy-') as no_browser:
        (Path(no_browser) / 'xdg-open').symlink_to(true_bin)
        env = {**os.environ, 'BROWSER': true_bin, 'PATH': no_browser + os.pathsep + os.environ.get('PATH', os.defpath)}
        proc = start_proc([binary, '-p', '/usage', '--output-format', 'json', '--log-file', '/dev/null'],
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try: stdout, stderr = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired as e: raise Failure('unavailable', 'Antigravity did not answer.') from e
        finally: stop_proc(proc)
    combined = stdout + stderr
    status = classify(combined)
    if (proc.returncode != 0 and status != 'unavailable') or 'authentication required' in combined.lower():
        st = status if proc.returncode != 0 and status != 'unavailable' else 'signin'
        raise Failure(st, 'Antigravity could not reach its service.' if st == 'offline' else 'Run `agy` to sign in.')
    try: data = as_dict(as_dict(json.loads(stdout)).get('command')).get('data')
    except ValueError as e: raise Failure('unavailable', 'Antigravity sent an answer that could not be read.') from e
    if proc.returncode != 0 or not isinstance(data, dict):
        raise Failure('unavailable', 'Antigravity usage check failed.')
    groups = [g for g in data.get('groups') or [] if isinstance(g, dict)]
    buckets = next((g.get('buckets') for g in groups if 'gemini' in str(g.get('displayName') or g.get('name') or '').lower()),
                   data.get('buckets') if not groups else None) or []
    windows = {}
    for b in buckets:
        if not isinstance(b, dict) or b.get('disabled') is True: continue
        rem, rst = number(b.get('remainingFraction', b.get('remaining_fraction'))), b.get('resetTime') or b.get('reset_time')
        used = (1.0 - rem) if rem is not None else (1.0 if rst else None)   # proto3 drops 0 remainingFraction
        if used is None: continue
        win = str(b.get('window') or '').lower()
        names = f"{b.get('bucketId') or b.get('id') or ''} {b.get('displayName') or b.get('name') or ''}".lower()
        key = '5h' if (win == '5h' or '5h' in names or 'five' in names) else 'Week' if (win == 'weekly' or 'week' in names) else None
        if key: windows[key] = limit(key, used, rst)
    rec['limits'] = [windows[k] for k in ('5h', 'Week') if k in windows]
    rec['subscribed'] = bool(rec['limits'])

def grok(rec):
    home = Path(os.environ.get('GROK_HOME') or Path.home() / '.grok')
    path = home / 'auth.json'
    login = next((v for v in read_json(path).values() if isinstance(v, dict)), None)
    if login is None: return
    rec['ready'] = True
    payload = read_json(home / 'settings_cache.json').get('payload') or {}
    try:
        payload = json.loads(payload) if isinstance(payload, str) else payload
        rec['plan'] = str(as_dict(as_dict(payload).get('settings')).get('subscription_tier_display') or '')
    except ValueError: pass
    if rec['plan']: rec['subscribed'] = 'free' not in rec['plan'].lower()
    if rec['subscribed'] is False: return
    exp = parse_time(login.get('expires_at'))
    check_token(rec, path, str(login.get('key') or ''), exp,
                bool(login.get('refresh_token')) and exp is not None and time.time() - exp.timestamp() < 30 * 86400,
                'grok login', 'Grok')
    token, money = str(login['key']), lambda v: number(v.get('val') or 0) if isinstance(v, dict) else number(v)
    credits = as_dict(get_json('grok', '/v1/billing?format=credits', token).get('config'))
    period, used = as_dict(credits.get('currentPeriod')), money(credits.get('creditUsagePercent'))
    if used is not None:
        rec['limits'].append(limit('Week' if 'WEEK' in str(period.get('type')) else 'Month', used / 100, period.get('end')))
    if (credits.get('isUnifiedBillingUser') is True or not rec['limits']) and not any(l['title'] == 'Month' for l in rec['limits']):
        try:
            monthly = as_dict(get_json('grok', '/v1/billing', token).get('config'))
            quota = money(monthly.get('monthlyLimit'))
            if quota and quota > 0:
                rec['limits'].append(limit('Month', (money(monthly.get('used')) or 0) / quota, monthly.get('billingPeriodEnd')))
        except Failure:
            if not rec['limits']: raise
    if rec['subscribed'] is None: rec['subscribed'] = bool(rec['limits'])

def run_one(agent):
    rec = {'id': agent, 'name': NAMES[agent], 'ready': False, 'subscribed': None, 'plan': '', 'status': '', 'help': '', 'limits': []}
    try:
        globals()[agent](rec)
        if rec['subscribed'] is None and rec['limits']: rec['subscribed'] = True
        if rec['ready'] and rec['subscribed'] is not False and not rec['limits']:
            raise Failure('unavailable', f'{NAMES[agent]} answered without its limits.')
    except Failure as f: rec.update(status=f.args[0], help=f.args[1], limits=[])
    except Exception as e: rec.update(status='unavailable', help=f'{NAMES[agent]} usage check failed ({type(e).__name__}).', limits=[])
    with _out_lock: print(json.dumps(rec), flush=True)

def main():
    def on_term(*_):
        global _stopping
        _stopping = True
        sys.exit(143)
    signal.signal(signal.SIGTERM, on_term)
    agents = sys.argv[1:] or list(NAMES)
    if any(a not in NAMES for a in agents):
        sys.exit(f'usage: {Path(sys.argv[0]).name} [{"|".join(NAMES)} ...]')
    if len(agents) == 1: return run_one(agents[0])
    threads = [threading.Thread(target=run_one, args=(a,), daemon=True) for a in agents]
    for t in threads: t.start()
    try:
        for t in threads: t.join()
    finally:
        with _lock: procs = list(_children)
        for p in procs: stop_proc(p)
        for t in threads: t.join(timeout=1)

if __name__ == '__main__':
    main()
