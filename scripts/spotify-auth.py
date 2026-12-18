#!/usr/bin/env python3
"""One-shot Spotify OAuth 2.0 PKCE setup for services/MultiroomHandoff.qml.

Writes client_id + refresh_token to ~/.config/qs-desktop.local/spotify.json (0600).
Uses Python 3 standard library only (no client secret required).
"""
import argparse
import base64
import datetime
import hashlib
import hmac
import html
import http.server
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
SCOPES = "user-read-playback-state user-modify-playback-state"
DEFAULT_OUTPUT = Path.home() / ".config" / "qs-desktop.local" / "spotify.json"
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def validate_endpoint_url(url: str, name: str = "url") -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https" and parsed.hostname:
        return url
    if parsed.scheme == "http" and (parsed.hostname or "").lower() in LOOPBACK_HOSTS:
        return url
    raise ValueError(f"Invalid {name}: only https:// or loopback http:// URLs are allowed")


def generate_pkce() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) per RFC 7636 S256."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    auth_url: str = AUTH_URL,
) -> str:
    validate_endpoint_url(auth_url, "auth_url")
    params = urllib.parse.urlencode({
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
        "state": state,
    })
    return f"{auth_url}?{params}"


def exchange_code(
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    token_url: str = TOKEN_URL,
) -> dict:
    validate_endpoint_url(token_url, "token_url")
    body = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise urllib.error.HTTPError(req.full_url, code, f"Refusing redirect ({code})", headers, fp)

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Spotify token exchange failed (HTTP {e.code})") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Spotify token exchange network error: {e.reason}") from None
    if not isinstance(data, dict) or not data.get("refresh_token"):
        raise RuntimeError("Spotify response did not contain a refresh_token")
    return data


def save_credentials(
    path: Path,
    client_id: str,
    refresh_token: str,
    device_name: str = "",
) -> dict:
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"Refusing to write symlink target: {path}")
    parent = path.parent
    if parent.is_symlink():
        raise ValueError(f"Refusing to write inside symlink directory: {parent}")
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Only tighten permissions on dedicated private directories (never ~/ or /tmp).
    resolved_parent = parent.resolve()
    if resolved_parent not in (Path.home().resolve(), Path("/tmp").resolve()) and resolved_parent.stat().st_uid == os.getuid():
        os.chmod(parent, 0o700)

    payload = {
        "client_id": client_id.strip(),
        "refresh_token": refresh_token.strip(),
        "device_name": device_name.strip(),
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")

    tmp = parent / f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if path.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink target: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return payload


def create_callback_server(port: int, expected_state: str):
    result = {"code": None, "error": None}

    class CallbackServer(http.server.HTTPServer):
        allow_reuse_address = True

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 5.0

        def log_message(self, *args):
            pass

        def _send(self, code: int, body: str) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self._send(404, "<h1>Not Found</h1>")
                return
            qs = urllib.parse.parse_qs(parsed.query)
            state = qs.get("state", [""])[0]
            if not hmac.compare_digest(state, expected_state):
                self._send(400, "<h1>Invalid state</h1><p>Requête ignorée.</p>")
                return
            if "error" in qs:
                result["error"] = qs["error"][0]
                safe_err = html.escape(result["error"], quote=True)
                self._send(400, f"<h1>Autorisation refusée</h1><p>{safe_err}</p>")
                return
            code = qs.get("code", [""])[0]
            if not code:
                self._send(400, "<h1>Code manquant</h1>")
                return
            result["code"] = code
            self._send(200, "<h1>Spotify autorisé</h1><p>Tu peux fermer cet onglet.</p>")

    server = CallbackServer(("127.0.0.1", port), Handler)
    server.timeout = 1.0
    return server, result


def wait_for_callback(server, result: dict, timeout: float = 300.0) -> str:
    deadline = time.monotonic() + timeout
    try:
        while result["code"] is None and result["error"] is None:
            if time.monotonic() > deadline:
                raise TimeoutError("Délai expiré en attendant le retour OAuth Spotify.")
            server.handle_request()
    finally:
        server.server_close()

    if result["error"]:
        raise RuntimeError(f"Spotify OAuth error: {result['error']}")
    return result["code"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Configure OAuth PKCE Spotify pour services/MultiroomHandoff.qml."
    )
    parser.add_argument("--client-id", default="", help="Client ID de l'app Spotify Developer")
    parser.add_argument("--device-name", default="", help="Nom de l'appareil Spotify cible (défaut : hostname)")
    parser.add_argument("--port", type=int, default=8888, help="Port de callback 127.0.0.1 (défaut : 8888)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Fichier JSON de sortie (0600)")
    parser.add_argument("--no-browser", action="store_true", help="Afficher l'URL sans ouvrir le navigateur")
    parser.add_argument("--auth-url", default=AUTH_URL, help=argparse.SUPPRESS)
    parser.add_argument("--token-url", default=TOKEN_URL, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not (1 <= args.port <= 65535):
        print("Port invalide (attendu : 1–65535).", file=sys.stderr)
        return 1

    try:
        validate_endpoint_url(args.auth_url, "auth-url")
        validate_endpoint_url(args.token_url, "token-url")
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1

    redirect_uri = f"http://127.0.0.1:{args.port}/callback"
    client_id = args.client_id.strip()
    if not client_id:
        print(f"Crée une app sur https://developer.spotify.com/dashboard avec Redirect URI : {redirect_uri}")
        client_id = input("Client ID Spotify : ").strip()
    if not client_id:
        print("Client ID requis.", file=sys.stderr)
        return 1

    verifier, challenge = generate_pkce()
    state = secrets.token_urlsafe(24)
    url = build_authorize_url(client_id, redirect_uri, challenge, state, auth_url=args.auth_url)

    # Bind the callback listener BEFORE printing or opening the browser to eliminate startup races.
    try:
        server, result = create_callback_server(args.port, state)
        print("Ouvre cette URL pour autoriser Spotify :", flush=True)
        print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        code = wait_for_callback(server, result)
        tokens = exchange_code(client_id, code, redirect_uri, verifier, token_url=args.token_url)
        save_credentials(args.output, client_id, tokens["refresh_token"], device_name=args.device_name)
    except Exception as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    print(f"Identifiants Spotify enregistrés dans {args.output} (mode 0600).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
