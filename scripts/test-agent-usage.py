#!/usr/bin/env python3
"""agent-usage.py against disposable homes, fake `codex` / `agy` CLIs and a local HTTP server only."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import base64
import importlib.util
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

SCRIPT = Path(__file__).with_name('agent-usage.py')
TOKEN = 'secret-token-123'
FUTURE = '2099-01-01T00:00:00Z'


class Server(BaseHTTPRequestHandler):
    routes = {}      # path → (status, body, headers)
    seen = []        # (path, authorization)

    def do_GET(self):
        Server.seen.append((self.path, self.headers.get('Authorization')))
        status, body, headers = Server.routes.get(self.path, (404, {}, {}))
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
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
        self.home = Path(self.tmp.name) / 'home'
        self.bin = Path(self.tmp.name) / 'bin'
        self.bin.mkdir(parents=True)
        Server.routes, Server.seen = {}, []

    def write(self, relative, data):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n{body}')
        path.chmod(0o755)

    def run_agent(self, agent, url=None):
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin',
               'QS_AGENT_USAGE_CLAUDE_URL': url or self.url, 'QS_AGENT_USAGE_GROK_URL': url or self.url}
        out = subprocess.run([sys.executable, '-I', str(SCRIPT), agent], env=env, capture_output=True, text=True,
                             timeout=60)
        self.assertNotIn(TOKEN, out.stdout + out.stderr)
        return json.loads(out.stdout)

    # Claude

    def claude_login(self, **extra):
        login = {'accessToken': TOKEN, 'expiresAt': int(time.time() * 1000) + 3600000, 'subscriptionType': 'max',
                 'rateLimitTier': 'default_claude_max_20x', **extra}
        self.write('.claude/.credentials.json', {'claudeAiOauth': login})

    def test_claude_limits(self):
        self.claude_login()
        Server.routes['/api/oauth/usage'] = (200, {
            'five_hour': {'utilization': 42.5, 'resets_at': FUTURE},
            'seven_day': {'utilization': 0.6, 'resets_at': '2000-01-01T00:00:00Z'}}, {})
        record = self.run_agent('claude')
        self.assertEqual((record['ready'], record['subscribed'], record['status'], record['plan']), (True, True, '', 'Max 20x'))
        self.assertEqual(record['limits'][0], {'title': '5h', 'percent': 0.425, 'resetsAt': '2099-01-01T00:00:00+00:00'})
        self.assertEqual(record['limits'][1], {'title': 'Week', 'percent': 0.0, 'resetsAt': ''})   # elapsed window
        self.assertEqual(Server.seen, [('/api/oauth/usage', f'Bearer {TOKEN}')])

    def test_claude_without_subscription(self):
        for plan in (None, 'free'):
            self.claude_login(subscriptionType=plan)
            record = self.run_agent('claude')
            self.assertEqual((record['ready'], record['subscribed'], record['status']), (True, False, ''))
        self.assertEqual(Server.seen, [])   # nothing asked without a plan

    def test_claude_unknown_plan(self):
        self.claude_login(subscriptionType='claude_max_5x')   # newer than PAID_CLAUDE: the answer decides
        Server.routes['/api/oauth/usage'] = (200, {'five_hour': {'utilization': 10, 'resets_at': FUTURE}}, {})
        self.assertTrue(self.run_agent('claude')['subscribed'])

    def test_temporary_errors_keep_limits(self):
        self.codex_cli("'error': {'message': 'OAuth token refresh failed: 503 Service Unavailable'}")
        self.assertEqual(self.run_agent('codex')['status'], 'unavailable')
        self.fake('agy', "import sys\nsys.stderr.write('login service error 500')\nsys.exit(1)")
        self.keyring()
        (self.home / '.gemini' / 'antigravity-cli').mkdir(parents=True, exist_ok=True)
        self.assertEqual(self.run_agent('agy')['status'], 'unavailable')

    def test_claude_absent(self):
        record = self.run_agent('claude')
        self.assertFalse(record['ready'])
        self.assertEqual(Server.seen, [])

    def test_claude_lapsed_token(self):
        self.claude_login(expiresAt=1000, refreshTokenExpiresAt=int(time.time() * 1000) + 3600000)
        self.assertEqual(self.run_agent('claude')['status'], 'paused')
        self.claude_login(expiresAt=1000, refreshTokenExpiresAt=2000)
        self.assertEqual(self.run_agent('claude')['status'], 'signin')
        self.assertEqual(Server.seen, [])   # no request with a lapsed token

    def test_claude_failures(self):
        self.claude_login()
        for status, expected in ((401, 'signin'), (403, 'signin'), (429, 'busy'), (500, 'unavailable'),
                                 (302, 'unavailable')):
            Server.routes['/api/oauth/usage'] = (status, {}, {'Location': self.url + '/elsewhere'})
            record = self.run_agent('claude')
            self.assertEqual((record['status'], record['limits']), (expected, []), status)
        self.assertNotIn('/elsewhere', [path for path, _ in Server.seen])   # redirect never followed

    def test_offline_and_foreign_override(self):
        self.claude_login()
        self.assertEqual(self.run_agent('claude', url='http://127.0.0.1:9')['status'], 'offline')
        # Only a local override is honoured; anything else falls back to the real host, never a third party.
        spec = importlib.util.spec_from_file_location('agent_usage', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for url in ('http://example.invalid', 'http://127.0.0.1:1@evil.example/', 'http://127.0.0.1.evil.example:80/',
                    'https://127.0.0.1:1/'):
            with unittest.mock.patch.dict(os.environ, {'QS_AGENT_USAGE_CLAUDE_URL': url}):
                self.assertEqual(module.host('claude'), 'https://api.anthropic.com', url)
        with unittest.mock.patch.dict(os.environ, {'QS_AGENT_USAGE_CLAUDE_URL': 'http://127.0.0.1:8123'}):
            self.assertEqual(module.host('claude'), 'http://127.0.0.1:8123')

    # Codex

    CODEX = r'''
import json, sys
reply = {sys.argv[-1]: None}
for line in sys.stdin:
    message = json.loads(line)
    if message.get('method') == 'initialize':
        print(json.dumps({'id': message['id'], 'result': {}}), flush=True)
    elif message.get('method') == 'account/rateLimits/read':
        # A notification in the same write as the reply.
        sys.stdout.write(json.dumps({'method': 'noise', 'params': {}}) + '\n' + json.dumps({'id': message['id'], RESULT}) + '\n')
        sys.stdout.flush()
'''

    def codex_cli(self, result, plan=None):
        self.fake('codex', f"open({str(self.home / 'codex-ran')!r}, 'w').close()\n" + self.CODEX.replace('RESULT', result))
        claims = base64.urlsafe_b64encode(json.dumps({'https://api.openai.com/auth': {'chatgpt_plan_type': plan}}).encode())
        self.write('.codex/auth.json', {'tokens': {'access_token': TOKEN, 'id_token': f'h.{claims.decode().rstrip("=")}.s'}})

    def test_codex_limits(self):
        self.codex_cli("""'result': {'rateLimitsByLimitId': {'codex': {'planType': 'plus',
            'primary': {'usedPercent': 80, 'windowDurationMins': 300, 'resetsAt': 4070908800},
            'secondary': {'usedPercent': 13, 'windowDurationMins': 10080, 'resetsAt': 4070908800}}}}""")
        record = self.run_agent('codex')
        self.assertEqual((record['status'], record['plan'], record['subscribed']), ('', 'Plus', True))
        self.assertEqual([(l['title'], l['percent']) for l in record['limits']], [('5h', 0.8), ('Week', 0.13)])

    def test_codex_legacy_and_auth_error(self):
        self.codex_cli("""'result': {'rateLimits': {'primary': {'usedPercent': 5, 'windowDurationMins': 300}}}""")
        record = self.run_agent('codex')
        self.assertEqual(record['limits'], [{'title': '5h', 'percent': 0.05, 'resetsAt': ''}])
        self.assertTrue(record['subscribed'])   # no plan named anywhere: real limits are enough
        self.codex_cli("""'error': {'message': 'not authenticated'}""")
        self.assertEqual(self.run_agent('codex')['status'], 'signin')

    def test_codex_plan_from_id_token(self):
        self.codex_cli("'result': {}", plan='free')
        record = self.run_agent('codex')
        self.assertEqual((record['ready'], record['subscribed'], record['plan'], record['status']), (True, False, 'Free', ''))
        self.assertFalse((self.home / 'codex-ran').exists())   # a free plan: Codex is not even started
        self.codex_cli("'result': {'rateLimits': {'planType': 'free', 'primary': {'usedPercent': 5, 'windowDurationMins': 300}}}")
        self.assertFalse(self.run_agent('codex')['subscribed'])   # answer's plan wins over a missing claim

    def test_codex_absent_or_api_key(self):
        self.assertFalse(self.run_agent('codex')['ready'])
        self.fake('codex', 'pass')
        self.write('.codex/auth.json', {'OPENAI_API_KEY': TOKEN, 'tokens': None})
        self.assertFalse(self.run_agent('codex')['ready'])

    def test_codex_child_killed_with_probe(self):
        # Quickshell stops a probe with SIGTERM (reload, exit): Codex must not outlive it.
        pidfile = self.home / 'codex.pid'
        self.fake('codex', f"import os, time\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)")
        self.write('.codex/auth.json', {'tokens': {'access_token': TOKEN}})
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin'}
        probe = subprocess.Popen([sys.executable, '-I', str(SCRIPT), 'codex'], env=env, stdout=subprocess.DEVNULL)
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
        self.assertFalse(alive)

    def test_codex_silent(self):
        self.fake('codex', 'import sys\nsys.stdin.read()')
        self.write('.codex/auth.json', {'tokens': {'access_token': TOKEN}})
        self.assertEqual(self.run_agent('codex')['status'], 'unavailable')   # slow CLI, not the network

    # Antigravity

    def keyring(self, running=True, locked=False):
        self.fake('gdbus', f"import sys\nprint({'(true,)' if running else '(false,)'!r} if 'NameHasOwner' in ' '.join(sys.argv)\n"
                           f"      else {'(<true>,)' if locked else '(<false>,)'!r})")

    def agy_cli(self, stdout, code=0, keyring=True, locked=False):
        self.fake('agy', f"open({str(self.home / 'agy-ran')!r}, 'w').close()\nimport sys\nsys.stdout.write({stdout!r})\nsys.exit({code})")
        self.keyring(keyring, locked)
        (self.home / '.gemini' / 'antigravity-cli').mkdir(parents=True, exist_ok=True)

    def test_agy_limits(self):
        self.agy_cli(json.dumps({'status': 'SUCCESS', 'command': {'data': {'groups': [
            {'displayName': 'Claude/GPT', 'buckets': [{'window': '5h', 'remainingFraction': 0.1}]},
            {'displayName': 'Gemini', 'buckets': [
                {'window': '5h', 'remainingFraction': 0.75, 'resetTime': FUTURE},
                {'window': 'weekly', 'resetTime': FUTURE}]}]}}}))   # zero remainder dropped: spent
        record = self.run_agent('agy')
        self.assertEqual([(l['title'], l['percent']) for l in record['limits']], [('5h', 0.25), ('Week', 1.0)])
        self.assertTrue(record['subscribed'])

    def test_agy_without_keyring(self):
        for running, locked in ((False, False), (True, True)):   # not running, or locked: never run (no password prompt)
            self.agy_cli('{}', keyring=running, locked=locked)
            record = self.run_agent('agy')
            self.assertEqual((record['status'], record['subscribed']), ('unavailable', None))
            self.assertFalse((self.home / 'agy-ran').exists())

    def test_agy_without_quotas(self):
        self.agy_cli(json.dumps({'command': {'data': {'groups': []}}}))
        record = self.run_agent('agy')
        self.assertEqual((record['subscribed'], record['status'], record['limits']), (False, '', []))

    def test_agy_signin_and_garbage(self):
        self.agy_cli('Authentication required. Opening browser...', 1)
        self.assertEqual(self.run_agent('agy')['status'], 'signin')
        self.agy_cli('not json', 1)
        self.assertEqual(self.run_agent('agy')['status'], 'unavailable')

    def test_agy_plain_text_refusal(self):
        self.fake('agy', "import sys\nsys.stderr.write('Error: unauthenticated')\nsys.exit(1)")
        self.keyring()
        (self.home / '.gemini' / 'antigravity-cli').mkdir(parents=True, exist_ok=True)
        self.assertEqual(self.run_agent('agy')['status'], 'signin')

    def test_agy_absent(self):
        self.assertFalse(self.run_agent('agy')['ready'])

    # Grok

    def grok_login(self, **extra):
        self.write('.grok/auth.json', {'https://auth.x.ai': {'key': TOKEN, 'expires_at': FUTURE,
                                                              'refresh_token': 'r', **extra}})

    def test_grok_weekly_and_monthly(self):
        self.grok_login()
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {
            'creditUsagePercent': 25, 'isUnifiedBillingUser': True,
            'currentPeriod': {'type': 'PERIOD_TYPE_WEEK', 'end': FUTURE}}}, {})
        Server.routes['/v1/billing'] = (200, {'config': {'monthlyLimit': {'val': 200}, 'used': {'val': 50},
                                                          'billingPeriodEnd': FUTURE}}, {})
        record = self.run_agent('grok')
        self.assertEqual([(l['title'], l['percent']) for l in record['limits']], [('Week', 0.25), ('Month', 0.25)])
        self.assertTrue(record['subscribed'])

    def test_grok_month_only(self):
        self.grok_login()
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {
            'creditUsagePercent': 10, 'currentPeriod': {'type': 'PERIOD_TYPE_MONTH', 'end': FUTURE}}}, {})
        self.assertEqual([l['title'] for l in self.run_agent('grok')['limits']], ['Month'])

    def test_grok_lapsed(self):
        self.grok_login(expires_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 3600)))
        self.assertEqual(self.run_agent('grok')['status'], 'paused')
        self.grok_login(expires_at='2000-01-01T00:00:00Z')
        record = self.run_agent('grok')
        self.assertEqual((record['status'], record['subscribed']), ('signin', None))   # cannot be confirmed: hidden
        self.write('.grok/settings_cache.json', {'payload': json.dumps({'settings': {'subscription_tier_display': 'SuperGrok'}})})
        record = self.run_agent('grok')
        self.assertEqual((record['plan'], record['subscribed']), ('SuperGrok', True))   # the plan its CLI cached
        self.assertEqual(Server.seen, [])

    def test_grok_no_usage_figure(self):
        # Not unified billing and no usage percent: no made-up 0 % gauge, and no plan without a real figure.
        self.grok_login()
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {
            'isUnifiedBillingUser': False, 'currentPeriod': {'type': 'PERIOD_TYPE_MONTH', 'end': FUTURE}}}, {})
        Server.routes['/v1/billing'] = (200, {'config': {'monthlyLimit': {}}}, {})
        record = self.run_agent('grok')
        self.assertEqual((record['subscribed'], record['limits']), (False, []))

    def test_grok_settings_payload_object(self):
        self.grok_login(expires_at='2000-01-01T00:00:00Z')
        self.write('.grok/settings_cache.json', {'payload': {'settings': {'subscription_tier_display': 'SuperGrok'}}})
        record = self.run_agent('grok')
        self.assertEqual((record['plan'], record['subscribed'], record['status']), ('SuperGrok', True, 'signin'))

    def test_grok_free_tier_cached(self):
        self.grok_login(expires_at='2000-01-01T00:00:00Z')
        self.write('.grok/settings_cache.json', {'payload': json.dumps({'settings': {'subscription_tier_display': 'Free'}})})
        self.assertIsNot(self.run_agent('grok')['subscribed'], True)
        self.grok_login()   # valid token: still hidden, and the token never sent
        record = self.run_agent('grok')
        self.assertEqual((record['subscribed'], record['status'], Server.seen), (False, '', []))

    def test_grok_paid_plan_odd_answer(self):
        self.grok_login()
        self.write('.grok/settings_cache.json', {'payload': json.dumps({'settings': {'subscription_tier_display': 'SuperGrok'}})})
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {}}, {})
        Server.routes['/v1/billing'] = (200, {'config': {}}, {})
        record = self.run_agent('grok')
        self.assertEqual((record['subscribed'], record['status']), (True, 'unavailable'))   # kept limits stay, dimmed

    def test_network_errors_not_signin(self):
        self.fake('agy', "import sys\nsys.stderr.write('failed to refresh login token: dial tcp: lookup x: no such host')\nsys.exit(1)")
        self.keyring()
        (self.home / '.gemini' / 'antigravity-cli').mkdir(parents=True, exist_ok=True)
        self.assertEqual(self.run_agent('agy')['status'], 'offline')
        self.codex_cli("'error': {'message': 'OAuth token refresh failed: timeout'}")
        self.assertEqual(self.run_agent('codex')['status'], 'offline')

    def test_grok_without_plan(self):
        self.grok_login()
        Server.routes['/v1/billing?format=credits'] = (200, {'config': {'isUnifiedBillingUser': True}}, {})
        Server.routes['/v1/billing'] = (200, {'config': {'monthlyLimit': {}}}, {})
        record = self.run_agent('grok')
        self.assertEqual((record['subscribed'], record['limits']), (False, []))

    def test_grok_absent(self):
        self.assertFalse(self.run_agent('grok')['ready'])


if __name__ == '__main__':
    unittest.main()
