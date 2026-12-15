# Thunderbird Calendar Reminders Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Thunderbird's tiled `calendar-alarm-dialog.xhtml` window with a grouped `qs-desktop` notification popup (breaking through Do Not Disturb) and a live card at the top of the bell panel, with full Thunderbird reminder actions (*Dismiss*, *Snooze* presets + custom, *Details*, clickable meeting link, *Snooze all* / *Dismiss all*) and automatic fallback to Thunderbird's native window.

**Architecture:** `mcp-thunderbird`'s existing `mcpCalendar` Experiment intercepts `CalAlarmMonitor` in memory (never writing `prefs.js`) while at least one subscriber is connected (plus a 5 s reload grace timer), buffering Thunderbird's 2-minute calendar reloads (`onRemoveAlarmsByCalendar` → `onAlarmsLoaded`) and keying reminders by a UUID per effective trigger time. `mcp_thunderbird/bridge.py` adds a non-blocking coalescing `_ReminderHub` and 5 validated reminder action ops on its existing `$XDG_RUNTIME_DIR/mcp-thunderbird.sock` (`0600`) without exposing any MCP tool. `qs-desktop` connects directly via native `Quickshell.Io.Socket` in a new `services/Reminders.qml` singleton (enabled only when `Settings.remindersSocket` is set) and renders two shared QML components (`SnoozePicker.qml`, `RemindersList.qml`) inside `NotificationPopups.qml` and `NotificationsPanel.qml`, leaving `Notifs.qml` untouched and adding zero `Theme.qml` tokens, zero processes, and zero packages.

**Tech Stack:** Python 3.14 stdlib (`socket`, `threading`, `queue`, `pytest`), Thunderbird 160 MailExtension Experiment (`CalAlarmMonitor`, `CalAlarmService`, Node `vm` tests), Quickshell 0.3.2 / Qt 6 QML (`Quickshell.Io.Socket`, `PersistentProperties`, `ScriptModel`, `WlrLayershell`), Sway headless bench (`scripts/test-reminders.py`).

**Spec:** `~/qs-desktop/docs/superpowers/specs/2026-12-15-calendar-reminders-design.md`

## Global Constraints

- Two repositories: `~/mcp-thunderbird` (Tasks 1–2, 5) and `~/qs-desktop` (Tasks 3–5).
- Zero new packages (`deps/` unchanged; `mcp-thunderbird` stays stdlib-only for `bridge.py`), zero new permanent daemon/process, zero open TCP/UDP port, zero `mcp_thunderbird.assistant` import from `bridge.py`.
- Zero new MCP tools in `mcp_thunderbird/server.py` (AI agents must never dismiss/snooze reminders).
- Thunderbird profile stays read-only: zero writes to `prefs.js`; no new Experiment files in `extension/` (do not modify `mcp_thunderbird/install.py` `FILES`).
- `qs-desktop` runs live from `~/qs-desktop`: never edit experimental QML directly in the live repo; write and verify on a temporary copy/bench first, then copy verified files atomically in one step. Target Quickshell instances by `--pid`, never `-c desktop`.
- Zero new tokens in `qs-desktop/config/Theme.qml`; zero inline `component X:` declarations in QML (new components live in their own files); avoid `WeakMap`, `flat`, `flatMap`, `Object.fromEntries` in QML JS; use `MouseArea` (not `TapHandler`) to absorb clicks.
- All reminder text (`title`, `location`, formatted time, `lastError`) rendered with `Text.PlainText`; only `http://` and `https://` URLs opened via `xdg-open`.
- No real personal data (emails, subjects, host paths) in code, tests, logs, or commits. Conventional Commits in both repos.

## File Structure

- **`~/mcp-thunderbird`**
  - Modify: `mcp_thunderbird/bridge.py` — reminder op validation in `_fields()`, `_ReminderHub` coalescing broadcaster, `subscribeReminders` streaming mode in `_client()` and `serve()`.
  - Modify: `extension/calendar/api.js` — `ensureReminderBridge()` / `teardownReminderBridge()` wrapping `CalAlarmMonitor` (`onAlarm`, `onRemoveAlarmsByItem`, `onRemoveAlarmsByCalendar`, `onAlarmsLoaded`), `triggerKey` → UUID tracking, reload staging, sound deduplication, silent close of `Calendar:AlarmWindow`, 5 s grace fallback, 6 API methods + `onRemindersChanged` event.
  - Modify: `extension/calendar/schema.json` — declarations for `setReminderSubscribers`, `dismissReminder`, `snoozeReminder`, `dismissAllReminders`, `snoozeAllReminders`, `openReminder`, and `onRemindersChanged`.
  - Modify: `extension/background.js` — relay `kind: "reminders"` subscriber counts, `onRemindersChanged` broadcasts, `port.onDisconnect` reset to `0`, and 5 ops in `OPS`.
  - Modify: `extension/manifest.json` — bump `version` from `"0.11.0"` to `"0.12.0"`.
  - Modify: `tests/test_bridge.py` — `_ReminderHub`, validation, subscriber streaming, and non-exposure in `server.py`.
  - Create: `tests/js/reminders.js` — Node `vm` tests loading real `extension/calendar/api.js` against Thunderbird mocks.
  - Modify: `tests/test_calendar.py` — invoke `node tests/js/reminders.js` and assert manifest/schema/background wiring.
  - Modify: `PROGRESS.md` — record rollout and manual check items.
- **`~/qs-desktop`**
  - Modify: `config/Settings.qml` — `readonly property string remindersSocket: config.remindersSocket ?? ""`.
  - Modify: `hosts/terrier.json`, `hosts/corelabs-laptop.json` — add `"remindersSocket": "mcp-thunderbird.sock"`.
  - Modify: `shell.qml` — register `Reminders` in `background`.
  - Create: `services/Reminders.qml` — singleton `Socket` client, `PersistentProperties` (`tuckedKeys`), action dispatch, `IpcHandler { target: "reminders" }`.
  - Create: `modules/bar/SnoozePicker.qml` — 8 preset `PanelButton`s (`5m`–`1d`) + custom `PanelField` + unit toggles (`min`/`h`/`d`) + `OK`.
  - Create: `modules/bar/RemindersList.qml` — grouped header, scrollable `ScriptModel` list, per-row metadata/actions/inline `SnoozePicker`, read-only notice, `Snooze all` / `Dismiss all` footer, inline error.
  - Modify: `modules/notifications/NotificationPopups.qml` — critical-bordered popup wrapper above `NotificationCard`s, dynamic `WlrKeyboardFocus.OnDemand` while editing (not locked), middle/right-click tucking.
  - Modify: `modules/bar/NotificationsPanel.qml` — `PanelCard` wrapping `RemindersList` above `MediaCard`, `holdOpen: remindersList.expanded`, dynamic list cap + `historyList` floor when reminders are active, `closePicker()` on hide.
  - Modify: `modules/bar/Tray.qml` — include `Reminders.active.length > 0` in `notification-active` bell icon condition.
  - Create: `scripts/test-reminders.py` — isolated Sway headless + private D-Bus + fake Unix socket test bench covering service contract, UI interactions, 720p layout, reload persistence, and screenshots.
  - Modify: `docs/ARCHITECTURE.md`, `docs/THEME.md`, `PROGRESS.md` — document service, host key, notification behavior, and validation.

## Review Focus

1. **Invalid or privileged frames on a subscribed `bridge.py` socket (and rapid disconnect):** sending `{"op":"send","draft":"x"}`, `{"op":"subscribeReminders"}`, malformed JSON, `id: true`, or a 65-char `id` on a subscriber socket returns `{"kind":"reply",...,"ok":false}` without closing the subscription or running non-reminder ops; a line `> MAX_SOCKET_LINE` closes it; disconnecting immediately after connecting still notifies Thunderbird `count: 0`. *(Pinned in Task 1.)*
2. **Non-`DISPLAY` alarms, duplicate `triggerKey` entries, and string `X-MOZ-SNOOZE-TIME` on recurring occurrences:** `AUDIO`/`EMAIL` alarms delegate to `origOnAlarm` and never appear in snapshots; duplicate entries in `monitor.mAlarms` with the same `triggerKey` collapse to one item; a string `X-MOZ-SNOOZE-TIME-<nativeTime>` on `parentItem` is parsed via `cal.createDateTime` and produces a fresh UUID when snooze advances. *(Pinned in Task 2.)*
3. **Late `onAlarm` during 5 s grace timer, `calendar.alarms.show` toggled off, and mid-reload `dismiss`:** an alarm firing during the 5 s grace window is held without flashing Thunderbird's dialog and delivered on reconnect (or shown in the fallback dialog once the timer expires); setting `calendar.alarms.show = false` emits `reminders: []` and suppresses the fallback dialog; dismissing a staged reminder mid-reload removes it immediately and is not revived by `onAlarmsLoaded`. *(Pinned in Task 2.)*
4. **Disconnect mid-action & `QS_TEST=1` isolation:** closing the socket while an action awaits a reply clears `pending`/`inFlight` (buttons never stay stuck disabled after reconnect) while keeping `tuckedKeys`; malformed JSON lines do not clear `active`; under `QS_TEST=1` with `QS_REMINDERS_SOCKET` unset, `Reminders.qml` never connects to `$XDG_RUNTIME_DIR/mcp-thunderbird.sock` even when the host JSON sets `remindersSocket`. *(Pinned in Task 3.)*
5. **Invalid custom snooze input, remote dismissal while picker is open, and popup coexistence:** entering `0` or empty text in `SnoozePicker` marks `field.error = true` and sends nothing; dismissing the targeted reminder remotely resets `openPicker` to `""` and returns `keyboardFocus` to `None`; right-clicking the reminder popup closes normal `NotificationCard` popups and only tucks reminders (zero `dismiss` sent). *(Pinned in Task 4.)*

---

### Task 1: Bridge Streaming Hub and Reminder Validation (`mcp-thunderbird`)

**Files:**
- Modify: `~/mcp-thunderbird/mcp_thunderbird/bridge.py:45-67,335-395,530-622`
- Test: `~/mcp-thunderbird/tests/test_bridge.py`

**Interfaces:**
- Consumes: `NativeFrameWriter`, `_Relay`, `MAX_TO_THUNDERBIRD`, `MAX_SOCKET_LINE`, `MAX_SOCKET_CONCURRENT`, `serve(path, stdin, stdout, worker_factory=None)`.
- Produces:
  - Constants: `REMINDER_OPS = ("dismissReminder", "snoozeReminder", "dismissAllReminders", "snoozeAllReminders", "openReminder")`, `REMINDER_KEY = re.compile(r"^[A-Za-z0-9_{}-]{1,128}$")`, `MAX_REMINDER_SUBSCRIBERS = 8`, `MAX_REMINDER_KEYS = 200`, `MAX_SNOOZE_MINUTES = 5256000`, `REMINDER_WRITE_TIMEOUT = 2.0`.
  - Socket protocol on `$XDG_RUNTIME_DIR/mcp-thunderbird.sock`:
    - Subscribe: `{"op":"subscribeReminders"}\n` → keeps connection open, pushes `{"kind":"reminders","defaultSnoozeMinutes":int,"maxSnoozeMonths":int,"reminders":[...]}\n` (latest cached snapshot on join if present, then every update).
    - Actions (one-shot or on subscriber socket with optional `id` — `int` excluding `bool`, or non-empty `str` `<= 64` chars):
      - `dismissReminder`: `{"op":"dismissReminder","key":"..."}`
      - `snoozeReminder`: `{"op":"snoozeReminder","key":"...","minutes":1..5256000}`
      - `dismissAllReminders`: `{"op":"dismissAllReminders"}` (optional `"keys": [1..200 valid keys]`)
      - `snoozeAllReminders`: `{"op":"snoozeAllReminders","minutes":1..5256000}` (optional `"keys": [1..200 valid keys]`)
      - `openReminder`: `{"op":"openReminder","key":"..."}`
    - Subscriber action reply: `{"kind":"reply","id":<id>,"ok":bool,...}\n` (omit `"id"` only if caller omitted it).
  - Native messaging frames:
    - Host → extension: `{"kind":"reminders","type":"subscribers","count":int}` on `0 → 1` and `1 → 0` transitions (also `count` re-sent when `0 → 1` even before snapshot arrives).
    - Extension → host: `{"kind":"reminders",...}` (routed in `serve()` to `reminders.publish(message)`).
  - Class `_ReminderHub(writer: NativeFrameWriter, write_timeout: float = REMINDER_WRITE_TIMEOUT)` with `attach(conn) -> _Subscriber | None`, `detach(sub) -> None`, `publish(snapshot: dict) -> None`, `close() -> None`.

- [ ] **Step 1: Write failing tests in `~/mcp-thunderbird/tests/test_bridge.py`**

Add a `reminder_bridge(runtime_dir)` fixture exposing `(sock, ext_events, push_snapshot, set_reply, close_ext)` where `ext_events` records every `{kind: "reminders", ...}` frame written to the fake extension and `push_snapshot(payload)` writes `{kind: "reminders", **payload}` into `host_in`, plus tests:
- `test_reminder_subscribe_transitions_and_cached_snapshot`: connect sub 1 → assert `ext_events` receives `{"kind": "reminders", "type": "subscribers", "count": 1}`; `push_snapshot({"defaultSnoozeMinutes": 5, "maxSnoozeMonths": 6, "reminders": [{"key": "k1"}]})` → sub 1 reads snapshot; connect sub 2 → no duplicate `count: 1` event, sub 2 immediately reads cached snapshot; close sub 1 → no `count: 0`; close sub 2 → `ext_events` receives `count: 0`.
- `test_reminder_subscriber_cap_and_semaphore_release`: attach `MAX_REMINDER_SUBSCRIBERS` (8) subscribers; assert 9th receives `{"ok": False, "bridge": True, "error": "too many reminder subscribers"}` and closes; assert `fetch_raw` still succeeds while 8 subscribers remain open (and patch `MAX_SOCKET_CONCURRENT` to 2 to verify 4 subscribers succeed concurrently because `client_sem` is released on subscribe).
- `test_reminder_slow_subscriber_coalesces_and_does_not_block`: patch `REMINDER_WRITE_TIMEOUT = 0.2`; attach slow subscriber (tiny `SO_SNDBUF`, never reads) and healthy subscriber; push large snapshots in a loop; assert healthy subscriber receives the latest snapshot and `fetch_raw` completes in `< 1.0 s`, and slow subscriber is eventually detached (closing healthy sub triggers `count: 0`).
- `test_reminder_actions_one_shot_and_on_subscriber_socket`: test all 5 ops via one-shot socket (including `keys: ["k1", "k2"]` on bulk ops and omitted `keys`) and via subscriber socket with `id: 7` and `id: "r-1"` → asserts `{"kind": "reply", "id": 7, "ok": True, ...}`; also test an action whose `relay.ask` blocks 0.3 s does not delay a concurrent snapshot push to the same subscriber.
- `test_reminder_validation_rejects_malformed_and_privileged_frames`: parametrize invalid one-shot payloads (`key: ""`, `key: "a b"`, `key: "x"*129`, `minutes: 0`, `minutes: -5`, `minutes: True`, `minutes: 1.5`, `minutes: 5256001`, `keys: []`, `keys: ["k"]*201`, `keys: ["bad key"]`, `keys: "k1"`, `openReminder` missing `key`) → all return `ok: False`; on a subscriber socket, send `{"id": 1, "op": "send", "draft": "x"}`, `{"id": 2, "op": "subscribeReminders"}`, `{not json`, `{"id": true, "op": "dismissReminder", "key": "k1"}`, `{"id": "x"*65, "op": "dismissReminder", "key": "k1"}` → assert each yields `{"kind": "reply", ..., "ok": False}` and a subsequent valid `{"id": 3, "op": "dismissAllReminders"}` still succeeds on the same socket; send `b"a" * (MAX_SOCKET_LINE + 1)` → socket closes.
- `test_reminder_bridge_closes_subscribers_on_shutdown`: close fake extension pipe → subscriber socket reads EOF (`b""`).
- `test_reminder_ops_not_exposed_as_mcp_tools`: inspect registered tool names in `mcp_thunderbird/server.py` (or `mcp._tool_manager` / `list_tools`) and assert none of `dismiss`, `snooze`, `reminder` appear.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest ~/mcp-thunderbird/tests/test_bridge.py -k reminder -v`
Expected: FAIL (`ImportError` / `AttributeError` / `ok: False` on `subscribeReminders`).

- [ ] **Step 3: Implement `_ReminderHub`, `_fields()` reminder branches, and `subscribeReminders` in `~/mcp-thunderbird/mcp_thunderbird/bridge.py`**

- Add the constants and helpers `_valid_reminder_key`, `_valid_reminder_keys` (None omitted, else `isinstance(v, list) and 1 <= len(v) <= MAX_REMINDER_KEYS and all(_valid_reminder_key(k) for k in v)`), `_valid_snooze_minutes` (`type(v) is int and 1 <= v <= MAX_SNOOZE_MINUTES`), `_valid_reply_id` (`(type(v) is int) or (isinstance(v, str) and 1 <= len(v) <= 64)`).
- In `_fields(request)`: add branches for the 5 `REMINDER_OPS` returning strictly sanitized dicts (only include `"keys": list(keys)` when present).
- Implement `_ReminderHub`:
  - Each `_Subscriber` holds `conn`, a `threading.Condition`, `pending_snapshot: bytes | None`, `replies: collections.deque` (max 64), `closed: bool`, and a daemon writer thread. On wake, drain `replies` first then `pending_snapshot` (coalescing multiple snapshots into the latest), calling `conn.sendall(frame)` with `conn.settimeout(self._write_timeout)`; on any `OSError`, call `hub.detach(sub)` and exit.
  - `attach(conn)`: under lock, reject (`return None`) if closed or `len(self._subs) >= MAX_REMINDER_SUBSCRIBERS`; add `sub`, enqueue `self._latest` if set, check `notify_count = 1 if len(self._subs) == 1 else None`; start writer thread; **outside** lock call `self._notify_subscribers(1)` (catching `(OSError, ValueError)`). Wait — serialize `self._notify_subscribers` transitions (`0`/`1`) with a small dedicated lock or `last_notified` check so a rapid `0 → 1 → 0` race can never deliver `1` after `0` (send `count = 1 if self._subs else 0` whenever `count != self._last_notified`, using `NativeFrameWriter` inside a single notify lock).
  - `detach(sub)`: mark `sub.closed = True`, notify its condition, remove from `self._subs`, close `sub.conn` safely (ignoring `OSError`), trigger `_sync_subscriber_count()`.
  - `publish(snapshot)`: encode `json.dumps(snapshot).encode() + b"\n"`, store `self._latest`, set `sub.pending_snapshot = encoded` and wake each subscriber's condition (non-blocking, no socket I/O under lock).
  - `close()`: mark closed, detach all subscribers, wake all writers.
- In `_client(conn, relay, sem=None, reminders=None)`: track `released = False`; after parsing first line, if `req.get("op") == "subscribeReminders"` and `reminders is not None`: release `sem` immediately (`released = True`), attach via `reminders.attach(conn)` (if `None`, send `{"ok": False, "bridge": True, "error": "too many reminder subscribers"}\n` and return). Keep `conn.settimeout(reminders.write_timeout)` for the writer thread, and read subsequent frames via `select.select([conn], [], [], 0.5)` + `conn.recv(65536)` into a `bytearray` buffer (avoiding `BufferedReader` timeout quirks and exiting promptly when `sub.closed` becomes `True` or `recv` returns `b""`; close if a line exceeds `MAX_SOCKET_LINE`). Dispatch each valid `REMINDER_OPS` request on a daemon thread calling `relay.ask(fields)` and `sub.send_reply({"kind": "reply", **({"id": rid} if has_id else {}), **reply})` (bounded by a per-subscriber semaphore of 8 so a client cannot spawn unbounded threads) — thus a slow `relay.ask` never blocks subsequent reads or snapshot pushes. Always call `reminders.detach(sub)` in `finally`.
- In `serve()`: instantiate `reminders = _ReminderHub(writer)`, pass to `_client`, route `message.get("kind") == "reminders"` to `reminders.publish(message)`, and call `reminders.close()` in `finally`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest ~/mcp-thunderbird/tests/test_bridge.py ~/mcp-thunderbird/tests/test_native_messaging.py -v`
Expected: PASS (0 failures).

- [ ] **Step 5: Commit in `mcp-thunderbird`**

```bash
git -C ~/mcp-thunderbird add mcp_thunderbird/bridge.py tests/test_bridge.py
git -C ~/mcp-thunderbird commit -m "feat(bridge): add reminder subscription hub and action validation"
```

---

### Task 2: `mcpCalendar` Reminder Interception and `background.js` Relay (`mcp-thunderbird`)

**Files:**
- Modify: `~/mcp-thunderbird/extension/calendar/api.js:18-46,942-1257`
- Modify: `~/mcp-thunderbird/extension/calendar/schema.json`
- Modify: `~/mcp-thunderbird/extension/background.js:731-796`
- Modify: `~/mcp-thunderbird/extension/manifest.json:4`
- Create: `~/mcp-thunderbird/tests/js/reminders.js`
- Modify: `~/mcp-thunderbird/tests/test_calendar.py:330-343`

**Interfaces:**
- Consumes: Task 1's native messaging frames (`{kind: "reminders", type: "subscribers", count}` in, `{kind: "reminders", defaultSnoozeMinutes, maxSnoozeMonths, reminders}` out) and the 5 ops; Thunderbird `Cc["@mozilla.org/calendar/alarm-monitor;1"]`, `Cc["@mozilla.org/calendar/alarm-service;1"]`, `cal.alarms.calculateAlarmDate`, `NotificationSounds.playCustomSound`, `cal.window.{getCalendarWindow,goToCalendar}`, `restoreProperty`.
- Produces on `messenger.mcpCalendar`:
  - `setReminderSubscribers(count: integer) -> {subscribers: integer}`
  - `dismissReminder(key: string) -> {dismissed: true} | {gone: true}`
  - `snoozeReminder(key: string, minutes: integer) -> {snoozed: true, minutes: integer} | {gone: true}`
  - `dismissAllReminders(keys?: string[]) -> {dismissed: integer}`
  - `snoozeAllReminders(minutes: integer, keys?: string[]) -> {snoozed: integer, minutes: integer}`
  - `openReminder(key: string) -> {opened: true} | {gone: true}`
  - Event `onRemindersChanged` emitting `{defaultSnoozeMinutes: integer, maxSnoozeMonths: integer, reminders: ReminderItem[]}` where `ReminderItem` matches the spec's exact 12-field schema (`key`, `title`, `start`, `end`, `alarmTime`, `allDay`, `isTodo`, `location`, `locationUrl`, `calendar`, `calendarName`, `canSnooze`).
- `extension/manifest.json` `version`: `"0.12.0"`.

- [ ] **Step 1: Write failing Node VM test suite `~/mcp-thunderbird/tests/js/reminders.js` and hook it into `tests/test_calendar.py`**

Load real `extension/calendar/api.js` (and `extension/background.js` in a tiny harness for relay checks, or test `background.js` wiring directly in the same script) in a Node `vm` context with controllable fake timers (`setTimeout`/`clearTimeout` with `tick(ms)`), fake `CalAlarmMonitor` (`mAlarms`, `mWindowOpening`, `onAlarm`, `onRemoveAlarmsByItem`, `onRemoveAlarmsByCalendar`, `onAlarmsLoaded`), fake `CalAlarmService` (`wrappedJSObject`, `timezone`, `mLoadedCalendars`, `dismissAlarm`, `snoozeAlarm`, `removeAlarmsForItem`, `selectSnoozeAllEntries`), `NotificationSounds.playCustomSound` spy, `Services.{prefs,wm,ww,io}`, and `cal.{manager,alarms,acl,dtz,window,createDuration,createDateTime,getUUID}`. Cover:
1. Before any subscriber connects, `onAlarm` delegates to `origOnAlarm` (opens native window, never suppressed).
2. `setReminderSubscribers(1)` suppresses native `openWindow`, emits snapshot with `defaultSnoozeMinutes` (default `5` when pref `<= 0`), `maxSnoozeMonths`, sorted by `start` ascending, `calendar` rank matching sorted non-`storage` IDs (`-1` for `storage`), `locationUrl` extracting `https?://` with trailing punctuation stripped and ignoring `javascript:`/`file://`.
3. Non-`DISPLAY` alarms (`AUDIO`, `EMAIL`) delegate to `origOnAlarm` and never enter snapshots; duplicate `mAlarms` entries sharing the same `triggerKey` collapse to one item.
4. `calendar.alarms.show === false`: emits `reminders: []` and opens no fallback window on disconnect.
5. Sound plays on new alarm (respecting `playsound`, `maxsoundsperminute`, `soundType` `0`/`1`, `soundURL`), and is **skipped** when the same `triggerKey` re-fires during reload or synchronous `onModifyItem`; plays again when `X-MOZ-SNOOZE-TIME` advances (fresh UUID) or alarm time changes.
6. String `X-MOZ-SNOOZE-TIME-<nativeTime>` on `parentItem` for a recurring occurrence is parsed via `cal.createDateTime` and produces a fresh UUID when advanced.
7. Calendar reload (`mLoadedCalendars[calId] = false` + `onRemoveAlarmsByCalendar`): stages entries (no `reminders: []` flicker); `onAlarm` re-firing same `triggerKey` keeps exact UUID and skips sound; `onAlarmsLoaded(cal)` drops only un-refired entries; without `onAlarmsLoaded`, `1500 ms` timer drops un-refired entries; `unobserveCalendar` (`mLoadedCalendars[calId] !== false`) removes immediately.
8. Synchronous `onRemoveAlarmsByItem` + `onAlarm` (same `triggerKey`) in the same tick keeps UUID and skips sound across the `setTimeout(..., 0)` coalesced flush; real removal without re-add emits updated snapshot.
9. Mid-reload `dismissReminder` and `snoozeReminder` targeting a staged `key` remove the staged entry immediately, invoke `alarmService` without awaiting, and emit updated snapshot without waiting for `onAlarmsLoaded`.
10. Adoption on connect + silent close of existing `Calendar:AlarmWindow` (both already-loaded `readyState === "complete"` and in-flight `mWindowOpening` awaiting `load`): sets `gShutdownDetected = true` before `close()`; if subscriber drops before `load` finishes, does NOT close it.
11. `setReminderSubscribers(0)` starts `5000 ms` grace timer: an alarm firing during grace is held without opening dialog; reconnecting at `3000 ms` cancels timer and delivers it; staying disconnected to `5000 ms` opens `chrome://calendar/content/calendar-alarm-dialog.xhtml` with `monitor` argument; if `mAlarms` is empty, does not open.
12. `onShutdown(false)` cancels timers, restores all 4 original descriptors on `monitor`, and opens fallback dialog immediately if suppressed with active alarms; `onShutdown(true)` does not open dialog.
13. Actions (fire-and-forget, **allowed when `Services.io.offline === true`**):
    - `dismissReminder`: returns `{dismissed: true}` even when `dismissAlarm` returns a never-settling promise (or rejected promise without unhandled rejection); unknown key → `{gone: true}`.
    - `snoozeReminder`: decomposes `20160` min into `weeks: 2, minutes: 0` (no 16-bit short overflow), calls `normalize()`, rejects above `MAX_SNOOZE_MONTHS`, rejects `!canSnooze` (read-only), returns `{snoozed: true, minutes}` without awaiting, unknown key → `{gone: true}`.
    - `dismissAllReminders`: deduplicates by `parentItem.hashId`; when `keys` is supplied, only dismisses matching keys (leaving tucked key untouched).
    - `snoozeAllReminders`: skips `!canSnooze`, uses `selectSnoozeAllEntries` (handles `action: "remove"` and `action: "snooze"`), filters by `keys` when supplied, rejects above `MAX_SNOOZE_MONTHS`.
    - `openReminder`: calls `calWindow.focus()` + `calWindow.openEventDialogForViewing(item, true)` (and falls back to `cal.window.goToCalendar` when `getCalendarWindow()` returns `null`); unknown key → `{gone: true}`.
14. Task (`isTodo: true`) with only `dueDate` (or only `alarm.alarmDate` when both `entryDate`/`dueDate` absent) formats cleanly without throwing.
15. In `tests/test_calendar.py`, add `test_calendar_reminders_js()` asserting `manifest.json` version `"0.12.0"`, schema contains the 6 functions + `onRemindersChanged`, `background.js` contains the 5 ops and `setReminderSubscribers`, and `node tests/js/reminders.js <ext>` exits `0`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest ~/mcp-thunderbird/tests/test_calendar.py -k reminders -v`
Expected: FAIL.

- [ ] **Step 3: Implement reminder bridge in `api.js`, `schema.json`, `background.js`, and bump `manifest.json`**

- In `extension/calendar/api.js`:
  - Constants: `ALARM_DIALOG = "chrome://calendar/content/calendar-alarm-dialog.xhtml"`, `REMINDER_GRACE_MS = 5000`, `REMINDER_RELOAD_MS = 1500`, `MINUTES_PER_WEEK = 7 * 24 * 60`, `URL_RE = /https?:\/\/[^\s<>"]*[^\s<>".,;:!?)\]'…»”’]/i`.
  - Lazy getter for `NotificationSounds` (inside `playReminderSound`, so `owl_sync_guard.js` never fails on top-level import) and `getAlarmService()` / `getAlarmMonitor()` (returning `null` safely if `typeof Cc === "undefined"` or contract missing).
  - Implement the exact state machine and 6 functions from the spec (including clearing all `stagedByCalendar` entries and timers when `onAlarmsLoaded` is called without a `calendar` argument), reusing `restoreProperty` on `teardownReminderBridge(isAppShutdown)`. Call `ensureReminderBridge()` in `onStartup()` and `getAPI()`, and `teardownReminderBridge(Boolean(isAppShutdown))` in `onShutdown()`.
  - Keep `triggerKey` → UUID in `triggerToKey` (`Map`), purged only inside `flushReminderBroadcast()` (after `setTimeout(..., 0)`) and `setReminderSubscribers(count > 0)` against keys present in live `monitor.mAlarms` + `stagedByCalendar`. Wait: when `dismiss*`/`snooze*` fires on a live entry, `CalAlarmService` calls `removeAlarmsForItem` synchronously (scheduling flush); when `dismiss*`/`snooze*` fires on a staged entry, delete it from `stagedByCalendar` and call `scheduleReminderBroadcast()`.
  - Important detail on `defaultSnoozeMinutes`: `const raw = Services.prefs.getIntPref("calendar.alarms.defaultsnoozelength", 5); return raw > 0 ? raw : 5;`.
  - Important detail on `setReminderSubscribers(count)` returning snapshot vs emitting: emit via `emitReminderSnapshot()` immediately whenever `count > 0` (cancelling any pending coalesced timer so a newly attached subscriber gets an immediate fresh snapshot).
  - Important detail on `onRemindersChanged` `EventManager`: register/unregister callback in `reminderListeners` `Set`.
- In `extension/calendar/schema.json`: add the 6 functions (with `keys` optional `{type: "array", optional: true, items: {type: "string"}}` on `dismissAllReminders` and `snoozeAllReminders`) and `onRemindersChanged` event.
- In `extension/background.js`:
  - Add the 5 ops to `OPS`: for `dismissAllReminders` / `snoozeAllReminders`, pass `req.keys` only when `Array.isArray(req.keys)` (or omit otherwise).
  - Register `messenger.mcpCalendar?.onRemindersChanged?.addListener(payload => { if (nativePort) nativePort.postMessage({kind: "reminders", ...payload}); })`.
  - In `connect()` `port.onMessage`: handle `if (request && request.kind === "reminders")`: when `request.type === "subscribers"`, call `messenger.mcpCalendar?.setReminderSubscribers?.(request.count).catch(() => {})` and `return`.
  - In `port.onDisconnect`: when `nativePort === port`, call `messenger.mcpCalendar?.setReminderSubscribers?.(0).catch(() => {})`.
- In `extension/manifest.json`: set `"version": "0.12.0"`.

- [ ] **Step 4: Run full `mcp-thunderbird` test suite**

Run: `pytest ~/mcp-thunderbird/tests/ -v`
Expected: PASS (0 failures, including existing `owl_sync_guard.js`, `sidebar_panel.js`, `popup_close.js`, `test_install.py`).

- [ ] **Step 5: Commit in `mcp-thunderbird`**

```bash
git -C ~/mcp-thunderbird add extension/calendar/api.js extension/calendar/schema.json extension/background.js extension/manifest.json tests/js/reminders.js tests/test_calendar.py
git -C ~/mcp-thunderbird commit -m "feat(calendar): relay Thunderbird reminders to desktop subscribers"
```

---

### Task 3: `Settings.remindersSocket` and `services/Reminders.qml` (`qs-desktop`)

**Files:**
- Modify: `~/qs-desktop/config/Settings.qml:34-36`
- Modify: `~/qs-desktop/hosts/terrier.json:2-4`
- Modify: `~/qs-desktop/hosts/corelabs-laptop.json:2-4`
- Modify: `~/qs-desktop/shell.qml:24-30`
- Create: `~/qs-desktop/services/Reminders.qml`
- Create: `~/qs-desktop/scripts/test-reminders.py` (service contract tests; UI tests added in Task 4)

**Interfaces:**
- Consumes: Task 1's Unix socket protocol, `Settings.remindersSocket`, `Compositor.showAppWindow`, `Compositor.focusNextActivation`, `Launch.exec`, `Quickshell.Io.{Socket,SplitParser}`, `PersistentProperties`.
- Produces on `Reminders` singleton:
  - `readonly property var active` (array of `ReminderItem` objects)
  - `readonly property var popups` (subset of `active` whose `key` is not in `tuckedKeys`)
  - `readonly property bool connected`
  - `readonly property int defaultSnoozeMinutes` (default `5`)
  - `readonly property int maxSnoozeMonths` (default `1`)
  - `readonly property string lastError`
  - `readonly property bool busyAll`
  - `function isPending(key: string): bool`
  - `function dismiss(key: string): void`
  - `function snooze(key: string, minutes: int): void`
  - `function dismissAll(keys: var): void`
  - `function snoozeAll(minutes: int, keys: var): void`
  - `function open(key: string): void`
  - `function openUrl(url: string): void`
  - `function tuck(key: string): void`
  - `function tuckAll(): void`
  - `function clearError(): void`
  - `IpcHandler { target: "reminders" }`: `state(): string` (`{connected, count, popupCount, tuckedCount, lastError}`), `tuckAll(): void`.

- [ ] **Step 1: Prepare isolated scratchpad copy in `/tmp/qs-rem-work`**

Copy `~/qs-desktop` (excluding `.git`, `.shots`, `.agents`, `.codex`, `.aws`, `__pycache__`) to `/tmp/qs-rem-work` (per `docs/DEVELOPMENT.md`: never edit experimental QML directly in the live repo).

- [ ] **Step 2: Write failing service-level tests in `/tmp/qs-rem-work/scripts/test-reminders.py`**

Model on `scripts/test-notifications.py` (isolated Sway headless + private `dbus-run-session`, stubbed `nordvpn`/`systemctl`/`brightnessctl`/`notify-send`/`xdg-open` recording invocations to a file, `QS_TEST=1`, `GIO_USE_VFS=local`, `GVFS_DISABLE_FUSE=1`, custom `QS_REMINDERS_SOCKET` pointing to a fake Python Unix socket server). Add `--service-only` flag covering:
- `QS_TEST=1` with `QS_REMINDERS_SOCKET=""` and a decoy socket at `$XDG_RUNTIME_DIR/mcp-thunderbird.sock` plus `hosts/<hostname>.json` containing `"remindersSocket": "mcp-thunderbird.sock"` → `connected` stays `false`, decoy socket receives 0 connections.
- Starting before the fake socket exists, then binding the socket → reconnects within `4 s`, sends `{"op": "subscribeReminders"}`, receives snapshot → `count == 2`, `popupCount == 2`.
- Malformed JSON line sent by server → ignored, `count` stays `2`, no `ERROR`/`TypeError` in `qs.log`.
- `tuckAll()` → `count == 2`, `popupCount == 0`, `tuckedCount == 2`, zero `dismiss`/`snooze` sent; hot-reload (append comment to test `shell.qml`, wait for `"Configuration Loaded"`) → after reconnect + same snapshot, `popupCount == 0`, `tuckedCount == 2`; pushing snapshot with new key `k3` → `popupCount == 1`, `tuckedCount == 2`; pushing snapshot dropping `k1` → `tuckedCount == 1`.
- Action in flight when socket disconnects: send `dismiss("k1")` with server withholding reply, then close server → `isPending("k1")` resets to `false`, `active` clears to `[]`, `tuckedCount` preserved across disconnect; `reply` with `ok: false, error: "Too far"` sets `lastError == "Too far"`; next snapshot clears `lastError`.
- `openUrl("https://meet.example/abc")` invokes stub `xdg-open`; `openUrl("javascript:alert(1)")` and `openUrl("file:///etc/passwd")` do NOT invoke `xdg-open`.
- `dismissAll([])` / `snoozeAll(5, [])` send nothing; `snoozeAll(15, ["k2"])` sends `{"id": ..., "op": "snoozeAllReminders", "minutes": 15, "keys": ["k2"]}`.

- [ ] **Step 3: Implement `Settings.remindersSocket`, host files, `shell.qml`, and `services/Reminders.qml` in `/tmp/qs-rem-work`**

- `config/Settings.qml`: add `readonly property string remindersSocket: config.remindersSocket ?? ""`.
- `hosts/terrier.json` & `hosts/corelabs-laptop.json`: add `"remindersSocket": "mcp-thunderbird.sock"`.
- `shell.qml`: add `Reminders` to `background` array (and document in the comment above).
- `services/Reminders.qml`:
  - `socketPath`: if `Quickshell.env("QS_TEST")` → `Quickshell.env("QS_REMINDERS_SOCKET") ?? ""`; else if `!Settings.remindersSocket` → `""`; else if starts with `"/"` → `Settings.remindersSocket`; else `runtimeDir ? runtimeDir + "/" + Settings.remindersSocket : ""` where `runtimeDir = Quickshell.env("XDG_RUNTIME_DIR") || ""`.
  - `Socket` (`path: root.socketPath`, `connected: false`, `parser: SplitParser { onRead: line => root.handleLine(line) }`). Use `Component.onCompleted` and `onSocketPathChanged` to trigger `connectNow()`; `Timer { id: reconnect; interval: 2000; onTriggered: root.connectNow() }`. In `connectNow()`: if `!socketPath` close and stop timer; else set `socket.connected = false; socket.connected = true;`. On `onConnectedChanged`: if `connected`, reset `reconnect.stop()`, `socket.write(JSON.stringify({ op: "subscribeReminders" }) + "\n"); socket.flush();`; else clear `active = []`, `pending = ({})`, `inFlight = ({})`, and if `socketPath !== ""` call `reconnect.restart()`. On `onError`: do not spam `console.warn`; if `!socket.connected && socketPath !== ""` call `reconnect.restart()`.
  - `PersistentProperties { id: persist; reloadableId: "reminders"; property string tucked: "[]"; property bool ready: false }`: on `onLoaded`, merge parsed `tucked` with any keys already in `root.tuckedKeys` (deduplicated), set `ready = true`. Helper `saveTucked()` updates `persist.tucked = JSON.stringify(tuckedKeys)` when `persist.ready`.
  - `handleLine(line)`: parse JSON inside `try/catch` (ignore malformed lines without touching `active`); handle `msg.kind === "reminders"` (update `active`, `defaultSnoozeMinutes`, `maxSnoozeMonths`, clear `lastError`, prune `tuckedKeys`) and `msg.kind === "reply"` (clear matching `inFlight[msg.id]` from `pending`, set `lastError` only when `!msg.ok`). Ignore any `ok: false` frame without `kind === "reply"` (e.g., an older `0.11.0` bridge rejecting `subscribeReminders` before Thunderbird restarts).
  - `sendAction(payload, scopeKey)`: no-op if `!connected || !scopeKey || pending[scopeKey] || pending.__all__`; assign `id = ++nextReqId`; set `inFlight[id] = scopeKey` and `pending = Object.assign({}, pending, { [scopeKey]: true })`; clear `lastError = ""`; `socket.write(JSON.stringify(Object.assign({ id }, payload)) + "\n"); socket.flush();`.
  - Use plain `Object.assign` / `Object.keys` (no `Object.fromEntries`, no `WeakMap`, no `flatMap`).
  - `open(key)`: calls `Compositor.showAppWindow("org.mozilla.Thunderbird")` then `sendAction({ op: "openReminder", key }, key)`.
  - `openUrl(url)`: if `typeof url === "string" && /^https?:\/\//i.test(url)`, calls `Compositor.focusNextActivation(); Launch.exec(["xdg-open", url]);`.

- [ ] **Step 4: Run service-level test on Sway headless bench**

Run: `python3 /tmp/qs-rem-work/scripts/test-reminders.py --service-only`
Expected: PASS (0 QML warnings/errors).

- [ ] **Step 5: Copy Task 3 files atomically into `~/qs-desktop`, verify live desktop, and commit**

Check `scripts/ipc.sh lock isLocked` is `false`, copy the 5 files (`config/Settings.qml`, `hosts/terrier.json`, `hosts/corelabs-laptop.json`, `shell.qml`, `services/Reminders.qml`) + `scripts/test-reminders.py`, verify `scripts/desktop.sh pid` is alive and `qs log --pid <pid>` has no new `WARN scene:`/`ERROR`/`TypeError`/`ReferenceError` (and no warning spam while the pre-restart `0.11.0` bridge rejects `subscribeReminders`). Commit:
```bash
git -C ~/qs-desktop add config/Settings.qml hosts/terrier.json hosts/corelabs-laptop.json shell.qml services/Reminders.qml scripts/test-reminders.py
git -C ~/qs-desktop commit -m "feat(reminders): add Reminders socket service and host config"
```

---

### Task 4: Shared Reminder UI and Integration (`qs-desktop`)

**Files:**
- Create: `~/qs-desktop/modules/bar/SnoozePicker.qml`
- Create: `~/qs-desktop/modules/bar/RemindersList.qml`
- Modify: `~/qs-desktop/modules/notifications/NotificationPopups.qml`
- Modify: `~/qs-desktop/modules/bar/NotificationsPanel.qml`
- Modify: `~/qs-desktop/modules/bar/Tray.qml:166-175`
- Test: `~/qs-desktop/scripts/test-reminders.py` (full suite + screenshots), `~/qs-desktop/scripts/test-notifications.py`

**Interfaces:**
- Consumes: Task 3's `Reminders` singleton, `Notifs`, `Session`, `Theme.{notification,panel,calendar,font,icon}`, `PanelCard`, `PanelButton`, `PanelField`, `PanelSection`, `GlyphButton`.
- Produces:
  - `SnoozePicker.qml`: props `defaultMinutes: int = 5`, `enabled: bool = true`; `readonly property bool editing: visible && enabled`; signals `picked(int minutes)`, `cancelled()`; method `reset(): void`.
  - `RemindersList.qml`: props `items: var = []`, `showClose: bool = false`, `maxListHeight: real = Theme.panel.maxListHeight`, `now: real = 0`; property `string openPicker: ""`; `readonly property bool expanded: openPicker !== ""`; `readonly property bool editing: expanded`; signals `closeRequested()`, `opened()`; method `closePicker(): void`.

- [ ] **Step 1: Extend `/tmp/qs-rem-work/scripts/test-reminders.py` with failing UI, layout, and screenshot checks**

Mount `NotificationPopups`, `NotificationsPanel`, and a `Tray` bell icon binding (in an isolated test `shell.qml`) with stubbed `Session` (`lockActive` toggleable via IPC) and `Media`, and verify:
- Snapshot with 2 reminders (`k1` writable with `location: "Join https://meet.example/abc."` and `locationUrl: "https://meet.example/abc"`, `k2` read-only `canSnooze: false` with `title: "<b>Injected</b>"` and `location: "javascript:alert(1)"`, `locationUrl: ""`):
  - Popup visible, bell icon `"notification-active"`, `NotificationsPanel` reminders card visible, both show `Snooze all` and `Dismiss all`, read-only notice visible, `k2`'s `Snooze` button disabled while `Dismiss` is enabled.
  - `k2`'s rendered `Text` has `textFormat === Text.PlainText` and `text === "<b>Injected</b>"`.
- Enable `Notifs.setDoNotDisturb(true)`: popup **remains visible** (breaks through DND), bell icon becomes `"notification-disabled"`; disable DND.
- `WlrLayershell.keyboardFocus`: `None` when no picker is open; open `Snooze` on `k1` → `OnDemand`; set `Session.lockActive = true` → `None`; set `false` → `OnDemand`.
- Invalid custom snooze: type `"0"` and click `OK` (and `""` + `OK`) → `field.error === true`, zero `snoozeReminder` sent.
- Valid custom snooze: `"2"` + unit `"h"` + `OK` → sends `snoozeReminder` with `key: "k1", minutes: 120`.
- Preset snooze: click `"15m"` → sends `snoozeReminder` with `minutes: 15`.
- Error reply `{kind: "reply", id, ok: false, error: "Exceeds 1 month"}` → error banner visible in `Text.PlainText` containing `"Exceeds 1 month"`.
- Remote dismissal while `SnoozePicker` is open on `k1`: push snapshot without `k1` → `openPicker === ""` and `keyboardFocus === None`.
- Tucking + scoped `Dismiss all` / `Snooze all`: push `[k1, k2, k3]`, tuck `k1` (popup shows `[k2, k3]`, bell card shows `[k1, k2, k3]`), click `Dismiss all` on popup → sends `dismissAllReminders` with `keys: ["k2", "k3"]` (NOT `k1`); click `Snooze all` (`10m`) on bell card → sends `snoozeAllReminders` with `minutes: 10, keys: ["k1", "k2", "k3"]`.
- `Details` click in bell panel → sends `openReminder` and closes `NotificationsPanel`.
- Right-click on reminder popup while a normal D-Bus notification is also shown → closes normal notification and tucks reminder popup (`popupCount == 0`, `count > 0`, zero `dismiss` sent).
- Short screen (`--height 720`): 6 reminders + `MediaCard` + `Snooze all` picker open + 20 history items → `historyList.height >= Theme.panel.maxListHeight / 2` (200 px) and `PanelFrame`'s outer `Flickable` is scrollable (`contentHeight > height`).
- Capture `--shots .shots`: `reminders-popup.png`, `reminders-popup-snooze.png`, `reminders-panel.png`.
- Full startup + real hot-reload: zero `WARN scene:`, `ERROR`, `TypeError`, `ReferenceError`, or binding loop warnings in `qs.log`.

- [ ] **Step 2: Run full `test-reminders.py` to verify it fails**

Run: `python3 /tmp/qs-rem-work/scripts/test-reminders.py`
Expected: FAIL (`RemindersList is not a type`).

- [ ] **Step 3: Implement `SnoozePicker.qml`, `RemindersList.qml`, and wire `NotificationPopups.qml`, `NotificationsPanel.qml`, `Tray.qml` in `/tmp/qs-rem-work`**

- `modules/bar/SnoozePicker.qml`:
  - Zero inline `component X:`, zero hardcoded colors/sizes outside `Theme.qml`.
  - Presets array: `[{ label: "5m", minutes: 5 }, { label: "10m", minutes: 10 }, { label: "15m", minutes: 15 }, { label: "30m", minutes: 30 }, { label: "45m", minutes: 45 }, { label: "1h", minutes: 60 }, { label: "2h", minutes: 120 }, { label: "1d", minutes: 1440 }]`.
  - `Flow` of `PanelButton`s (`spacing: Theme.panel.spacing`), each emitting `picked(modelData.minutes)`.
  - `RowLayout` (`spacing: Theme.panel.spacing`): `PanelField` (`id: amount`, `Layout.fillWidth: false`, `Layout.preferredWidth: Theme.panel.switchWidth * 2`, `validator: IntValidator { bottom: 1; top: 9999 }`, `onTextChanged: error = false`, `onAccepted: root.submitCustom()`, `Keys.onEscapePressed: event => { root.cancelled(); event.accepted = true; }` — `PanelField` forwards unconsumed Escape when `search` is `false`, so pressing Escape closes the picker before `PanelFrame`), 3 `PanelButton`s for `[{ label: "min", mult: 1 }, { label: "h", mult: 60 }, { label: "d", mult: 1440 }]` (`checked: root.unit === modelData.mult`), `PanelButton { text: "OK"; onClicked: root.submitCustom() }`.
  - `reset()` splits `defaultMinutes > 0 ? defaultMinutes : 5` using the exact rule from `calendar-alarm-widget.js:329-341` (`% 1440 === 0` → days, `% 60 === 0` → hours, else minutes), clears `amount.error`.
  - `submitCustom()`: parses `parseInt(amount.text, 10)`; if `!(n >= 1)` sets `amount.error = true` and returns; else emits `picked(n * unit)`.
- `modules/bar/RemindersList.qml`:
  - Uses an internal 30 s `Timer` only when `visible && now <= 0` (`readonly property real clock: now > 0 ? now : localNow`).
  - Helper `formatSchedule(item, nowMs)` (English, plain text): handles `allDay` (`YYYY-MM-DD`, local date), `isTodo` (`start || alarmTime`, prefix `"Due "` when no start/end range), and timed events (`HH:mm` or `HH:mm–HH:mm` + relative `in N min` / `in Nh Nm` / `now` / `N min ago` / `Today` / `Tomorrow` / `Yesterday` / `d MMM`). Always rendered with `Text.PlainText` and `font.features: { "tnum": 1 }`.
  - Header `RowLayout`: `PanelSection` (`text: items.length > 1 ? "Reminders · " + items.length : "Reminders"`, `color: Theme.panel.title`, `font.bold: true`), optional `GlyphButton` (`visible: showClose`, `glyph: Theme.icon.close`, `onClicked: root.closeRequested()`).
  - `Flickable` (`clip: true`, `Layout.fillWidth: true`, `Layout.preferredHeight: Math.min(rows.implicitHeight, root.maxListHeight)`, `contentHeight: rows.implicitHeight`, `interactive: contentHeight > height`, `boundsBehavior: Flickable.StopAtBounds`) containing `ColumnLayout { id: rows; width: parent.width; spacing: Theme.panel.spacing }` and `Repeater { model: ScriptModel { values: root.items; objectProp: "key" } }`.
  - Per row: dot `Rectangle` (`Theme.calendar.eventDot`, `Theme.calendar.calendars[Math.max(0, r.calendar) % Theme.calendar.calendars.length]`), title `Text` (`Text.PlainText`, bold, `Theme.font.text`, `Theme.panel.smallFontSize`, `Theme.panel.text`, wrap, max 2 lines, elide right), time `Text` (`Text.PlainText`, `Theme.panel.secondaryText`), optional location `Text` (`Text.PlainText`, elide right, wrapped with `MouseArea` when `r.locationUrl !== ""` using `Theme.panel.accent` color + `Reminders.openUrl(r.locationUrl)`), action `Flow` (`Snooze` with `enabled: r.canSnooze && !rowBusy` and `checked: root.openPicker === r.key`, `Dismiss`, `Details`), and `SnoozePicker` (`visible: root.openPicker === r.key`, `enabled: r.canSnooze && !rowBusy`, `defaultMinutes: Reminders.defaultSnoozeMinutes`, `onPicked: m => Reminders.snooze(r.key, m)`, `onCancelled: root.closePicker()`).
  - Read-only notice `PanelSection` (`visible: items.some(r => !r.canSnooze)`, `text: "Read-only calendar · snooze unavailable"`, `wrapMode: Text.WordWrap`).
  - Footer (visible when `items.length > 1`): divider `Rectangle` (`Layout.fillWidth: true`, `implicitHeight: Theme.panel.border`, `color: Theme.panel.borderColor`), `RowLayout` (`Snooze all` with `enabled: items.some(r => r.canSnooze) && !Reminders.busyAll`, `checked: root.openPicker === "__all__"`; `Dismiss all` with `enabled: !Reminders.busyAll`), and `SnoozePicker` (`visible: root.openPicker === "__all__"`). Both bulk actions pass `root.items.map(r => r.key)`!
  - Error `Text` (`visible: Reminders.lastError !== ""`, `text: Reminders.lastError`, `textFormat: Text.PlainText`, `color: Theme.panel.warning`, `font.family: Theme.font.text`, `font.pixelSize: Theme.panel.smallFontSize`, `wrapMode: Text.WordWrap`).
  - `onItemsChanged`: close `openPicker` if its target key vanished (or `"__all__"` when `items.length <= 1 || !items.some(r => r.canSnooze)`).
- `modules/notifications/NotificationPopups.qml`:
  - Import `qs.modules.bar`.
  - `visible: (Notifs.popups.length > 0 || Reminders.popups.length > 0) && target !== null`.
  - `WlrLayershell.keyboardFocus: !Session.lockActive && popupReminders.editing ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None`.
  - At top of `column`: `Rectangle { id: reminderPopup; visible: Reminders.popups.length > 0; implicitWidth: Theme.notification.width + 3 * Theme.notification.border; implicitHeight: popupReminders.implicitHeight + 2 * Theme.notification.paddingV + 2 * Theme.notification.border; color: Theme.notification.background; border.width: Theme.notification.border; border.color: Theme.notification.frameCritical; radius: Theme.notification.radius }` with background `MouseArea` (`acceptedButtons: Qt.MiddleButton | Qt.RightButton`; middle → `Reminders.tuckAll()`, right → `Notifs.closeAll(); Reminders.tuckAll()`), and `RemindersList { id: popupReminders; ... }` with `maxListHeight: Math.min(Theme.notification.maxHeight, Math.max(Theme.notification.iconSize, Math.floor((root.target?.height ?? Theme.notification.maxHeight) * 0.6)))`.
  - Reset `popupReminders.closePicker()` when `!reminderPopup.visible`.
- `modules/bar/NotificationsPanel.qml`:
  - `holdOpen: remindersList.expanded`.
  - In `onVisibleChanged`: when `!visible`, call `remindersList.closePicker()`.
  - At top of `controls` (before `MediaCard {}`): `PanelCard { visible: Reminders.active.length > 0; RemindersList { id: remindersList; items: Reminders.active; showClose: false; now: root.now; maxListHeight: Math.min(Theme.panel.maxListHeight, Math.max(Theme.notification.iconSize, Math.floor(root.availableContentHeight / 3))); onOpened: root.close() } }`.
  - `historyList.Layout.preferredHeight`: `Math.min(contentHeight, Math.max(Reminders.active.length > 0 ? Math.floor(Theme.panel.maxListHeight / 2) : 0, root.availableContentHeight - controls.implicitHeight - Theme.panel.spacing))`.
- `modules/bar/Tray.qml:168`:
  - `icon: Notifs.doNotDisturb ? "notification-disabled" : (Notifs.unseen || Reminders.active.length > 0) ? "notification-active" : "notification-inactive"`.

- [ ] **Step 4: Run `test-reminders.py` (with screenshots) and `test-notifications.py` on Sway headless bench, and visually inspect screenshots**

Run:
```bash
python3 /tmp/qs-rem-work/scripts/test-reminders.py --shots ~/qs-desktop/.shots
python3 /tmp/qs-rem-work/scripts/test-notifications.py
python3 /tmp/qs-rem-work/scripts/test-notifications.py --height 720
```
Expected: all PASS, 0 QML warnings/errors. Open `.shots/reminders-popup.png`, `.shots/reminders-popup-snooze.png`, and `.shots/reminders-panel.png` with `read_file` to verify alignment, contrast, truncation, and `Theme.qml` adherence.

- [ ] **Step 5: Copy Task 4 files atomically into `~/qs-desktop`, verify live desktop, remove scratchpad, and commit**

Check `scripts/ipc.sh lock isLocked` is `false`, copy the 5 QML files + `scripts/test-reminders.py`, remove `/tmp/qs-rem-work`, verify `scripts/desktop.sh pid` and `qs log --pid <pid>` have zero new warnings/errors (and check `scripts/test-notifications.py` from repo root if any drift; confirm no lingering `qs`/`sway` test processes or `HEADLESS-*` outputs).
```bash
git -C ~/qs-desktop add modules/bar/SnoozePicker.qml modules/bar/RemindersList.qml modules/notifications/NotificationPopups.qml modules/bar/NotificationsPanel.qml modules/bar/Tray.qml scripts/test-reminders.py
git -C ~/qs-desktop commit -m "feat(reminders): show grouped reminder popup and bell panel card"
```

---

### Task 5: Documentation, Final Review, Packaging, and Thunderbird Rollout

**Files:**
- Modify: `~/qs-desktop/docs/ARCHITECTURE.md` (§ 4 `remindersSocket`, § 5 services table, § 7.2 Notifications)
- Modify: `~/qs-desktop/docs/THEME.md` (§ 4 Notifications)
- Modify: `~/qs-desktop/PROGRESS.md` (new entry + manual verification items)
- Modify: `~/mcp-thunderbird/PROGRESS.md` (new entry + manual verification items)

**Interfaces:**
- Consumes: completed Tasks 1–4.
- Produces: updated docs, built `dist/mcp-thunderbird.xpi`, clean git commits in both repos, and (only after user confirmation) restarted Thunderbird running `0.12.0`.

- [ ] **Step 1: Update docs in both repositories**

- `qs-desktop`: document `remindersSocket` in `docs/ARCHITECTURE.md` § 4, add `Reminders` row in the services table, add a short subsection in § 7.2, note the reminder card styling in `docs/THEME.md` § 4 (confirming zero new `Theme.qml` tokens), and record the feature + test results + manual checks in `PROGRESS.md`.
- `mcp-thunderbird`: record the `0.12.0` reminder bridge + `tests/js/reminders.js` + `pytest` results in `PROGRESS.md` (no real data).

- [ ] **Step 2: Commit docs (including spec and plan) in both repos**

```bash
git -C ~/qs-desktop add docs/superpowers/specs/2026-12-15-calendar-reminders-design.md docs/superpowers/plans/2026-12-15-calendar-reminders.md docs/ARCHITECTURE.md docs/THEME.md PROGRESS.md
git -C ~/qs-desktop commit -m "docs(reminders): record calendar reminders design, plan, and validation"
git -C ~/mcp-thunderbird add PROGRESS.md
git -C ~/mcp-thunderbird commit -m "docs: record v0.12.0 calendar reminder bridge"
```

- [ ] **Step 3: Build `.xpi` and verify `install.py` + `qs-desktop` live status**

Run:
```bash
python3 -m mcp_thunderbird.install
pytest ~/mcp-thunderbird/tests/test_install.py -v
~/qs-desktop/scripts/desktop.sh pid
```
*(Run `python3 -m mcp_thunderbird.install` with `PYTHONPATH="$HOME/mcp-thunderbird"` or `cd ~/mcp-thunderbird`.)*
Expected: `dist/mcp-thunderbird.xpi` built, `test_install.py` PASS, live desktop PID unchanged and healthy.

- [ ] **Step 4: Announce and ask confirmation before restarting Thunderbird**

Do **not** run `bin/restart-thunderbird --install-extension` until the user confirms no draft/window would be interrupted. Once confirmed, run:
```bash
~/mcp-thunderbird/bin/restart-thunderbird --install-extension
```
Then verify `qs ipc --pid $(~/qs-desktop/scripts/desktop.sh pid) call reminders state` reports `"connected": true` and list the concise manual checks (test event firing 1–2 min out: sound, no Thunderbird window, popup + bell dot, DND breakthrough, tuck `×` + persists across 2-min Owl sync, *Snooze* preset + custom, *Details*, *Dismiss*, fallback Thunderbird window after stopping `qs` > 5 s).
