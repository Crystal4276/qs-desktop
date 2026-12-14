# Office Web Apps Automatic Upload Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically upload local Office files into PowerPoint, Word, and Excel Online when launched via "Open With", replacing the manual `Upload → Ctrl+L → Ctrl+V → Enter` routine.

**Architecture:** `dotfiles/webapps/open-file` enqueues the local file into a per-profile, short-lived, `0600` FIFO queue under `$XDG_RUNTIME_DIR/qs-desktop/office-upload/` (shared logic in `dotfiles/webapps/office_queue.py`) before execing Chromium. The existing native messaging host (`dotfiles/webapps/open-link`) identifies the calling Chromium profile via `/proc`, streams queued file bytes in 512 KiB chunks, and exposes `peek_upload` / `claim_upload` / `complete_upload` / `fallback_upload`. The existing MV3 extension (`dotfiles/webapps/open-links/`) injects `upload.js` solely on `{powerpoint,word,excel}.cloud.microsoft`, triggers the Upload button (`button[data-testid="0301"]` with locale fallback), intercepts `<input type="file">` activation in `world: "MAIN"` so no GTK picker opens, feeds the `File` via `DataTransfer` + `change`, and falls back to 1-click interception + clipboard/notification if the button is absent.

**Tech Stack:** Python 3 (stdlib only), Chromium Manifest V3 extension (`scripting`, `nativeMessaging`, `webNavigation`), `wl-clipboard`, `libnotify`, `unittest`, headless Chromium for end-to-end extension verification.

**Spec:** `docs/superpowers/specs/2026-12-14-office-auto-upload-design.md`

## Global Constraints

- Zero new packages, zero permanent daemon, zero open TCP port, zero QML changes, zero `.desktop` or `install.sh` changes.
- File size cap: `MAX_FILE_BYTES = 250 * 1024 * 1024` (250 MiB). Pending TTL: `PENDING_TTL_S = 120`. Claimed TTL: `CLAIMED_TTL_S = 300`.
- Queue permissions: directories `0700`, files `0600`, atomic write via temp file + `os.replace`.
- Strict profile isolation: `open-link` resolves `--user-data-dir` from `/proc` ancestor `cmdline` and never accepts a file path from Chromium/JS.
- Strict extension scoping: `host_permissions` and `content_scripts` restricted to `https://powerpoint.cloud.microsoft/*`, `https://word.cloud.microsoft/*`, `https://excel.cloud.microsoft/*`.
- Silent happy path: no clipboard overwrite and no notification when auto-upload triggers normally.
- Backward compatibility: `open-file [%f] -- <cmd>` contract, `open-link` `{ "url": ... }` handling, `scripts/monitor-processes.py`, `scripts/test-install.py`, and `scripts/test-monitor.py` remain intact.

## Review Focus

1. **Silent SSO redirect before Upload button renders** — `upload.js` uses non-destructive `peek_upload` and only claims after the button appears (or timeout), so a redirect to `login.microsoftonline.com` does not consume/lose the queued file. (Pinned in Task 2 & Task 4.)
2. **Files larger than Chromium's 1 MiB native messaging limit and files > 250 MiB** — 512 KiB raw chunks (~683 KiB base64 JSON) stream losslessly over `connectNative`, while > 250 MiB triggers immediate `wl-copy` + `notify-send` fallback in `open-file`. (Pinned in Task 1 & Task 2.)
3. **Cross-profile isolation and `upload_id` path traversal** — a different `--user-data-dir` sees `pending: false` and cannot claim another profile's file; invalid/traversal IDs like `../secret` are rejected before touching the filesystem. (Pinned in Task 1 & Task 2.)
4. **Back-to-back launches and concurrent claim race** — two rapid `open-file` calls create distinct FIFO entries; two concurrent `claim()` calls for the same `id` yield exactly one winner and one `None`. (Pinned in Task 1 & Task 2.)
5. **Missing/changed Upload button & prototype cleanup** — when no Upload button appears, `upload.js` arms the 1-click picker hook, invokes `fallback_upload`, and restores `EventTarget.prototype.dispatchEvent` / `HTMLElement.prototype.click` / `HTMLInputElement.prototype.showPicker` on intercept or timeout. (Pinned in Task 3 & Task 4.)

---

### Task 1: Shared Queue Module & `open-file` Launcher Relay

**Files:**
- Create: `dotfiles/webapps/office_queue.py`
- Modify: `dotfiles/webapps/open-file` (rewrite in Python 3, preserve executable bit `0755`)
- Create: `scripts/test-office-upload.py` (initial unit tests for queue & `open-file`)

**Interfaces:**
- Produces (`dotfiles/webapps/office_queue.py`):
  - Constants: `MAX_FILE_BYTES = 250 * 1024 * 1024`, `PENDING_TTL_S = 120`, `CLAIMED_TTL_S = 300`, `CHUNK_BYTES = 512 * 1024`
  - `queue_root() -> Path` (honors `QS_OFFICE_QUEUE_DIR`, else `$XDG_RUNTIME_DIR/qs-desktop/office-upload`, else `/tmp/qs-desktop-<uid>/office-upload`)
  - `profile_key(profile_dir: str) -> str` (first 32 hex chars of SHA-256 of `os.path.realpath(profile_dir)`)
  - `profile_dir_from_args(args: list[str]) -> str | None`
  - `profile_dir_from_proc(start_pid: int | None = None) -> str | None` (honors `QS_OFFICE_PROFILE_DIR` for tests)
  - `valid_id(upload_id: object) -> bool` (16–64 lowercase hex chars)
  - `prune(qdir: Path, now: float | None = None) -> None`
  - `enqueue(profile_dir: str, raw_target: str, now: float | None = None, max_bytes: int = MAX_FILE_BYTES) -> tuple[str, dict | str]`
  - `peek(profile_dir: str, now: float | None = None) -> dict | None`
  - `claim(profile_dir: str, upload_id: str, now: float | None = None, max_bytes: int = MAX_FILE_BYTES) -> dict | None`
  - `complete(profile_dir: str, upload_id: str) -> bool`
  - `take_claimed(profile_dir: str, upload_id: str, now: float | None = None) -> dict | None`
- Produces (`dotfiles/webapps/open-file`):
  - CLI `open-file [file] -- <command...>` (also accepts `file://` URI, symlinks keeping original basename, honors `QS_OFFICE_MAX_BYTES` for testing)

- [ ] **Step 1: Write failing unit tests for `office_queue` and `open-file` in `scripts/test-office-upload.py`**

Tests to include:
- `test_enqueue_peek_claim_complete_fifo`: enqueues two files back-to-back with spaces/accents, verifies `0700` dir / `0600` files, verifies `peek` is non-destructive and FIFO, verifies second `claim` on same `id` returns `None`, verifies `complete` deletes `.claimed`.
- `test_symlink_preserves_basename_and_file_uri`: enqueues a `file://` URI pointing to a symlink `deck.pptx -> target.bin`; verifies `name == "deck.pptx"` and `mime` matches `.pptx`.
- `test_expiry_pruning_and_sso_survival`: pending entry survives multiple `peek` calls within 120 s and is pruned after 121 s; `.claimed` pruned after 301 s.
- `test_profile_isolation_and_traversal_id`: profile B cannot `peek`/`claim`/`complete`/`take_claimed` profile A's entries; `../evil` and non-hex IDs return `None`/`False`.
- `test_size_cap_and_non_regular_file`: rejects directory and missing file (`invalid`); file exceeding `max_bytes` returns `("too_large", ...)`.
- `test_open_file_happy_path_no_clipboard_no_notify`: runs `dotfiles/webapps/open-file <pptx> -- <fake-chromium> --user-data-dir=<profile>` with stub `wl-copy` / `notify-send` in `PATH`; asserts Chromium receives zero file arg, queue has 1 entry, stub `wl-copy` and `notify-send` were NOT invoked.
- `test_open_file_without_file_execs_directly`: runs `open-file -- <fake-chromium> --user-data-dir=<profile>`; asserts zero queue entries and Chromium executed cleanly.
- `test_open_file_oversize_falls_back_to_clipboard`: runs `open-file` with `QS_OFFICE_MAX_BYTES=10` on a 32-byte file; asserts stub `wl-copy` received exact path, stub `notify-send` ran, queue is empty.

- [ ] **Step 2: Run `python3 scripts/test-office-upload.py` to verify RED**

Run: `python3 scripts/test-office-upload.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'office_queue'` / shell `open-file` invokes `wl-copy`).

- [ ] **Step 3: Implement `dotfiles/webapps/office_queue.py` and rewrite `dotfiles/webapps/open-file`**

Implement all functions in `office_queue.py` with strict `0700`/`0600` permissions, atomic write (`tempfile` + `os.chmod(0o600)` + `os.replace`), atomic claim (`os.replace` to `<id>.claimed`), `mimetypes` lookup (including explicit `.pptx`/`.docx`/`.xlsx`/`.pptm`/`.docm`/`.xlsm`/`.xlsb`/`.ppsx`/`.odp`/`.odt`/`.ods`/`.csv` fallback table), and `/proc` ancestor `--user-data-dir` resolution. Rewrite `open-file` in Python 3 using `office_queue.enqueue`, silent `os.execvp` on happy path, `DEVNULL`-detached `wl-copy` + `notify-send` on fallback/error. Keep executable permission (`0755`).

- [ ] **Step 4: Run `python3 scripts/test-office-upload.py -v` to verify GREEN**

Run: `python3 scripts/test-office-upload.py -v`
Expected: PASS (all Task 1 tests green).

- [ ] **Step 5: Commit Task 1**

```bash
git add dotfiles/webapps/office_queue.py dotfiles/webapps/open-file scripts/test-office-upload.py
git commit -m "feat(webapps): add per-profile Office upload queue and silent open-file relay"
```

---

### Task 2: Extend Native Messaging Host (`dotfiles/webapps/open-link`)

**Files:**
- Modify: `dotfiles/webapps/open-link`
- Modify: `scripts/test-office-upload.py` (add native messaging protocol tests)

**Interfaces:**
- Consumes: `office_queue` (`profile_dir_from_proc`, `peek`, `claim`, `complete`, `take_claimed`, `CHUNK_BYTES`, `MAX_FILE_BYTES`)
- Produces (`dotfiles/webapps/open-link` stdio native messaging protocol):
  - `{ "url": "https://..." }` → `{ "ok": bool }` (unchanged external link routing)
  - `{ "action": "peek_upload" }` → `{ "pending": true, "id": str, "name": str }` | `{ "pending": false }`
  - `{ "action": "claim_upload", "id": str }` → stream of `{ "type": "meta", "id", "name", "mime", "size" }`, N × `{ "type": "chunk", "data": "<base64>" }`, `{ "type": "done" }` (or `{ "type": "none" }` / `{ "type": "error", "reason": str }`)
  - `{ "action": "complete_upload", "id": str }` → `{ "ok": bool }`
  - `{ "action": "fallback_upload", "id": str }` → `{ "ok": bool }` (runs `wl-copy -- <path>` + `notify-send` using only server-stored record, then deletes it)

- [ ] **Step 1: Add failing native messaging tests to `scripts/test-office-upload.py`**

Tests to include (spawning real `dotfiles/webapps/open-link` with 4-byte LE framing):
- `test_open_link_url_backward_compat`: sends `{"url": "https://example.test"}` with stub `chromium` in `PATH` and `{"url": "javascript:alert(1)"}`; asserts `{"ok": True}` (stub invoked) and `{"ok": False}`.
- `test_open_link_peek_claim_chunked_complete`: enqueues a 1.3 MiB binary file (> 1 MiB Chromium limit!), calls `peek_upload` twice (still pending), calls `claim_upload` (verifies `meta` + 3 chunks each `< 1_000_000` JSON bytes + `done`, reassembled bytes equal original SHA-256), verifies second `claim_upload` returns `{"type": "none"}`, calls `complete_upload` (`{"ok": True}`).
- `test_open_link_profile_isolation_and_proc_detection`: spawns a child process with `--user-data-dir=<profileB>` in argv (or `QS_OFFICE_PROFILE_DIR`) while file is queued for `<profileA>`; asserts `peek_upload` returns `{"pending": False}` and `claim_upload` returns `{"type": "none"}`.
- `test_open_link_fallback_copies_queued_path_only`: claims a file, sends `{"action": "fallback_upload", "id": id}` with stub `wl-copy`/`notify-send`; asserts exact queued path copied and `.claimed` deleted; asserts calling `fallback_upload` with unknown/traversal ID returns `{"ok": False}` without invoking `wl-copy`.
- `test_open_link_rejects_file_grown_over_cap`: enqueues file under test `QS_OFFICE_MAX_BYTES`, appends bytes past cap before `claim_upload`; asserts `{"type": "error", ...}` and no oversize chunk emitted.

- [ ] **Step 2: Run `python3 scripts/test-office-upload.py -v` to verify RED**

Run: `python3 scripts/test-office-upload.py -v`
Expected: FAIL (`KeyError: 'url'` or wrong reply from old `open-link`).

- [ ] **Step 3: Implement upload actions in `dotfiles/webapps/open-link`**

Add clean `read_msg()` / `write_msg()` helpers, keep the existing `url` branch intact, and dispatch `peek_upload`, `claim_upload`, `complete_upload`, and `fallback_upload` against `office_queue`. Ensure `claim_upload` streams `CHUNK_BYTES` (512 KiB) directly from the open file descriptor while checking cumulative bytes against `max_bytes`. Ensure `fallback_upload` also handles an unclaimed pending `id` cleanly (claims then copies) so fallback works even if `claim_upload` wasn't called yet.

- [ ] **Step 4: Run `python3 scripts/test-office-upload.py -v` to verify GREEN**

Run: `python3 scripts/test-office-upload.py -v`
Expected: PASS (all Task 1 & Task 2 tests green).

- [ ] **Step 5: Commit Task 2**

```bash
git add dotfiles/webapps/open-link scripts/test-office-upload.py
git commit -m "feat(webapps): stream queued Office uploads through open-link native host"
```

---

### Task 3: Chromium Extension (`open-links`) Auto-Upload & MAIN-World Picker Hook

**Files:**
- Modify: `dotfiles/webapps/open-links/manifest.json`
- Modify: `dotfiles/webapps/open-links/background.js`
- Create: `dotfiles/webapps/open-links/upload.js`
- Modify: `scripts/test-office-upload.py` (add Node/JS unit tests + real headless Chromium `--load-extension` integration test)

**Interfaces:**
- Consumes: `open-link` native host actions (`peek_upload`, `claim_upload`, `complete_upload`, `fallback_upload`)
- Produces:
  - `manifest.json`: adds `"scripting"` permission, `host_permissions` and `content_scripts` (`upload.js`, `document_idle`) exclusively for `https://powerpoint.cloud.microsoft/*`, `https://word.cloud.microsoft/*`, `https://excel.cloud.microsoft/*`.
  - `background.js`: handles `qs:peek`, `qs:complete`, `qs:fallback`, `qs:arm`, `qs:disarm` messages and `"qs-upload"` Port streaming (only from tabs whose origin is in the 3 Office upload hosts).
  - `upload.js`: top-frame content script that peeks, waits up to 15 s for `button[data-testid="0301"]` (or visible Upload/Charger/Importer/Téléverser button), streams chunks into a `File`, arms MAIN-world hook (`EventTarget.prototype.dispatchEvent`, `HTMLElement.prototype.click`, `HTMLInputElement.prototype.showPicker`), clicks button, injects `DataTransfer` + `change` in microtask, completes, or falls back to 120 s 1-click hook + `qs:fallback`.

- [ ] **Step 1: Add failing end-to-end Chromium extension tests to `scripts/test-office-upload.py`**

Tests to include:
- `test_manifest_scoping`: validates `manifest.json` JSON, checks `host_permissions` and `content_scripts[0].matches` contain ONLY the 3 `*.cloud.microsoft/*` origins (never WhatsApp/Discord/Notion/Outlook/Copilot or `<all_urls>`).
- `test_chromium_extension_auto_upload_e2e`: launches real headless Chromium (`--headless=new --load-extension=<temp-copy-with-localhost-match>`) against a local Python HTTP test server serving a mock Microsoft 365 page (`button[data-testid="0301"]` rendered dynamically after 300 ms → appends `<input type="file" accept=".pptx">` to `document.body` → calls `input.dispatchEvent(new MouseEvent("click"))` → `change` handler POSTs `File` bytes to `/uploaded`). Enqueues a real 1.2 MiB binary `.pptx` via `open-file`, registers the real `open-link` native messaging manifest in the disposable Chromium profile, navigates to the mock page, and asserts:
  1. The `/uploaded` endpoint received the exact 1.2 MiB payload byte-for-byte with original filename and MIME type (0 clicks!).
  2. Queue and `.claimed` file are empty after completion.
  3. Native prototypes (`dispatchEvent`, `click`, `showPicker`) are restored after intercept.
- `test_chromium_extension_fallback_one_click_e2e`: serves a page where the Upload button does NOT match auto-selectors initially (so auto-click times out quickly using a short test query/override or waits cleanly, then user clicks a custom button that calls `input.dispatchEvent(new MouseEvent("click"))`). Verifies `fallback_upload` invoked stub `wl-copy` + `notify-send`, AND clicking the button still injected the file without opening a native dialog and restored prototypes.
- `test_chromium_extension_noop_when_nothing_queued`: opens mock page with empty queue; asserts Upload button is NOT clicked, zero upload POSTs, and MAIN-world hook is never injected.

- [ ] **Step 2: Run `python3 scripts/test-office-upload.py -v` to verify RED**

Run: `python3 scripts/test-office-upload.py -v`
Expected: FAIL (`manifest.json` missing `scripting`/`content_scripts`, `upload.js` missing).

- [ ] **Step 3: Implement `manifest.json`, `background.js`, and `upload.js`**

- Update `manifest.json` with `"scripting"`, `host_permissions`, and `content_scripts`.
- Update `background.js` with Office host guard (`isOfficeHost(url)`), `onMessage` (`qs:peek`, `qs:complete`, `qs:fallback`, `qs:arm`, `qs:disarm`), `onConnect` (`qs-upload` port bridging `connectNative(HOST)` cleanly with disconnect cleanup), and `armMainHook` / `disarmMainHook` (stored via `Symbol.for("qs_office_upload_hook")`, restoring all 3 native methods immediately on intercept, explicit disarm, or timeout).
- Create `upload.js` with:
  - top-frame check (`window === window.top`);
  - non-destructive `qs:peek`;
  - `MutationObserver` button watcher (`button[data-testid="0301"]`, then visible Upload/Charger/Importer/Téléverser fallback);
  - chunked `Port` reader decoding base64 chunks into `Uint8Array` parts → `new File(parts, meta.name, { type: meta.mime })`;
  - `nonce`-scoped `CustomEvent` listener capturing the tagged `<input type="file">` synchronously and assigning `inp.files = dt.files` + dispatching `new Event("change", { bubbles: true })` in `queueMicrotask`;
  - fallback path (120 s 1-click hook + `qs:fallback`) if button absent after 15 s or click doesn't trigger an `<input type="file">` within 5 s.
  - clean `pagehide` disarm so unloading never leaves stale hooks.

- [ ] **Step 4: Run `python3 scripts/test-office-upload.py -v` to verify GREEN**

Run: `python3 scripts/test-office-upload.py -v`
Expected: PASS (all unit + real headless Chromium E2E tests green).

- [ ] **Step 5: Commit Task 3**

```bash
git add dotfiles/webapps/open-links/manifest.json dotfiles/webapps/open-links/background.js dotfiles/webapps/open-links/upload.js scripts/test-office-upload.py
git commit -m "feat(webapps): auto-upload queued Office files in open-links extension"
```

---

### Task 4: Regression Verification, Independent Code Review & Documentation

**Files:**
- Modify: `docs/ARCHITECTURE.md` (§ 7.10 Web apps)
- Modify: `deps/README.md` (table « Web apps et ne pas déranger »)
- Modify: `PROGRESS.md` (new top entry documenting changes, tests, and manual checks)
- Commit: `docs/superpowers/specs/2026-12-14-office-auto-upload-design.md` and `docs/superpowers/plans/2026-12-14-office-auto-upload.md`

- [ ] **Step 1: Run full regression suite**

Run:
- `python3 scripts/test-office-upload.py -v`
- `python3 scripts/test-install.py`
- `python3 scripts/test-monitor.py`
- `python3 scripts/test-browser-links.py`
- `./scripts/desktop.sh pid`

Expected: 0 failures across all test suites, real desktop PID alive.

- [ ] **Step 2: Run fresh-context independent code review (`code-reviewer` subagent)**

Review the entire branch diff for security, race conditions, error handling, edge cases, and adherence to `CLAUDE.md`. Reproduce and fix any blocking, important, or minor findings with TDD tests, then re-verify.

- [ ] **Step 3: Update documentation and commit**

Update `docs/ARCHITECTURE.md` § 7.10, `deps/README.md`, and `PROGRESS.md` (listing real-world manual test with Nemo → Open With → PowerPoint / Word / Excel). Re-run verification commands, confirm `git status` is clean, and commit.
