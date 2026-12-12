#!/usr/bin/env python3
"""agent-usage.py against disposable homes, fake `codex` / `agy` CLIs and a local HTTP server only."""
import base64, importlib.util, json, os, signal, subprocess, sys, tempfile, threading, time, unittest, unittest.mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).with_name('agent-usage.py')
TOKEN, FUTURE = 'secret-token-123', '2099-01-01T00:00:00Z'


class Server(BaseHTTPRequestHandler):
    routes, seen = {}, []

    def do_GET(self):
        Server.seen.append((self.path, self.headers.get('Authorization')))
        status, body, headers = Server.routes.get(self.path, (404, {}, {}))
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args):
        pass


class AgentUsageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(('127.0.0.1', 0), Server)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home, self.bin = Path(self.tmp.name) / 'home', Path(self.tmp.name) / 'bin'
        self.bin.mkdir(parents=True)
        Server.routes, Server.seen = {}, []

    def write(self, rel, data):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data))

    def fake(self, name, body):
        p = self.bin / name
        p.write_text(f'#!{sys.executable}\n{body}')
        p.chmod(0o755)

    def env(self, url=None):
        return {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin',
                'QS_AGENT_USAGE_CLAUDE_URL': url or self.url, 'QS_AGENT_USAGE_GROK_URL': url or self.url}

    def run_agents(self, *agents, url=None):
        out = subprocess.run([sys.executable, '-I', str(SCRIPT), *agents], env=self.env(url),
                             capture_output=True, text=True, timeout=60)
        self.assertNotIn(TOKEN, out.stdout + out.stderr)
        return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]

    def run_agent(self, agent, url=None):
        return self.run_agents(agent, url=url)[0]

    def claude_login(self, **extra):
        self.write('.claude/.credentials.json', {'claudeAiOauth': {
            'accessToken': TOKEN, 'expiresAt': int(time.time() * 1000) + 3600000,
            'subscriptionType': 'max', 'rateLimitTier': 'default_claude_max_20x', **extra}})

    def test_claude(self):
        self.claude_login()
        Server.routes['/api/oauth/usage'] = (200, {
            'five_hour': {'utilization': 42.5, 'resets_at': FUTURE},
            'seven_day': {'utilization': 0.6, 'resets_at': '2000-01-01T00:00:00Z'}}, {})
        rec = self.run_agent('claude')
        self.assertEqual((rec['ready'], rec['subscribed'], rec['status'], rec['plan']), (True, True, '', 'Max 20x'))
        self.assertEqual(rec['limits'], [
            {'title': '5h', 'percent': 0.425, 'resetsAt': '2099-01-01T00:00:00+00:00'},
            {'title': 'Week', 'percent': 0.0, 'resetsAt': ''}])
        self.assertEqual(Server.seen, [('/api/oauth/usage', f'Bearer {TOKEN}')])
        Server.seen.clear()
        for plan in (None, 'free'):
            self.claude_login(subscriptionType=plan)
            self.assertEqual((r := self.run_agent('claude'))['ready'] and r['subscribed'], False)
        self.claude_login(expiresAt=1000, refreshTokenExpiresAt=int(time.time() * 1000) + 3600000)
        rec = self.run_agent('claude')
        self.assertEqual((rec['status'], rec['watch']), ('paused', str(self.home / '.claude' / '.credentials.json')))
        for refresh in (2000, 0):
            self.claude_login(expiresAt=1000, refreshTokenExpiresAt=refresh)
            self.assertEqual(self.run_agent('claude')['status'], 'signin')
        self.assertEqual(Server.seen, [])   # nothing sent without plan or with lapsed token
        self.claude_login(subscriptionType='claude_max_5x')
        Server.routes['/api/oauth/usage'] = (200, {'five_hour': {'utilization': 10, 'resets_at': FUTURE}}, {})
        self.assertTrue(self.run_agent('claude')['subscribed'])

    def test_http_failures_and_override(self):
        self.claude_login()
        for code, expected in ((401, 'signin'), (403, 'signin'), (429, 'busy'), (500, 'unavailable'), (302, 'unavailable')):
            Server.routes['/api/oauth/usage'] = (code, {}, {'Location': self.url + '/elsewhere'})
            rec = self.run_agent('claude')
            self.assertEqual((rec['status'], rec['limits']), (expected, []), code)
        self.assertNotIn('/elsewhere', [p for p, _ in Server.seen])   # redirect never followed
        self.assertEqual(self.run_agent('claude', url='http://127.0.0.1:9')['status'], 'offline')
        spec = importlib.util.spec_from_file_location('agent_usage', SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for bad in ('http://example.invalid', 'http://127.0.0.1:1@evil.example/', 'http://127.0.0.1.evil.example:80/', 'https://127.0.0.1:1/'):
            with unittest.mock.patch.dict(os.environ, {'QS_AGENT_USAGE_CLAUDE_URL': bad}):
                self.assertEqual(mod.host('claude'), 'https://api.anthropic.com', bad)
        with unittest.mock.patch.dict(os.environ, {'QS_AGENT_USAGE_CLAUDE_URL': 'http://127.0.0.1:8123/path?x=1'}):
            self.assertEqual(mod.host('claude'), 'http://127.0.0.1:8123')

    CODEX = (
        "import json, sys\nfor line in sys.stdin:\n    m = json.loads(line)\n"
        "    if m.get('method') == 'initialize': print(json.dumps({'id': m['id'], 'result': {}}), flush=True)\n"
        "    elif m.get('method') == 'account/rateLimits/read':\n"
        "        sys.stdout.write(json.dumps({'method': 'noise'}) + '\\n' + json.dumps({'id': m['id'], RESULT}) + '\\n')\n"
        "        sys.stdout.flush()\n")

    def codex_cli(self, result, plan=None):
        self.fake('codex', f"open({str(self.home / 'codex-ran')!r}, 'w').close()\n" + self.CODEX.replace('RESULT', result))
        claims = base64.urlsafe_b64encode(json.dumps({'https://api.openai.com/auth': {'chatgpt_plan_type': plan}}).encode())
        self.write('.codex/auth.json', {'tokens': {'access_token': TOKEN, 'id_token': f'h.{claims.decode().rstrip("=")}.s'}})

    def test_codex(self):
        self.codex_cli("""'result': {'rateLimitsByLimitId': {'codex': {'planType': 'ProMax',
            'primary': {'usedPercent': 80, 'windowDurationMins': 300, 'resetsAt': 4070908800},
            'secondary': {'usedPercent': 13, 'windowDurationMins': 10080, 'resetsAt': 4070908800}}}}""")
        rec = self.run_agent('codex')
        self.assertEqual((rec['status'], rec['plan'], rec['subscribed'], [(l['title'], l['percent']) for l in rec['limits']]),
                         ('', 'Pro 500', True, [('5h', 0.8), ('Week', 0.13)]))
        self.codex_cli("'result': {'rateLimits': {'primary': {'usedPercent': 5, 'windowDurationMins': 300}}}")
        rec = self.run_agent('codex')
        self.assertEqual((rec['subscribed'], rec['limits']), (True, [{'title': '5h', 'percent': 0.05, 'resetsAt': ''}]))
        for plan in ('free', 'Free'):
            (self.home / 'codex-ran').unlink(missing_ok=True)
            self.codex_cli("'result': {}", plan=plan)
            rec = self.run_agent('codex')
            self.assertEqual((rec['ready'], rec['subscribed'], rec['plan'], rec['status']), (True, False, 'Free', ''))
            self.assertFalse((self.home / 'codex-ran').exists())
        self.codex_cli("'result': {'rateLimits': {'planType': 'free', 'primary': {'usedPercent': 5, 'windowDurationMins': 300}}}")
        self.assertFalse(self.run_agent('codex')['subscribed'])
        self.fake('codex', 'pass')
        self.write('.codex/auth.json', {'OPENAI_API_KEY': TOKEN, 'tokens': None})
        self.assertFalse(self.run_agent('codex')['ready'])

    def test_codex_sigterm_and_timeout(self):
        for args in (['codex'], []):   # single-agent and multi-agent modes must both kill child CLIs on SIGTERM
            pidfile = self.home / 'codex.pid'
            pidfile.unlink(missing_ok=True)
            self.fake('codex', f"import os, time\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)")
            self.write('.codex/auth.json', {'tokens': {'access_token': TOKEN}})
            probe = subprocess.Popen([sys.executable, '-I', str(SCRIPT), *args], env=self.env(), stdout=subprocess.DEVNULL)
            for _ in range(50):
                if pidfile.exists() and pidfile.read_text():
                    break
                time.sleep(0.1)
            probe.send_signal(signal.SIGTERM)
            probe.wait(timeout=10)
            time.sleep(0.3)
            child = int(pidfile.read_text())
            alive = Path(f'/proc/{child}').exists() and 'Z' not in Path(f'/proc/{child}/stat').read_text().split()[2]
            if alive:
                os.kill(child, signal.SIGKILL)
            self.assertFalse(alive, args)
        self.fake('codex', 'import sys\nsys.stdin.read()')
        self.assertEqual(self.run_agent('codex')['status'], 'unavailable')

    def agy_cli(self, stdout='', code=0, stderr='', keyring=True, locked=False):
        self.fake('agy', f"open({str(self.home / 'agy-ran')!r}, 'w').close()\nimport sys\n"
                  f"sys.stdout.write({stdout!r})\nsys.stderr.write({stderr!r})\nsys.exit({code})")
        self.fake('gdbus', f"import sys\nprint({'(true,)' if keyring else '(false,)'!r} if 'NameHasOwner' in ' '.join(sys.argv)\n"
                  f"      else {'(<true>,)' if locked else '(<false>,)'!r})")
        (self.home / '.gemini' / 'antigravity-cli').mkdir(parents=True, exist_ok=True)

    def test_agy_and_cli_errors(self):
        self.agy_cli(json.dumps({'status': 'SUCCESS', 'command': {'data': {'groups': [
            {'displayName': 'Claude/GPT', 'buckets': [{'window': '5h', 'remainingFraction': 0.1}]},
            {'displayName': 'Gemini', 'buckets': [
                {'window': '5h', 'remainingFraction': 0.75, 'resetTime': FUTURE},
                {'window': 'weekly', 'resetTime': FUTURE}]}]}}}))
        rec = self.run_agent('agy')
        self.assertEqual((rec['subscribed'], [(l['title'], l['percent']) for l in rec['limits']]),
                         (True, [('5h', 0.25), ('Week', 1.0)]))
        self.agy_cli(json.dumps({'command': {'data': {'groups': []}}}))
        rec = self.run_agent('agy')
        self.assertEqual((rec['subscribed'], rec['status'], rec['limits']), (False, '', []))
        for running, locked in ((False, False), (True, True)):
            (self.home / 'agy-ran').unlink(missing_ok=True)
            self.agy_cli('{}', keyring=running, locked=locked)
            rec = self.run_agent('agy')
            self.assertEqual((rec['status'], rec['subscribed']), ('unavailable', None))
            self.assertFalse((self.home / 'agy-ran').exists())
        for msg, expected in (('not authenticated', 'signin'), ('OAuth token refresh failed: timeout', 'offline'),
                              ('OAuth token refresh failed: 503 Service Unavailable', 'unavailable')):
            self.codex_cli(f"'error': {{'message': {msg!r}}}")
            self.assertEqual(self.run_agent('codex')['status'], expected, msg)
        for out, err, expected in (('Authentication required. Opening browser...', '', 'signin'), ('', 'Error: unauthenticated', 'signin'),
                                   ('', 'failed to refresh login token: dial tcp: lookup x: no such host', 'offline'),
                                   ('', 'login service error 500', 'unavailable'), ('not json', '', 'unavailable')):
            self.agy_cli(out, code=1, stderr=err)
            self.assertEqual(self.run_agent('agy')['status'], expected, out or err)

    def grok_login(self, tier=None, **extra):
        self.write('.grok/auth.json', {'https://auth.x.ai': {'key': TOKEN, 'expires_at': FUTURE, 'refresh_token': 'r', **extra}})
        cache = self.home / '.grok' / 'settings_cache.json'
        if tier is None:
            cache.unlink(missing_ok=True)
        else:
            payload = tier if isinstance(tier, dict) else json.dumps({'settings': {'subscription_tier_display': tier}})
            self.write('.grok/settings_cache.json', {'payload': payload})

    def test_grok(self):
        self.grok_login()
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {
            'creditUsagePercent': 25, 'isUnifiedBillingUser': True, 'currentPeriod': {'type': 'PERIOD_TYPE_WEEK', 'end': FUTURE}}}, {})
        Server.routes['/v1/billing'] = (200, {'config': {'monthlyLimit': {'val': 200}, 'used': {'val': 50}, 'billingPeriodEnd': FUTURE}}, {})
        rec = self.run_agent('grok')
        self.assertEqual((rec['subscribed'], [(l['title'], l['percent']) for l in rec['limits']]), (True, [('Week', 0.25), ('Month', 0.25)]))
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {
            'creditUsagePercent': 10, 'currentPeriod': {'type': 'PERIOD_TYPE_MONTH', 'end': FUTURE}}}, {})
        self.assertEqual([l['title'] for l in self.run_agent('grok')['limits']], ['Month'])
        for credits in ({'isUnifiedBillingUser': False, 'currentPeriod': {'type': 'PERIOD_TYPE_MONTH', 'end': FUTURE}},
                        {'isUnifiedBillingUser': True}):
            Server.routes['/v1/billing?format=credits'] = (200, {'config': credits}, {})
            Server.routes['/v1/billing'] = (200, {'config': {'monthlyLimit': {}}}, {})
            rec = self.run_agent('grok')
            self.assertEqual((rec['subscribed'], rec['status'], rec['limits']), (False, '', []))
        self.grok_login(tier='SuperGrok')
        Server.routes['/v1/billing?format=credits'] = Server.routes['/v1/billing'] = (200, {'config': {}}, {})
        rec = self.run_agent('grok')
        self.assertEqual((rec['subscribed'], rec['status']), (True, 'unavailable'))
        Server.seen.clear()
        self.grok_login(expires_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 3600)))
        rec = self.run_agent('grok')
        self.assertEqual((rec['status'], rec['watch']), ('paused', str(self.home / '.grok' / 'auth.json')))
        self.grok_login(expires_at='2000-01-01T00:00:00Z')
        self.assertEqual((r := self.run_agent('grok'))['status'], 'signin')
        self.assertIsNone(r['subscribed'])
        for tier in ('SuperGrok', {'settings': {'subscription_tier_display': 'SuperGrok'}}):
            self.grok_login(tier=tier, expires_at='2000-01-01T00:00:00Z')
            rec = self.run_agent('grok')
            self.assertEqual((rec['plan'], rec['subscribed'], rec['status']), ('SuperGrok', True, 'signin'))
        self.grok_login(tier='Free', expires_at='2000-01-01T00:00:00Z')
        self.assertIsNot(self.run_agent('grok')['subscribed'], True)
        self.grok_login(tier='Free')
        rec = self.run_agent('grok')
        self.assertEqual((rec['subscribed'], rec['status'], Server.seen), (False, '', []))

    def test_absent_and_multi_agent_ndjson(self):
        records = {r['id']: r for r in self.run_agents()}
        self.assertEqual(set(records), {'claude', 'codex', 'agy', 'grok'})
        self.assertTrue(all(not r['ready'] for r in records.values()))
        self.assertEqual(Server.seen, [])


if __name__ == '__main__':
    unittest.main()
