#!/usr/bin/env python3
"""Subscription limits of one coding agent, as one JSON record on stdout (services/AgentUsage.qml).

    agent-usage.py claude|codex|agy|grok

Sources and response formats come from Omarchy's agent usage collectors (basecamp/omarchy, MIT,
bin/omarchy-agent-usage-*): limits only, one account per agent. Codex and Antigravity are asked
through their own CLI; Claude Code and Grok have none, so their saved sign-in is read (never
refreshed, never written) and sent only to its own host, in a header. Nothing is kept on disk.

Record: {id, name, ready, subscribed, plan, status, help, limits: [{title, percent 0..1, resetsAt ISO or ""}]}
  ready       false: the agent is not in use here (no CLI or no sign-in): hidden.
  subscribed  an active paid plan: true, false (hidden, nothing is asked), or null (unknown, e.g. no answer).
              Claude: subscriptionType of its credentials; Codex: chatgpt_plan_type of its id token, then the
              planType of its answer; Grok: the plan its CLI cached, else a billing answer with a limit (a sign-in
              that cannot be checked is not confirmed); Antigravity: nothing tells its plan apart locally, so
              an answer carrying Gemini quotas.
  status  "" | "signin" (sign in again) | "paused" (token lapsed, the CLI renews it when run)
          | "busy" (429) | "offline" (no answer) | "unavailable" (any other failure).
"""
import base64
import json
import os
from pathlib import Path
import select
import shutil
import urllib.parse
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

NAMES = {'claude': 'Claude', 'codex': 'Codex', 'agy': 'Antigravity', 'grok': 'Grok'}
HOSTS = {'claude': 'https://api.anthropic.com', 'grok': 'https://cli-chat-proxy.grok.com'}
PAID_CLAUDE = {'pro', 'max', 'team', 'enterprise'}
# The plans as Codex's own /status names them (a "team" workspace is sold as Business, "business" is Enterprise ; Omarchy).
CODEX_PLANS = {'free': 'Free', 'go': 'Go', 'plus': 'Plus', 'pro': 'Pro', 'prolite': 'Pro 100', 'promax': 'Pro 500',
               'team': 'Business', 'business': 'Enterprise', 'enterprise': 'Enterprise', 'edu': 'Edu'}


# A CLI's error that names the network, not the sign-in ("failed to refresh login token: no such host"): offline.
NETWORK = ('no such host', 'timeout', 'timed out', 'network', 'connection refused', 'dial tcp', 'unreachable')


# A clear refusal of the sign-in; any other error keeps the last limits (unavailable).
SIGNIN = ('unauthenticated', 'unauthorized', 'not authenticated', 'not logged in', 'authentication required',
          'login required', 'invalid_grant', '401', '403')


class Failure(Exception):
    def __init__(self, status, help_text):
        super().__init__(help_text)
        self.status = status
        self.help = help_text


def host(agent):
    # Tests point an agent at a local server; a token never goes anywhere else.
    override = os.environ.get(f'QS_AGENT_USAGE_{agent.upper()}_URL', '')
    try:   # parsed, not a prefix: « http://127.0.0.1:1@other.host/ » would reach other.host
        url = urllib.parse.urlsplit(override)
        local = url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and url.username is None
    except ValueError:
        local = False
    return override if local else HOSTS[agent]


def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def number(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(str(value).strip().rstrip('%'))
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float('inf') else None


def iso(value):
    """Epoch (s or ms) or ISO time → ISO UTC, else ""."""
    n = number(value)
    try:
        if n is not None:
            moment = datetime.fromtimestamp(n / 1000 if n >= 1e12 else n, timezone.utc)
        elif value:
            moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
        else:
            return ''
    except (OSError, OverflowError, ValueError):
        return ''
    return moment.astimezone(timezone.utc).isoformat()


def limit(title, used, resets):
    """used: share in 0..1; a window whose reset has passed starts over at 0."""
    resets_at = iso(resets)
    if resets_at and datetime.fromisoformat(resets_at).timestamp() <= time.time():
        return {'title': title, 'percent': 0.0, 'resetsAt': ''}
    return {'title': title, 'percent': round(max(0.0, min(1.0, used)), 4), 'resetsAt': resets_at}


def span(minutes):
    if minutes == 300:
        return '5h'
    if minutes == 10080:
        return 'Week'
    return f'{minutes // 1440}d' if minutes >= 1440 and minutes % 1440 == 0 else f'{max(1, round(minutes / 60))}h'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None   # a redirect would carry the token elsewhere


def get_json(agent, path, token, headers=None):
    request = urllib.request.Request(host(agent) + path, headers={
        'Authorization': f'Bearer {token}', 'Accept': 'application/json', **(headers or {})})
    name = NAMES[agent]
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as reply:
            data = json.loads(reply.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise Failure('signin', f'{name} refused its saved sign-in: sign in again.')
        if error.code == 429:
            raise Failure('busy', f'{name} is rate limiting usage checks: try again later.')
        raise Failure('unavailable', f'{name} usage check answered status {error.code}.')
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise Failure('offline', f'Could not reach {name}.') from error
    except (OSError, ValueError) as error:
        raise Failure('unavailable', f'{name} sent an answer that could not be read.') from error
    if not isinstance(data, dict):
        raise Failure('unavailable', f'{name} sent an answer that could not be read.')
    return data


def claude(record):
    home = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    login = read_json(home / '.credentials.json').get('claudeAiOauth')
    if not isinstance(login, dict):
        return
    record['ready'] = True
    plan = str(login.get('subscriptionType') or '')
    tier = str(login.get('rateLimitTier') or '')
    multiplier = next((part for part in tier.split('_') if part.endswith('x') and part[:-1].isdigit()), '')
    record['plan'] = ' '.join(filter(None, [plan[:1].upper() + plan[1:], multiplier]))
    # No plan or free: hidden, nothing asked. A plan newer than PAID_CLAUDE: the usage answer decides (as for Codex).
    record['subscribed'] = False if plan.lower() in ('', 'free') else True if plan.lower() in PAID_CLAUDE else None
    if record['subscribed'] is False:
        return
    token = str(login.get('accessToken') or '')
    if not token:
        raise Failure('signin', 'Run `claude` to sign in.')
    expires = number(login.get('expiresAt'))
    if expires and expires <= time.time() * 1000:
        # Claude Code renews it from its refresh token when it runs; only a lapsed refresh token needs a sign-in.
        if (number(login.get('refreshTokenExpiresAt')) or float('inf')) > time.time() * 1000:
            raise Failure('paused', 'Sign-in token lapsed: start Claude Code to renew it.')
        raise Failure('signin', 'Sign-in expired: run `claude auth login`.')
    data = get_json('claude', '/api/oauth/usage', token, {'anthropic-beta': 'oauth-2025-04-20'})
    for key, title in (('five_hour', '5h'), ('seven_day', 'Week')):
        bucket = data.get(key)
        used = number(bucket.get('utilization')) if isinstance(bucket, dict) else None
        if used is not None and used >= 0:
            record['limits'].append(limit(title, used / 100, bucket.get('resets_at')))
    if record['subscribed'] is None and record['limits']:
        record['subscribed'] = True


def send(proc, message):
    proc.stdin.write((json.dumps(message) + '\n').encode())
    proc.stdin.flush()


def receive(proc, request_id, method, deadline):
    # Raw reads: notifications can share a write with the reply, and a buffered readline would hide
    # them from select (Omarchy, rpc_request).
    while True:
        while b'\n' in proc.pending:
            line, proc.pending = proc.pending.split(b'\n', 1)
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get('id') == request_id:
                return message
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
            raise Failure('unavailable', f'Codex did not answer {method}.')   # slow CLI, not the network
        chunk = os.read(proc.stdout.fileno(), 65536)
        if not chunk:
            raise Failure('unavailable', f'Codex exited before {method}.')
        proc.pending += chunk


def id_claims(auth):
    """Claims of Codex's id token (read, never verified: only the plan it states is shown)."""
    try:
        payload = str(auth['tokens']['id_token']).split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        return claims.get('https://api.openai.com/auth') or {}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return {}


def codex(record):
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    binary = shutil.which('codex')
    if not binary or not (read_json(home / 'auth.json').get('tokens') or os.environ.get('CODEX_ACCESS_TOKEN')):
        return   # not installed, signed out, or an API key (no plan limits)
    record['ready'] = True
    plan = id_claims(read_json(home / 'auth.json')).get('chatgpt_plan_type')
    if isinstance(plan, str) and plan:
        record['plan'], record['subscribed'] = CODEX_PLANS.get(plan, plan.capitalize()), plan != 'free'
        if plan == 'free':
            return
    # Its own CLI: Codex handles the sign-in, its refresh and the endpoint.
    proc = subprocess.Popen([binary, '-s', 'read-only', '-a', 'on-request', 'app-server'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    proc.pending = b''
    try:
        deadline = time.monotonic() + 15
        send(proc, {'id': 1, 'method': 'initialize', 'params': {'clientInfo': {'name': 'qs-desktop', 'version': '1'}}})
        receive(proc, 1, 'initialize', deadline)
        send(proc, {'method': 'initialized', 'params': {}})
        send(proc, {'id': 2, 'method': 'account/rateLimits/read', 'params': {}})
        answer = receive(proc, 2, 'account/rateLimits/read', deadline)
    except OSError as error:
        raise Failure('unavailable', 'Codex exited before answering.') from error
    finally:   # asked to stop first (it may be writing its sign-in), killed only if it lingers
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    error = answer.get('error')
    if isinstance(error, dict):
        message = str(error.get('message') or 'no limits')[:200]
        lower = message.lower()
        status = ('offline' if any(word in lower for word in NETWORK) else 'signin' if any(word in lower for word in SIGNIN)
                  else 'unavailable')
        raise Failure(status, f'Codex: {message}')
    result = answer.get('result') if isinstance(answer.get('result'), dict) else {}
    buckets = result.get('rateLimitsByLimitId')
    bucket = (buckets.get('codex') if isinstance(buckets, dict) else None) or result.get('rateLimits')
    if not isinstance(bucket, dict):
        raise Failure('unavailable', 'Codex answered without its limits.')
    plan = str(bucket.get('planType') or '')
    if plan:
        record['plan'], record['subscribed'] = CODEX_PLANS.get(plan, plan.capitalize()), plan != 'free'
    for window in (bucket.get('primary'), bucket.get('secondary')):
        if isinstance(window, dict):
            used, minutes = number(window.get('usedPercent')), number(window.get('windowDurationMins'))
            if used is not None and minutes:
                record['limits'].append(limit(span(int(minutes)), used / 100, window.get('resetsAt')))
    if record['subscribed'] is None and record['limits']:   # no plan named anywhere: real limits, as for Antigravity
        record['subscribed'] = True


def remaining_used(bucket):
    """Used share of an Antigravity bucket; proto3 JSON drops a zero remainingFraction (Omarchy, used)."""
    if bucket.get('disabled') is True:
        return None
    remaining = number(bucket.get('remainingFraction', bucket.get('remaining_fraction')))
    if remaining is None:
        return 1.0 if bucket.get('resetTime') or bucket.get('reset_time') else None
    return 1.0 - remaining


def keyring_ready():
    """Whether the Secret Service is running and its default collection unlocked. Asked without starting or unlocking it:
    activated or locked, it would ask for its password out of the blue from a background probe."""
    def call(*args):
        try:
            return subprocess.run(['gdbus', 'call', '--session', *args], capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ''
    return (call('--dest', 'org.freedesktop.DBus', '--object-path', '/org/freedesktop/DBus', '--method',
                 'org.freedesktop.DBus.NameHasOwner', 'org.freedesktop.secrets') == '(true,)'
            and call('--dest', 'org.freedesktop.secrets', '--object-path', '/org/freedesktop/secrets/aliases/default',
                     '--method', 'org.freedesktop.DBus.Properties.Get', 'org.freedesktop.Secret.Collection',
                     'Locked') == '(<false>,)')


def agy(record):
    binary = shutil.which('agy')
    if not binary or not (Path(os.environ.get('AGY_DIR') or Path.home() / '.gemini' / 'antigravity-cli')).is_dir():
        return
    record['ready'] = True
    if not keyring_ready():
        # agy keeps its sign-in in the keyring: run without it, it marks the keyring unavailable and asks to sign
        # in again (seen 2026-12-12 on a bench with a private session bus).
        raise Failure('unavailable', 'Keyring not running or locked: Antigravity was not asked.')
    # Its own CLI's headless /usage: agy handles the sign-in (keyring) and Google's API. Without a
    # sign-in it would open a browser: xdg-open is neutralised for this run only.
    with tempfile.TemporaryDirectory(prefix='qs-agy-') as no_browser:
        (Path(no_browser) / 'xdg-open').symlink_to(shutil.which('true') or '/usr/bin/true')
        env = {**os.environ, 'PATH': no_browser + os.pathsep + os.environ.get('PATH', os.defpath)}
        try:
            proc = subprocess.run([binary, '-p', '/usage', '--output-format', 'json', '--log-file', '/dev/null'],
                                  env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired as error:
            raise Failure('unavailable', 'Antigravity did not answer.') from error   # slow CLI, not the network
    output = (proc.stdout + proc.stderr).lower()
    if proc.returncode != 0 and any(word in output for word in NETWORK):
        raise Failure('offline', 'Antigravity could not reach its service.')
    if 'authentication required' in output or proc.returncode != 0 and any(word in output for word in SIGNIN):
        raise Failure('signin', 'Run `agy` to sign in.')
    try:
        payload = json.loads(proc.stdout)
    except ValueError as error:
        raise Failure('unavailable', 'Antigravity sent an answer that could not be read.') from error
    command = payload.get('command') if isinstance(payload, dict) else None
    data = command.get('data') if isinstance(command, dict) else None
    if proc.returncode != 0 or not isinstance(data, dict):
        raise Failure('unavailable', 'Antigravity usage check failed.')
    groups = [g for g in data.get('groups') or [] if isinstance(g, dict)]
    if not groups and isinstance(data.get('buckets'), list):
        groups = [{'displayName': 'Gemini', 'buckets': data['buckets']}]
    gemini = next((g for g in groups if 'gemini' in str(g.get('displayName') or g.get('name') or '').lower()), {})
    windows = {}
    for bucket in gemini.get('buckets') or []:
        if not isinstance(bucket, dict) or remaining_used(bucket) is None:
            continue
        window = str(bucket.get('window') or '').lower()
        names = f"{bucket.get('bucketId') or bucket.get('id') or ''} {bucket.get('displayName') or bucket.get('name') or ''}".lower()
        if window == '5h' or '5h' in names or 'five' in names:
            windows['5h'] = bucket
        elif window == 'weekly' or 'week' in names:
            windows['Week'] = bucket
    for title in ('5h', 'Week'):
        if title in windows:
            bucket = windows[title]
            record['limits'].append(limit(title, remaining_used(bucket), bucket.get('resetTime') or bucket.get('reset_time')))
    record['subscribed'] = bool(record['limits'])


def money(value):
    """A number, or xAI's {"val": n} money field (proto3 JSON drops a zero val)."""
    return number(value.get('val') or 0) if isinstance(value, dict) else number(value)


def grok(record):
    home = Path(os.environ.get('GROK_HOME') or Path.home() / '.grok')
    login = next((v for v in read_json(home / 'auth.json').values() if isinstance(v, dict)), None)
    if login is None:
        return
    record['ready'] = True
    payload = read_json(home / 'settings_cache.json').get('payload') or {}
    try:
        payload = json.loads(payload) if isinstance(payload, str) else payload
        record['plan'] = str(payload.get('settings', {}).get('subscription_tier_display') or '')
    except (ValueError, AttributeError):
        pass
    if 'free' in record['plan'].lower():   # no plan: hidden, the token is not even sent
        record['subscribed'] = False
        return
    if record['plan']:
        record['subscribed'] = True
    token = str(login.get('key') or '')
    if not token:
        raise Failure('signin', 'Run `grok login` to sign in.')
    expires = iso(login.get('expires_at'))
    if expires and datetime.fromisoformat(expires).timestamp() <= time.time():
        # Grok renews its six-hour token from a refresh token (30 days) when it starts.
        if login.get('refresh_token') and time.time() - datetime.fromisoformat(expires).timestamp() < 30 * 86400:
            raise Failure('paused', 'Sign-in token lapsed: start Grok to renew it.')
        raise Failure('signin', 'Sign-in expired: run `grok login`.')
    credits = get_json('grok', '/v1/billing?format=credits', token).get('config') or {}
    period = credits.get('currentPeriod') or {}
    used = money(credits.get('creditUsagePercent'))
    unified = credits.get('isUnifiedBillingUser') is True
    if used is not None:
        title = 'Week' if 'WEEK' in str(period.get('type')) else 'Month'
        record['limits'].append(limit(title, used / 100, period.get('end')))
    if (unified or not record['limits']) and not any(entry['title'] == 'Month' for entry in record['limits']):
        # The monthly included quota: beside the weekly credits (unified billing, as Grok's /usage shows), or alone.
        try:
            monthly = get_json('grok', '/v1/billing', token).get('config') or {}
            quota = money(monthly.get('monthlyLimit'))
            if quota and quota > 0:
                record['limits'].append(limit('Month', (money(monthly.get('used')) or 0) / quota,
                                              monthly.get('billingPeriodEnd')))
        except Failure:
            if not record['limits']:
                raise
    if record['subscribed'] is None:   # no cached plan: a billing answer without any limit means none
        record['subscribed'] = bool(record['limits'])
    if not record['limits']:
        raise Failure('unavailable', 'Grok answered without a usable limit.')


def main():
    # Quickshell stops a probe with SIGTERM (reload, exit): exit through the cleanups, so no CLI outlives it.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    agent = sys.argv[1] if len(sys.argv) == 2 else ''
    if agent not in NAMES:
        sys.exit(f'usage: {Path(sys.argv[0]).name} {"|".join(NAMES)}')
    record = {'id': agent, 'name': NAMES[agent], 'ready': False, 'subscribed': None, 'plan': '', 'status': '', 'help': '',
              'limits': []}
    try:
        globals()[agent](record)
        if record['ready'] and record['subscribed'] is not False and not record['limits']:
            raise Failure('unavailable', f'{NAMES[agent]} answered without its limits.')
    except Failure as failure:
        record.update(status=failure.status, help=failure.help, limits=[])
    except Exception as error:   # never a traceback (it could quote a request) in the panel
        record.update(status='unavailable', help=f'{NAMES[agent]} usage check failed ({type(error).__name__}).', limits=[])
    print(json.dumps(record))


if __name__ == '__main__':
    main()
