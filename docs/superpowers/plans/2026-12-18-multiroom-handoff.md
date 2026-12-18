# Multiroom Handoff (AirPlay ↔ Multiroom ↔ Local Spotify Connect) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically switch the desktop default audio output to `Multiroom` when AirPlay (`shairport-sync`) starts playing, and cleanly drop AirPlay (plus transfer Spotify Connect playback locally when Spotify is open and actively playing on another device) when switching back to any local output.

**Architecture:** A native Quickshell singleton `services/MultiroomHandoff.qml` (loaded by `shell.qml`) watches `Audio.sink`, `Audio.sinks`, and `Mpris.players` (`org.mpris.MediaPlayer2.ShairportSync`, `org.mpris.MediaPlayer2.spotify`), calls `busctl --user call org.gnome.ShairportSync ... DropSession` to stop AirPlay, and uses `XMLHttpRequest` against the Spotify Web API with OAuth 2.0 PKCE credentials generated once by `scripts/spotify-auth.py` in `~/.config/qs-desktop.local/spotify.json`.

**Tech Stack:** Quickshell 0.3.2 (Qt 6 QML, `Quickshell.Io`, `Quickshell.Services.Mpris`, `Quickshell.Services.Pipewire`, `XMLHttpRequest`), Python 3 stdlib (auth helper and isolated Sway/D-Bus/PipeWire/HTTP test bench), `busctl`.

**Spec:** `docs/superpowers/specs/2026-12-18-multiroom-handoff-design.md`

## Global Constraints

- Zero UI changes and zero new values in `config/Theme.qml`.
- Zero new permanent daemons and zero new system/Python packages (`deps/` unchanged beyond doc note).
- No hardcoded hostnames, DAC names, headset names, or Spotify credentials in Git.
- Private credentials live in `~/.config/qs-desktop.local/spotify.json` (`0700` dir, `0600` file), read-only for Quickshell; any rotated PKCE `refresh_token` is stored atomically in `$XDG_STATE_HOME/qs-desktop/spotify-token.json` (`0700` dir, `0600` file); tokens are never logged or passed in command-line argv.
- Dormant when no Snapcast sink or `ShairportSync` exists; isolated under `QS_TEST=1` unless `QS_HANDOFF_TEST=1`.
- Prepare and verify all QML changes on an isolated scratchpad copy before copying atomically into the live repository (`CLAUDE.md` rule 1).

## Review Focus

1. **Spotify API slow/offline/401/500 during local switch** — `DropSession` must still execute reliably so AirPlay and Salon never stay stuck playing.
2. **Transient `ShairportSync` `Playing` flicker while dropping** — cooldown window must prevent the sink from bouncing back to `Multiroom`.
3. **User switches back to `Multiroom` while handoff HTTP is in flight** — stale request must be aborted/ignored by generation counter so Spotify isn't transferred while on `Multiroom`.
4. **PKCE `refresh_token` rotation across reloads** — rotated token persisted in `0700`/`0600` state file without modifying `~/.config/qs-desktop.local/spotify.json`, and invalidated if `spotify.json` is regenerated (`created_at` or `client_id` changed).
5. **Non-Spotify AirPlay (YouTube/podcast) with Spotify open in pause** — `GET /v1/me/player` sees `is_playing: false` or 204, so AirPlay drops cleanly without starting Spotify.

---

### Task 1: One-shot Spotify OAuth PKCE helper (`scripts/spotify-auth.py`)

**Files:**
- Create: `scripts/spotify-auth.py`
- Test: `scripts/test-multiroom-handoff.py` (Part 1 — PKCE auth unit & loopback tests)

**Interfaces:**
- Produces in `scripts/spotify-auth.py`:
  - `generate_pkce() -> tuple[str, str]` (returns `(code_verifier, code_challenge_s256)`)
  - `build_authorize_url(client_id: str, redirect_uri: str, code_challenge: str, state: str, auth_url: str = ...) -> str`
  - `exchange_code(client_id: str, code: str, redirect_uri: str, code_verifier: str, token_url: str = ...) -> dict`
  - `save_credentials(path: Path, client_id: str, refresh_token: str, device_name: str = "") -> dict` (atomic `0700`/`0600`, refuses symlinks, writes `{client_id, refresh_token, device_name, created_at}`)
  - CLI `main(argv=None) -> int` supporting `--client-id`, `--device-name`, `--port` (default `8888`), `--output` (default `~/.config/qs-desktop.local/spotify.json`), `--no-browser`, `--auth-url`, `--token-url`.
- Consumes: Python 3 stdlib only.

- [ ] **Step 1: Write failing unit/loopback tests for `scripts/spotify-auth.py`** in `scripts/test-multiroom-handoff.py` covering:
  - `generate_pkce()` produces valid RFC 7636 verifier (43–128 chars) and exact SHA-256 base64url challenge without `=`.
  - `build_authorize_url()` targets `127.0.0.1` loopback redirect URI and requests scopes `user-read-playback-state user-modify-playback-state` with `code_challenge_method=S256`.
  - Local callback server rejects invalid `state` (400) and accepts valid `code` + `state`, exchanging it against a fake token endpoint and saving `0600` credentials inside a `0700` directory.
  - `save_credentials()` refuses a symlink target (`ValueError` / `OSError`).
- [ ] **Step 2: Run tests to verify they fail**
  Run: `python3 scripts/test-multiroom-handoff.py --auth-only`
  Expected: FAIL (`ModuleNotFoundError` / missing `scripts/spotify-auth.py`).
- [ ] **Step 3: Implement `scripts/spotify-auth.py`** with the exact interfaces above, strict `O_NOFOLLOW` + `0o600` temp-file + `os.replace`, and clear French CLI prompts/messages for creating the Spotify Dashboard app (`http://127.0.0.1:8888/callback`).
- [ ] **Step 4: Run tests to verify they pass**
  Run: `python3 scripts/test-multiroom-handoff.py --auth-only`
  Expected: ALL auth tests PASS.

---

### Task 2: Native Quickshell handoff service (`services/MultiroomHandoff.qml`) and `shell.qml` wiring

**Files:**
- Create (on scratchpad copy first, then copy atomically): `services/MultiroomHandoff.qml`
- Modify (on scratchpad copy first, then copy atomically): `shell.qml:30`
- Test: `scripts/test-multiroom-handoff.py` (Part 2 — isolated Sway + private D-Bus + private PipeWire + fake Spotify HTTP bench)

**Interfaces:**
- Consumes:
  - `Audio.sink`, `Audio.sinks`, `Audio.setDefaultSink(node)` (`services/Audio.qml`)
  - `Settings.hostname` (`config/Settings.qml`)
  - `Mpris.players.values` (`Quickshell.Services.Mpris`)
  - Credentials schema produced by Task 1 (`~/.config/qs-desktop.local/spotify.json`)
  - `busctl --user call org.gnome.ShairportSync /org/gnome/ShairportSync org.gnome.ShairportSync DropSession`
- Produces:
  - Singleton `MultiroomHandoff` with `IpcHandler { target: "handoff" }` exposing `status() -> string` (JSON `{ enabled, configured, deviceName, airplayActive, airplayPlaying, multiroomActive, spotifyOpen, busy, lastAction, lastError }`, no tokens).

- [ ] **Step 1: Add the full isolated bench suite to `scripts/test-multiroom-handoff.py`** (Sway headless + private D-Bus + private PipeWire/WirePlumber with `SnapcastMultiroom` + `local_dac` + `local_headset` + fake `ShairportSync` with `DropSession` + fake `Spotify` MPRIS + fake Spotify OAuth/API HTTP server) covering all 12 scenarios:
  1. AirPlay starts from `local_dac` → switches default sink to `SnapcastMultiroom`.
  2. AirPlay starts from `local_headset` → switches default sink to `SnapcastMultiroom`.
  3. Switch `Multiroom → local_dac` with Spotify closed → `DropSession` called, 0 Spotify HTTP requests.
  4. Switch `Multiroom → local_dac` with Spotify open but AirPlay playing non-Spotify (204 / `is_playing: false`) → `DropSession` called, no `PUT /v1/me/player`.
  5. Switch `Multiroom → local_dac` with Spotify open & playing on iPhone → `GET /v1/me/player` happens BEFORE `DropSession`, then `DropSession`, then `GET /v1/me/player/devices` + `PUT /v1/me/player` (`device_ids: [local_id]`, `play: true`).
  6. Anti-loop cooldown: `ShairportSync` `Playing` flicker immediately after `DropSession` does not pull sink back to `Multiroom`.
  7. Switch `local_dac → Multiroom` → no `DropSession`, no Spotify HTTP.
  8. AirPlay restarts after cooldown → switches back to `Multiroom`.
  9. Spotify API error (500/401) and timeout → `DropSession` STILL runs.
  10. PKCE `refresh_token` rotation → saved `0600` in `0700` state dir, source `spotify.json` untouched, reused after reload, reset if `spotify.json` `created_at` changes.
  11. Mid-handoff switch back to `Multiroom` → stale HTTP aborted/ignored, no `PUT /v1/me/player`.
  12. Zero QML warnings and clean dormant mode when no `Snapcast` sink exists.
- [ ] **Step 2: Run bench against scratchpad copy before implementing `MultiroomHandoff.qml` to verify it fails**
  Run: `python3 scripts/test-multiroom-handoff.py --source <scratchpad>`
  Expected: FAIL (`MultiroomHandoff` missing).
- [ ] **Step 3: Implement `services/MultiroomHandoff.qml` and register in `shell.qml` on scratchpad copy**:
  - `FileView` (read-only, `watchChanges: true`) on `configPath`; `FileView` on `tokenStatePath` for rotated refresh token seeding.
  - Secure persistence of rotated `refresh_token` via `Process` (`python3` one-liner receiving payload via stdin, writing `0700`/`0600` atomically with `O_NOFOLLOW`, never passing tokens in argv).
  - Generation counter `_gen` + `XMLHttpRequest` timeout timer + `Component.onDestruction` abort.
  - Hydration guard (`Pipewire.ready`) so initial startup/hot-reload does not misfire on pre-existing states.
  - Exact transition logic matching Spec & Review Focus.
- [ ] **Step 4: Run isolated bench on scratchpad copy**
  Run: `python3 scripts/test-multiroom-handoff.py --source <scratchpad>`
  Expected: ALL checks PASS, 0 QML warnings.

---

### Task 3: Independent Code Review, Live Deployment, Verification, Docs & Commit

**Files:**
- Copy atomically from scratchpad to repo: `services/MultiroomHandoff.qml`, `shell.qml`
- Modify: `docs/ARCHITECTURE.md`, `deps/README.md`, `PROGRESS.md`

- [ ] **Step 1: Dispatch fresh `code-reviewer` subagent** against the full diff and files (`services/MultiroomHandoff.qml`, `scripts/spotify-auth.py`, `scripts/test-multiroom-handoff.py`, `shell.qml`), checking correctness, security (tokens, `0600`, stdin vs argv, symlink safety), QML lifecycle, and `CLAUDE.md` rule 6.
- [ ] **Step 2: Reproduce any non-negligible finding on the bench, fix, and re-verify** until review approves.
- [ ] **Step 3: Copy files atomically into the repository**, verify real desktop is alive (`scripts/desktop.sh pid`, `scripts/ipc.sh handoff status`, zero new WARN/ERROR in live log), and run existing audio/media/snapcast/install regression suites (`scripts/test-media.py`, `scripts/test-multiroom-handoff.py`, `scripts/test-install.py`).
- [ ] **Step 4: Update `docs/ARCHITECTURE.md`, `deps/README.md`, and `PROGRESS.md`**, then commit cleanly on `master` (Conventional Commits).
