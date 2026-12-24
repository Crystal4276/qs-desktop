# Multiroom Host Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Version all 15 PipeWire, WirePlumber, Snapcast, AirPlay 2, systemd, and `/etc` host configurations in `dotfiles/multiroom/` and deploy them idempotently and reversibly via `scripts/multiroom-setup.py` + opt-in `install.sh` integration.

**Architecture:** Static configs and `@@KEY@@` templates live under `dotfiles/multiroom/`, parameterized solely by a Git-ignored local JSON file (`hosts/multiroom-host.local.json`). `scripts/multiroom-setup.py` (Python 3 stdlib only) validates inputs strictly, checks required packages before writing (exit 3 on missing optional/AUR deps), manages separate user and system state registries with backups and manual-edit preservation, patches `/etc/avahi/avahi-daemon.conf` surgically, and integrates opt-in into `install.sh`.

**Tech Stack:** Python 3 (stdlib only), Bash (`install.sh`), PipeWire, WirePlumber, Snapcast, Shairport-Sync, systemd, Avahi.

**Spec:** `docs/superpowers/specs/2026-12-24-multiroom-host-setup-design.md`

## Global Constraints

- Public repo: zero private IPv4 (RFC 1918/CGNAT), zero `/home/<user>` paths, zero machine-specific DAC/interface names in tracked files; verified by `scripts/check-publication.py`.
- Zero new package dependencies: `scripts/multiroom-setup.py` uses Python 3 stdlib only.
- Arch Linux host only; `install.sh` never installs AUR/optional packages (`snapcast`, `shairport-sync`, `nqptp`, `avahi`) and stays completely silent when `hosts/multiroom-host.local.json` is absent.
- Strict input validation: IPv4 via `ipaddress.IPv4Address`, Linux interface `^[a-zA-Z0-9_.:-]{1,15}$`, TCP port `1024..65535`, `tcpRetries2` in `5..15`, `sessionTimeout` == `0` or `>= 60` (`<= 3600`), `hostId` mandatory whenever `localSink` is set, no control chars/quotes/newlines, symlink refusal on all target/state/backup paths.
- Runtime portability: FIFO path derived from target UID (`/run/user/<uid>/snapfifo` or `--runtime-dir`), `$HOME` via `%h` in systemd units and resolved path in `snapserver.conf`/`shairport-sync.conf`.
- Exit code `3` on missing required binaries/files (no partial writes); idempotent re-run restarts zero services when nothing changed.

## Review Focus

- **Symlink parent or symlink target injection** under `--home` or `--root` (e.g., symlinked `~/.config/snapcast` or `/etc/sysctl.d/99-airplay-tcp.conf`): must refuse before writing or unlinking anything.
- **Toggling options off (`airplay: true → false`, `remoteIp: IP → null`, `localSink: sink → null`)** including when files were previously adopted on first run: must delete obsolete dedicated files, restore `/etc/avahi/avahi-daemon.conf` from its pre-install backup, disable only units this tool enabled, and preserve `.uninstall-<stamp>` copies if manually edited after install.
- **`/etc/avahi/avahi-daemon.conf` variants** (commented `#use-ipv6=yes`, existing `use-ipv6=yes`, missing `[publish]` or missing keys, trailing whitespace): must produce valid INI with exact `use-ipv6=no` under `[server]` and `publish-aaaa-on-ipv4=no` under `[publish]`, idempotent on re-run, byte-identical on restore.
- **Unreadable or corrupted state / invalid JSON / unknown or malformed fields** (`localSink` without `hostId`, `airplay.enabled: true` without `interface`, `remoteIp: "127.0.0.1"`, bool passed as int `tcpRetries2: true`, quotes/newlines in `airplay.name` or `localSink`): must fail cleanly with exit 1/2 before writing any file.
- **Coexistence conflict (`hosts/multiroom-host.local.json` + `hosts/multiroom-server.local`)** in both `multiroom-setup.py` and `install.sh`: must abort before writing configs so a host never creates a self-loop tunnel.

---

### Task 1: Templates, Example Config, and Publication Guard

**Files:**
- Create: `hosts/multiroom-host.example.json`
- Create: `dotfiles/multiroom/pipewire/60-snapcast-fifo.conf.in`
- Create: `dotfiles/multiroom/pipewire/60-multiroom.conf.in`
- Create: `dotfiles/multiroom/pipewire-pulse/65-tcp-hardening.conf`
- Create: `dotfiles/multiroom/wireplumber/65-tcp-multiroom-access.conf`
- Create: `dotfiles/multiroom/snapcast/snapserver.conf.in`
- Create: `dotfiles/multiroom/shairport-sync/shairport-sync.conf.in`
- Create: `dotfiles/multiroom/systemd-user/snapserver.service.in`
- Create: `dotfiles/multiroom/systemd-user/snapclient.service.in`
- Create: `dotfiles/multiroom/systemd-user/pipewire-pulse-multiroom.socket.in`
- Create: `dotfiles/multiroom/systemd-user/pipewire-pulse-multiroom.service`
- Create: `dotfiles/multiroom/systemd-user/shairport-sync.service.d/10-multiroom.conf`
- Create: `dotfiles/multiroom/system/nqptp.service.d/10-restart.conf`
- Create: `dotfiles/multiroom/system/99-airplay-tcp.conf.in`
- Create: `dotfiles/multiroom/system/10-no-mdns.conf`
- Modify: `scripts/check-publication.py`
- Modify: `scripts/test-publication.py`

**Interfaces:**
- Produces: Template files using `@@KEY@@` markers consumed by `scripts/multiroom-setup.py`; `private_path()` blocking `multiroom-host{,.local,.json,.local.json}` while allowing `hosts/multiroom-host.example.json`.

- [ ] **Step 1: Add failing privacy tests to `scripts/test-publication.py`**
  Add `hosts/multiroom-host.local.json`, `hosts/multiroom-host.local`, `hosts/multiroom-host`, `hosts/multiroom-host.json` to `test_private_paths_blocked` and `hosts/multiroom-host.example.json` to `test_public_paths_allowed`.
- [ ] **Step 2: Run `python3 scripts/test-publication.py -v` and confirm RED**
  Expected: FAIL on `hosts/multiroom-host` and `hosts/multiroom-host.json`.
- [ ] **Step 3: Update `scripts/check-publication.py` and create `hosts/multiroom-host.example.json` + all 14 files under `dotfiles/multiroom/`**
  Match exact runtime parameters from the spec (PipeWire `Dummy-Driver` `960/48000`, `session.suspend-timeout-seconds = 1`, `pcm` `48000:16:2`, `chunk_ms = 20`, `buffer = 200`, `dryout_ms = 500`, `mode=read`, `vernier`, `volume_range_db = 40`, `dasl_tapered`, `session` D-Bus/MPRIS, `max-clients = 8`, `block-record-stream`/`block-sink-volume`/`block-source-volume`, `FreeBind=yes`, `BindsTo=snapserver.service`).
- [ ] **Step 4: Run `python3 scripts/test-publication.py -v` and confirm GREEN**
- [ ] **Step 5: Commit Task 1**

---

### Task 2: Config Loading, Strict Validation, Template Rendering, and Avahi INI Patcher

**Files:**
- Create: `scripts/multiroom-setup.py` (core pure functions + CLI skeleton)
- Create: `scripts/test-multiroom-setup.py` (unit tests for config, rendering, Avahi patcher)

**Interfaces:**
- Consumes: `dotfiles/multiroom/**` from Task 1.
- Produces:
  - `load_config(path: Path) -> HostConfig`
  - `render_user_files(cfg: HostConfig, home: Path, runtime_dir: Path, templates_dir: Path) -> dict[str, str]`
  - `render_system_files(cfg: HostConfig, templates_dir: Path) -> dict[str, str]`
  - `patch_avahi_conf(text: str) -> str`

- [ ] **Step 1: Write failing unit tests in `scripts/test-multiroom-setup.py`**
  Cover: valid full/minimal configs, defaults, rejecting `localSink` without `hostId`, rejecting `airplay.enabled` without `interface`, rejecting loopback `remoteIp`, rejecting bool-as-int (`tcpRetries2: true`, `port: true`), rejecting quotes/newlines/control chars in `localSink`/`hostId`/`airplay.name`/`waitService`, rejecting invalid `sessionTimeout` (e.g. 30), rendering all 4 combinations (full, no-airplay, no-remoteIp, no-localSink), and `patch_avahi_conf` across commented/uncommented/missing-section/idempotent cases.
- [ ] **Step 2: Run `python3 scripts/test-multiroom-setup.py -v` and confirm RED**
- [ ] **Step 3: Implement `HostConfig`, `load_config`, `render_user_files`, `render_system_files`, `patch_avahi_conf` in `scripts/multiroom-setup.py`**
- [ ] **Step 4: Run `python3 scripts/test-multiroom-setup.py -v` and confirm GREEN**
- [ ] **Step 5: Commit Task 2**

---

### Task 3: Full Install / Uninstall / Status State Engine and Preflight

**Files:**
- Modify: `scripts/multiroom-setup.py`
- Modify: `scripts/test-multiroom-setup.py`

**Interfaces:**
- Consumes: Task 2 pure functions.
- Produces: Complete CLI `scripts/multiroom-setup.py [--config FILE] [--dry-run] [--user-only|--system-only] [--no-start|--activate-only] [--root DIR] [--home DIR] [--runtime-dir DIR] {install|uninstall|status}` with exit codes `0` (ok), `1` (error/conflict), `2` (CLI usage), `3` (missing required packages/binaries).

- [ ] **Step 1: Write failing integration tests in `scripts/test-multiroom-setup.py`**
  Cover (all isolated via `--root`, `--home`, `--runtime-dir`, fake `PATH` stubs):
  - Full `install` (11 user + 4 system files written, `avahi-daemon.conf` patched, state JSON written, `status` reports clean).
  - Second `install` is idempotent (0 changes, no redundant backups).
  - `--dry-run` writes nothing and reports planned changes.
  - Missing package preflight (missing `snapserver`, missing `shairport-sync`/`nqptp`/`avahi-daemon`, missing `/etc/avahi/avahi-daemon.conf`) exits `3` and writes zero files; `--dry-run` warns without failing fatally or exits cleanly with notice.
  - Conflict when `hosts/multiroom-server.local` coexists with `hosts/multiroom-host.local.json`: exits `1`, writes nothing.
  - Adoption of pre-existing hand-crafted files creates `.bak-<stamp>` only when content differs; subsequent feature toggle-off (`airplay: true → false`, `remoteIp: IP → null`, `localSink: sink → null`) deletes obsolete dedicated files and restores `/etc/avahi/avahi-daemon.conf` byte-for-byte without resurrecting old hand-crafted files.
  - Manual post-install edit preserved as `.bak-<stamp>` on re-install and `.uninstall-<stamp>` on uninstall/toggle-off.
  - `uninstall` cleans all managed files, restores `avahi-daemon.conf`, preserves pre-existing enabled state of `avahi-daemon` while disabling only self-enabled units (verified via mock `systemctl` command log when exercised), and removes empty state cleanly.
  - Symlink refusal on target file, parent directory, state dir, and `avahi-daemon.conf`.
  - Ordering check (system before user in full install; `--user-only --no-start` skips unit activation; `--system-only` cleans up when `airplay.enabled` becomes `false` and system state exists).
- [ ] **Step 2: Run `python3 scripts/test-multiroom-setup.py -v` and confirm RED**
- [ ] **Step 3: Implement preflight, safe path/symlink guards, state persistence, install/uninstall/status, selective daemon control, and sudo re-exec in `scripts/multiroom-setup.py`**
- [ ] **Step 4: Run `python3 scripts/test-multiroom-setup.py -v` and confirm GREEN**
- [ ] **Step 5: Commit Task 3**

---

### Task 4: Opt-in `install.sh` Integration and Regression Tests

**Files:**
- Modify: `install.sh`
- Modify: `scripts/test-install.py`

**Interfaces:**
- Consumes: `scripts/multiroom-setup.py` CLI (`--user-only --no-start`, `--system-only`, `--user-only --activate-only`, `uninstall`, exit code `3`).
- Produces: `step_multiroom_host_user` (in `step_configs`), `step_multiroom_host_system` (end of `step_system`, after `step_zerotier`), and uninstall hooks in `uninstall()`.

- [ ] **Step 1: Add failing tests to `scripts/test-install.py`**
  Clean `hosts/multiroom-host.local.json` in temp repo setup; add tests verifying:
  - Absent `hosts/multiroom-host.local.json` → silent no-op (zero multiroom files created).
  - Present `hosts/multiroom-host.local.json` with stub `snapserver`/`snapclient`/PipeWire → `--dry-run` plans without writing, real `--no-system --no-packages` stages user configs, second run idempotent, `--uninstall --no-system` removes user configs.
  - Missing `snapserver` binary → exit code 3 handled gracefully via `later`, `install.sh` still finishes cleanly.
  - Coexistence of `hosts/multiroom-host.local.json` and `hosts/multiroom-server.local` → fails with explicit conflict message before writing.
- [ ] **Step 2: Run `python3 scripts/test-install.py` and confirm RED on new checks**
- [ ] **Step 3: Implement `step_multiroom_host_user`, `step_multiroom_host_system`, and uninstall hooks in `install.sh`**
- [ ] **Step 4: Run `bash -n install.sh && python3 scripts/test-install.py && python3 scripts/test-uninstall.py -v` and confirm GREEN**
- [ ] **Step 5: Commit Task 4**

---

### Task 5: Documentation, Live Parity Verification on `terrier`, Independent Review, and Final Checks

**Files:**
- Modify: `README.md`
- Modify: `deps/README.md`
- Modify: `docs/ARCHITECTURE.md`
- Modify: `PROGRESS.md`

- [ ] **Step 1: Update documentation (`README.md`, `deps/README.md`, `docs/ARCHITECTURE.md`, `PROGRESS.md`)**
  Document `hosts/multiroom-host.example.json` / `hosts/multiroom-host.local.json`, `scripts/multiroom-setup.py`, required optional/AUR packages, and record both today's AirPlay/TCP/mDNS fix on `terrier` and this host-setup consolidation in `PROGRESS.md` (clearing the stale « non encore poussée » note).
- [ ] **Step 2: Verify parity on `terrier` via non-destructive `--dry-run` + `status` against a temporary config in `/tmp` (deleted immediately after)**
  Confirm the rendered 15 files match `terrier`'s live configuration semantically and byte-for-byte on all key settings without touching live audio.
- [ ] **Step 3: Run full test & privacy suite**
  `python3 -m py_compile scripts/multiroom-setup.py scripts/test-multiroom-setup.py scripts/check-publication.py scripts/test-publication.py scripts/test-install.py`, `bash -n install.sh`, `python3 scripts/test-multiroom-setup.py -v`, `python3 scripts/test-publication.py -v`, `python3 scripts/test-install.py`, `python3 scripts/test-uninstall.py -v`, `python3 scripts/test-bench-isolation.py -v`, `scripts/check-publication.py HEAD origin/master`, and `scripts/desktop.sh pid`.
- [ ] **Step 4: Dispatch fresh `code-reviewer` subagent across the whole diff, fix any findings, and re-verify**
- [ ] **Step 5: Commit docs + any review fixes, re-run `scripts/check-publication.py`, and report concisely**
