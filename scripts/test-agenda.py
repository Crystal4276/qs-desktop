#!/usr/bin/env python3
"""Regression tests for REV-12 (Agenda): date/coverage validation, real intersection,
all-day & exclusive-end conventions, zero-duration events, last-valid retention, and stale config response rejection.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.wayland_input import stop_proc_group, unmount_portal_doc


def run(*args, **kwargs) -> str:
    return subprocess.check_output(
        args, text=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15, **kwargs
    ).strip()


def wait_for(predicate, description: str, timeout: float = 15, proc=None):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Process exited early ({proc.returncode}) while waiting for {description}")
        try:
            value = predicate()
            if value:
                return value
        except (subprocess.SubprocessError, ValueError, AssertionError, KeyError, IndexError) as exc:
            last_err = exc
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}" + (f": {last_err}" if last_err else ""))


TEST_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.config
import qs.services

ShellRoot {
    IpcHandler {
        target: "agenda-test"

        function applyWrapped(wrapped: string): bool {
            return Agenda.applyPayload(JSON.parse(wrapped).raw);
        }

        function setDirectNull(): void {
            Agenda.events = [null, { title: "Bad", start: "nope", end: "nope", all_day: false, calendar: 0 }];
        }

        function setCommand(cmd: string): void {
            Settings.agendaCommand = cmd;
        }

        function refresh(): void {
            Agenda.refresh();
        }

        function state(): string {
            const byDay = {};
            for (const [k, list] of Object.entries(Agenda.days))
                byDay[k] = list.map(e => e.title);
            return JSON.stringify({
                first: Agenda.first ? Agenda.first.toDateString() : "",
                last: Agenda.last ? Agenda.last.toDateString() : "",
                count: Agenda.events.length,
                titles: Agenda.events.map(e => e ? e.title : null),
                calendars: Agenda.events.map(e => e ? e.calendar : -1),
                days: byDay,
                lastError: Agenda.lastError,
                coversMay10: Agenda.covers(new Date(2026, 4, 10)),
                coversMay09: Agenda.covers(new Date(2026, 4, 9)),
                coversMay20: Agenda.covers(new Date(2026, 4, 20)),
                coversMay20Late: Agenda.covers(new Date(2026, 4, 20, 23, 59, 59)),
                coversMay21: Agenda.covers(new Date(2026, 4, 21))
            });
        }
    }
}
'''


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="qsa-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = work / "shell"
        for d in ("services", "config"):
            (root / d).mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "services/Agenda.qml", root / "services/Agenda.qml")
        shutil.copy2(REPO / "services/CliRunner.qml", root / "services/CliRunner.qml")
        (root / "config/Settings.qml").write_text(
            'pragma Singleton\nimport QtQuick\nQtObject { property string agendaCommand: "" }\n'
        )
        (root / "shell.qml").write_text(TEST_SHELL)

        rt = work / "r"
        rt.mkdir(mode=0o700)
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            XDG_RUNTIME_DIR=str(rt),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            QS_TEST="1",
            NO_COLOR="1",
            NO_AT_BRIDGE="1",
            TZ="UTC",
            LC_ALL="C.UTF-8",
            LANG="C.UTF-8",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
        )
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(k, None)

        log_path = work / "qs.log"
        with log_path.open("w") as lf:
            proc = subprocess.Popen(
                ["dbus-run-session", "--", "qs", "-p", str(root)],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            pid = wait_for(lambda: run("pgrep", "-P", str(proc.pid), "-x", "qs"), "qs pid", proc=proc)
            wait_for(lambda: "target agenda-test" in run("qs", "ipc", "--pid", pid, "show", env=env), "agenda-test IPC", proc=proc)

            def ipc(method, *args):
                return run("qs", "ipc", "--pid", pid, "call", "agenda-test", method, *map(str, args), env=env)

            def st():
                return json.loads(ipc("state"))

            def apply_raw(raw: str) -> str:
                return ipc("applyWrapped", json.dumps({"raw": raw}))

            # 1. Comprehensive valid payload covering every date/intersection convention + mixed malformed items.
            payload1 = {
                "from": "2026-05-10",
                "to": "2026-05-20",
                "events": [
                    None,
                    {"title": "BadDate", "start": "not-a-date", "end": "2026-05-11T10:00:00", "all_day": False, "calendar": 0},
                    {"title": "Inverted", "start": "2026-05-11T12:00:00", "end": "2026-05-11T11:00:00", "all_day": False, "calendar": 0},
                    {"title": "Rollover", "start": "2026-02-30", "end": "2026-02-30", "all_day": True, "calendar": 0},
                    {"title": "TimedRollover", "start": "2026-02-30T10:00:00", "end": "2026-02-30T11:00:00", "all_day": False, "calendar": 0},
                    {"title": "OffsetTimed", "start": "2026-05-17T10:00:00+02:00", "end": "2026-05-17T11:30:00+02:00", "all_day": False, "calendar": 1},
                    {"title": "BeforePeriod", "start": "2026-05-01T10:00:00", "end": "2026-05-01T11:00:00", "all_day": False, "calendar": 0},
                    {"title": "EndsAtWindowStart", "start": "2026-05-09T22:00:00", "end": "2026-05-10T00:00:00", "all_day": False, "calendar": 0},
                    {"title": "AfterPeriod", "start": "2026-05-25T10:00:00", "end": "2026-05-25T11:00:00", "all_day": False, "calendar": 0},
                    {"title": "StartsAtWindowAfter", "start": "2026-05-21T00:00:00", "end": "2026-05-21T01:00:00", "all_day": False, "calendar": 0},
                    {"title": "CrossesStart", "start": "2026-05-09T22:00:00", "end": "2026-05-10T02:00:00", "all_day": False, "calendar": 0},
                    {"title": "MidnightExclusive", "start": "2026-05-12T22:00:00", "end": "2026-05-13T00:00:00", "all_day": False, "calendar": 1},
                    {"title": "MultiDayTimed", "start": "2026-05-12T22:00:00", "end": "2026-05-13T02:00:00", "all_day": False, "calendar": 2},
                    {"title": "AllDayTwo", "start": "2026-05-14", "end": "2026-05-15", "all_day": True, "calendar": -5},
                    {"title": "AllDayOne", "start": "2026-05-18", "end": "2026-05-18", "all_day": True, "calendar": 0},
                    {"title": "AllDayInverted", "start": "2026-05-15", "end": "2026-05-14", "all_day": True, "calendar": 0},
                    {"title": "AllDayBefore", "start": "2026-05-08", "end": "2026-05-09", "all_day": True, "calendar": 0},
                    {"title": "AllDayAfter", "start": "2026-05-21", "end": "2026-05-22", "all_day": True, "calendar": 0},
                    {"title": "ZeroIn", "start": "2026-05-16T14:00:00", "end": "2026-05-16T14:00:00", "all_day": False, "calendar": 0},
                    {"title": "ZeroBefore", "start": "2026-05-09T23:59:00", "end": "2026-05-09T23:59:00", "all_day": False, "calendar": 0},
                    {"title": "ZeroAfter", "start": "2026-05-21T00:00:00", "end": "2026-05-21T00:00:00", "all_day": False, "calendar": 0},
                    {"title": "CrossesEnd", "start": "2026-05-20T22:00:00", "end": "2026-05-21T02:00:00", "all_day": False, "calendar": 0},
                ],
            }
            assert apply_raw(json.dumps(payload1)) == "true"
            s = st()
            assert s["coversMay10"] and not s["coversMay09"] and s["coversMay20"] and s["coversMay20Late"] and not s["coversMay21"], s
            assert all(c >= 0 for c in s["calendars"]), s["calendars"]
            # Out-of-window and malformed events MUST be excluded from Agenda.events as well as Agenda.days
            # (CalendarPanel.bottomEvents reads Agenda.events directly).
            assert set(s["titles"]) == {
                "CrossesStart", "MidnightExclusive", "MultiDayTimed", "AllDayTwo",
                "AllDayOne", "ZeroIn", "OffsetTimed", "CrossesEnd",
            }, s["titles"]
            days = s["days"]
            assert days.get("Sun May 10 2026") == ["CrossesStart"], days
            assert "BeforePeriod" not in str(days) and "EndsAtWindowStart" not in str(days), days
            assert "AfterPeriod" not in str(days) and "StartsAtWindowAfter" not in str(days), days
            assert days.get("Tue May 12 2026") == ["MidnightExclusive", "MultiDayTimed"], days
            assert days.get("Wed May 13 2026") == ["MultiDayTimed"], days
            assert days.get("Thu May 14 2026") == ["AllDayTwo"], days
            assert days.get("Fri May 15 2026") == ["AllDayTwo"], days
            assert "Sat May 16 2026" in days and days["Sat May 16 2026"] == ["ZeroIn"], days
            assert days.get("Sun May 17 2026") == ["OffsetTimed"], days
            assert days.get("Mon May 18 2026") == ["AllDayOne"], days
            assert "TimedRollover" not in str(days) and "AllDayInverted" not in str(days), days
            assert "AllDayBefore" not in str(days) and "AllDayAfter" not in str(days), days
            assert "ZeroBefore" not in str(days) and "ZeroAfter" not in str(days), days
            assert days.get("Wed May 20 2026") == ["CrossesEnd"], days
            assert "Thu May 21 2026" not in days, days

            # 2. Unusable responses MUST preserve the last valid data untouched.
            for bad_raw in [
                "",
                "not json",
                "[]",
                json.dumps({"from": "2026-05-20", "to": "2026-05-10", "events": []}),  # inverted coverage
                json.dumps({"from": "2026-02-30", "to": "2026-05-20", "events": []}),  # invalid calendar date
                json.dumps({"from": "2026-05-10", "to": "2026-05-20", "events": "bad"}),
                json.dumps({"from": "2026-05-10", "to": "2026-05-20", "events": [None, {"start": "x", "end": "y"}]}),
            ]:
                assert apply_raw(bad_raw) == "false", bad_raw
                assert st() == s, (bad_raw, st())

            # 3. Valid empty agenda AND valid payload with only out-of-window events ARE accepted.
            assert apply_raw(json.dumps({
                "from": "2026-05-10",
                "to": "2026-05-20",
                "events": [{"title": "OnlyOut", "start": "2026-05-01", "end": "2026-05-02", "all_day": True, "calendar": 0}],
            })) == "true"
            assert st()["count"] == 0 and st()["days"] == {} and st()["coversMay10"]
            assert apply_raw(json.dumps({"from": "2026-05-10", "to": "2026-05-20", "events": []})) == "true"
            assert st()["count"] == 0 and st()["days"] == {} and st()["coversMay10"]

            # 4. Direct malformed assignment to Agenda.events never throws.
            ipc("setDirectNull")
            assert st()["days"] == {}

            # 5. Stale NON-EMPTY valid JSON response from old Settings.agendaCommand is ignored after switch & disable.
            # Command A writes valid JSON to stdout immediately before sleeping, so terminating it flushes a real
            # non-empty payload while Command B (slower) is still running — proving token/command gating is non-vacuous.
            out_a = json.dumps({
                "from": "2026-06-01",
                "to": "2026-06-05",
                "events": [{"title": "FromStaleA", "start": "2026-06-02T10:00:00", "end": "2026-06-02T11:00:00", "all_day": False, "calendar": 0}],
            })
            out_b = json.dumps({
                "from": "2026-06-01",
                "to": "2026-06-05",
                "events": [{"title": "FromFreshB", "start": "2026-06-03T10:00:00", "end": "2026-06-03T11:00:00", "all_day": False, "calendar": 0}],
            })
            f_a = work / "a.json"
            f_b = work / "b.json"
            f_a.write_text(out_a)
            f_b.write_text(out_b)
            # Clear state from step 4 so any transient leak of FromStaleA is immediately visible.
            ipc("setCommand", "")
            ipc("refresh")
            assert st()["count"] == 0
            # Command A writes valid JSON immediately and waits on a trap/sleep so stdout carries full valid JSON on exit.
            ipc("setCommand", f"cat {f_a}; sleep 0.6")
            ipc("refresh")
            time.sleep(0.15)  # allow cat to write f_a into stdout pipe while process is still alive
            ipc("setCommand", f"sleep 0.35; cat {f_b}")
            ipc("refresh")
            # Sample while B is still sleeping (and A has just flushed its valid JSON on termination): A MUST NOT appear!
            deadline = time.monotonic() + 0.25
            while time.monotonic() < deadline:
                assert st()["titles"] != ["FromStaleA"], f"Stale payload leaked transiently: {st()}"
                time.sleep(0.03)
            wait_for(lambda: st()["titles"] == ["FromFreshB"], "FreshB payload loaded", proc=proc)
            time.sleep(0.5)
            assert st()["titles"] == ["FromFreshB"], st()

            # Disable command while A has already written valid JSON to stdout -> cleared & never repopulated on EOF!
            ipc("setCommand", f"cat {f_a}; sleep 0.6")
            ipc("refresh")
            time.sleep(0.15)
            ipc("setCommand", "")
            assert st()["count"] == 0 and not st()["first"]
            deadline = time.monotonic() + 0.7
            while time.monotonic() < deadline:
                cur = st()
                assert cur["count"] == 0 and not cur["first"], f"Stale payload leaked after disable: {cur}"
                time.sleep(0.05)

            # 6. Empty valid payload with non-zero exit code (7) MUST preserve existing 8 events;
            # only exit code 0 with complete output may clear the view.
            ev8 = {
                "from": "2026-05-10",
                "to": "2026-05-20",
                "events": [
                    {
                        "title": f"Event{i}",
                        "start": f"2026-05-{11 + i:02d}T10:00:00",
                        "end": f"2026-05-{11 + i:02d}T11:00:00",
                        "all_day": False,
                        "calendar": i % 3,
                    }
                    for i in range(8)
                ],
            }
            empty_valid = {"from": "2026-05-10", "to": "2026-05-20", "events": []}
            f_ev8 = work / "ev8.json"
            f_empty = work / "empty.json"
            f_ev8.write_text(json.dumps(ev8))
            f_empty.write_text(json.dumps(empty_valid))

            ipc("setCommand", f"cat {f_ev8}")
            ipc("refresh")
            wait_for(lambda: st()["count"] == 8, "8 events loaded", proc=proc)
            snap8 = st()
            assert snap8["lastError"] == "", snap8

            # Command prints valid empty JSON, closes stdout early, then exits with code 7 -> 8 events MUST stay!
            ipc("setCommand", f"cat {f_empty}; exec >&-; sleep 0.1; exit 7")
            ipc("refresh")
            wait_for(lambda: st()["lastError"] != "", "exit-7 failure recorded", proc=proc)
            cur = st()
            assert cur["count"] == 8 and cur["titles"] == snap8["titles"] and cur["days"] == snap8["days"], cur

            # Command prints valid empty JSON then dies from signal (CrashExit) -> 8 events MUST stay!
            ipc("setCommand", f"cat {f_empty}; kill -TERM $$")
            ipc("refresh")
            wait_for(lambda: st()["lastError"] != "", "signal failure recorded", proc=proc)
            time.sleep(0.25)
            cur = st()
            assert cur["count"] == 8 and cur["titles"] == snap8["titles"] and cur["days"] == snap8["days"], cur

            # Command prints valid empty JSON and exits with code 0 -> view MUST be emptied!
            ipc("setCommand", f"cat {f_empty}; exit 0")
            ipc("refresh")
            wait_for(lambda: st()["count"] == 0, "valid empty exit-0 clears view", proc=proc)
            cur = st()
            assert cur["count"] == 0 and cur["days"] == {} and cur["coversMay10"] and cur["lastError"] == "", cur

            # 7. Stale request trapping SIGTERM and later exiting 0 MUST still be ignored once superseded!
            ipc("setCommand", f"trap '' TERM; cat {f_a}; sleep 0.35; exit 0")
            ipc("refresh")
            time.sleep(0.1)
            ipc("setCommand", f"sleep 0.55; cat {f_b}")
            ipc("refresh")
            deadline = time.monotonic() + 0.45
            while time.monotonic() < deadline:
                assert st()["titles"] != ["FromStaleA"], f"Stale exit-0 payload leaked: {st()}"
                time.sleep(0.03)
            wait_for(lambda: st()["titles"] == ["FromFreshB"], "FreshB supersedes trapping A", proc=proc)
            assert st()["lastError"] == "", st()

            log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text(errors="replace"))
            bad = [
                line for line in log.splitlines()
                if any(tok in line for tok in ("WARN scene:", "TypeError", "ReferenceError", "Unable to assign", "Failed to load"))
                or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
            ]
            assert not bad, "Unexpected QML diagnostics:\n" + "\n".join(bad)
            print("PASS Agenda validation: dates/coverage, intersections, all-day & exclusive-end, zero-duration, malformed/null safety, last-valid retention, exit-7 empty rejection vs exit-0 empty clear, stale/trapping command rejection, 0 warnings")
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(rt)


if __name__ == "__main__":
    main()
