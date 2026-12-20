#!/usr/bin/env python3
"""Unit tests for CliRunner (stream grace, incomplete streams, killedIsTimeout) and Rfkill (empty output vs failure)."""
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
        time.sleep(0.03)
    raise AssertionError(f"Timed out waiting for {description}" + (f": {last_err}" if last_err else ""))


TEST_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    id: root

    property var lastCli: null
    property int cliCount: 0

    CliRunner {
        id: runner
        program: "sh"
        probe: false
        streamGraceMs: 180
        killedIsTimeout: true
        noAnswer: "runner: timed out"
        onFinished: {
            root.cliCount++;
            root.lastCli = {
                count: root.cliCount,
                code: code,
                normalExit: normalExit,
                succeeded: succeeded,
                output: output,
                stderrOutput: stderrOutput,
                error: error
            };
        }
    }

    // Exercices async stream completion race on a real CliRunner proc object (exited=true before stdoutDone).
    Timer {
        id: lateStreamDeliver
        property var targetProc: null
        property string payload: ""
        interval: 45
        repeat: false
        onTriggered: {
            if (targetProc && !targetProc.settled) {
                targetProc.stdoutText = payload;
                targetProc.stdoutDone = true;
                targetProc.trySettle();
            }
            targetProc = null;
        }
    }

    IpcHandler {
        target: "clitest"

        function runScript(script: string): void {
            root.lastCli = null;
            runner.runCommand(["sh", "-c", script]);
        }

        function runBin(binPath: string): void {
            root.lastCli = null;
            runner.runCommand([binPath]);
        }

        function runInputAndCancel(outFile: string, secret: string): string {
            root.lastCli = null;
            const started = runner.runWithInput(["sh", "-c", 'cat > "$1"', "sh", outFile], secret);
            const proc = runner._activeProc;
            runner.cancel();
            // Simulate a late onStarted on the cancelled proc to confirm the token guard clears stdin without writing.
            if (proc) {
                proc.inputText = secret;
                proc.stdinEnabled = true;
                proc.started();
            }
            return JSON.stringify({
                started: started,
                busy: runner.busy,
                procInput: proc ? proc.inputText : "",
                procStdin: proc ? proc.stdinEnabled : false
            });
        }

        // Simulates exited=true arriving while stdoutDone is still false (async I/O drain race).
        function simRace(rawCode: int, rawStatus: int, deliverBeforeGrace: bool, payload: string): bool {
            root.lastCli = null;
            if (runner.busy)
                return false;
            const token = ++runner.requestId;
            runner.error = "";
            runner.code = -1;
            runner.normalExit = false;
            runner.succeeded = false;
            runner.output = "";
            runner.stderrOutput = "";
            runner.busy = true;
            // Create a real runner proc with running=false so we drive exited/streamDone deterministically.
            const proc = runner.commandComponent ? runner.commandComponent.createObject(runner, {
                token: token,
                command: ["true"],
                inputText: "",
                stdinEnabled: false
            }) : null;
            if (!proc)
                return false;
            runner._activeProc = proc;
            proc.exited = true;
            proc.exitCode = rawCode;
            proc.exitStatus = rawStatus;
            proc.stdoutDone = false;
            proc.stderrDone = true;
            proc.settleIfStopped();
            if (deliverBeforeGrace) {
                lateStreamDeliver.targetProc = proc;
                lateStreamDeliver.payload = payload;
                lateStreamDeliver.restart();
            }
            return true;
        }

        function cliState(): string {
            return JSON.stringify({
                busy: runner.busy,
                last: root.lastCli
            });
        }

        function rfkillRead(): void {
            Rfkill.readList();
        }

        function rfkillState(): string {
            return JSON.stringify({
                devices: Rfkill.devices,
                available: Rfkill.available,
                airplane: Rfkill.airplane
            });
        }
    }
}
'''


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="qsc-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = work / "shell"
        (root / "services").mkdir(parents=True, exist_ok=True)
        # Expose commandComponent alias on test copy ONLY if needed? Better: check if CliRunner has commandComponent.
        cli_src = (REPO / "services/CliRunner.qml").read_text()
        # Add test-only alias to existing commandComponent without changing any runtime behavior.
        cli_src = cli_src.replace(
            "    property var _activeProc: null",
            "    property var _activeProc: null\n    readonly property alias commandComponent: commandComponent",
            1,
        )
        (root / "services/CliRunner.qml").write_text(cli_src)
        shutil.copy2(REPO / "services/Rfkill.qml", root / "services/Rfkill.qml")
        (root / "shell.qml").write_text(TEST_SHELL)

        bindir = work / "bin"
        bindir.mkdir()
        rfkill_mode = work / "rfkill.mode"
        rfkill_mode.write_text("one")
        rfkill_stub = bindir / "rfkill"
        rfkill_stub.write_text(f'''#!/bin/sh
if [ "$1" = "event" ]; then
    sleep 30
    exit 0
fi
mode=$(cat {rfkill_mode} 2>/dev/null || echo one)
case "$mode" in
    one)      printf '{{"rfkilldevices":[{{"type":"wlan","soft":"unblocked","hard":"unblocked"}}]}}'; exit 0 ;;
    blocked)  printf '{{"rfkilldevices":[{{"type":"wlan","soft":"blocked","hard":"unblocked"}}]}}'; exit 0 ;;
    empty_str) exit 0 ;;
    empty_obj) printf '{{}}'; exit 0 ;;
    empty_arr) printf '{{"rfkilldevices":[]}}'; exit 0 ;;
    fail_empty) exit 1 ;;
    fail_obj) printf '{{}}'; exit 1 ;;
    malformed) printf '{{broken'; exit 0 ;;
    bad_shape) printf '{{"rfkilldevices":"not-an-array"}}'; exit 0 ;;
esac
''')
        rfkill_stub.chmod(0o755)

        rt = work / "r"
        rt.mkdir(mode=0o700)
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            XDG_RUNTIME_DIR=str(rt),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            PATH=f"{bindir}:{os.environ['PATH']}",
            QS_TEST="1",
            NO_COLOR="1",
            NO_AT_BRIDGE="1",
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
            wait_for(lambda: "target clitest" in run("qs", "ipc", "--pid", pid, "show", env=env), "clitest IPC", proc=proc)

            def ipc(method, *args):
                return run("qs", "ipc", "--pid", pid, "call", "clitest", method, *map(str, args), env=env)

            def wait_cli(desc):
                return wait_for(lambda: json.loads(ipc("cliState"))["last"], desc, proc=proc)

            # --- Part A: CliRunner tests ---
            # 1. Real grandchild holding stdout briefly (< grace) then closing cleanly
            ipc("runScript", "python3 -c 'import subprocess, sys; subprocess.Popen([\"sh\", \"-c\", \"sleep 0.06\"]); sys.stdout.write(\"ok-child\"); sys.stdout.flush()'")
            r = wait_cli("grandchild brief FD")
            assert r["code"] == 0 and r["normalExit"] and r["succeeded"] and r["output"] == "ok-child" and r["error"] == "", r

            # 2. Async stream race finishing BEFORE streamGraceMs (45ms < 180ms): must NOT prematurely fail as incomplete
            assert ipc("simRace", "0", "0", "true", "async-ok") == "true"
            assert json.loads(ipc("cliState"))["busy"] is True
            r = wait_cli("async stream within grace")
            assert r["code"] == 0 and r["normalExit"] and r["succeeded"] and r["output"] == "async-ok" and r["error"] == "", r

            # 3. Async stream race lingering PAST streamGraceMs (180ms): triggers incomplete output cleanly
            assert ipc("simRace", "0", "0", "false", "") == "true"
            r = wait_cli("async stream past grace")
            assert r["code"] == -1 and not r["normalExit"] and not r["succeeded"] and r["output"] == "" and r["error"] == "sh: incomplete output", r

            # 4a. killedIsTimeout=true + SIGKILL (status=1, code=9) past streamGraceMs STILL reports 124 + noAnswer (never clobbered by incomplete)
            assert ipc("simRace", "9", "1", "false", "") == "true"
            r = wait_cli("killedIsTimeout SIGKILL + incomplete")
            assert r["code"] == 124 and not r["normalExit"] and not r["succeeded"] and r["output"] == "" and r["error"] == "runner: timed out", r

            # 4b. Exit 124 (status=0, code=124) past streamGraceMs STILL reports 124 + noAnswer
            assert ipc("simRace", "124", "0", "false", "") == "true"
            r = wait_cli("exit 124 + incomplete")
            assert r["code"] == 124 and not r["normalExit"] and not r["succeeded"] and r["output"] == "" and r["error"] == "runner: timed out", r

            # 4c. Real timeout -k SIGKILL + real exit 124 with grandchild holding FD
            ipc("runScript", "timeout -k 0.05 0.05 sh -c \"trap '' TERM; sleep 5\"")
            r = wait_cli("real timeout -k SIGKILL")
            assert r["code"] == 124 and not r["succeeded"] and r["error"] == "runner: timed out", r

            ipc("runScript", "python3 -c 'import subprocess, sys; subprocess.Popen([\"sh\", \"-c\", \"sleep 0.3\"]); sys.exit(124)'")
            r = wait_cli("real exit 124 + grandchild FD")
            assert r["code"] == 124 and not r["succeeded"] and r["error"] == "runner: timed out", r

            # 5. Missing binary settles immediately (startFailed, not waiting for grace)
            t0 = time.monotonic()
            ipc("runBin", "/nonexistent-clirunner-test-bin")
            r = wait_cli("missing binary")
            assert r["code"] == -1 and not r["normalExit"] and not r["succeeded"] and r["error"] == "sh: could not start", r
            assert (time.monotonic() - t0) < 0.15, "startFailed should not wait for streamGraceMs"

            # 6. CrashExit (rawStatus=1) with rawCode=0 and empty streams must never format "exit code 0"
            assert ipc("simRace", "0", "1", "true", "") == "true"
            r = wait_cli("CrashExit rawCode=0")
            assert r["code"] == -1 and not r["normalExit"] and not r["succeeded"] and r["error"] == "sh: terminated abnormally", r

            # 7. cancel() clears inputText/stdinEnabled and onStarted token guard blocks stale writes
            cancel_out = work / "cancelled-stdin.txt"
            c_res = json.loads(ipc("runInputAndCancel", str(cancel_out), "secret-must-not-write"))
            assert c_res["started"] and not c_res["busy"] and c_res["procInput"] == "" and not c_res["procStdin"], c_res
            time.sleep(0.12)
            assert not cancel_out.exists() or cancel_out.read_text() == "", "cancelled stdin must never be written"

            # --- Part B: Rfkill empty output vs failure / malformed tests ---
            # Initial read loaded 1 unblocked wlan radio
            wait_for(lambda: len(json.loads(ipc("rfkillState"))["devices"]) == 1, "rfkill initial radio", proc=proc)
            s = json.loads(ipc("rfkillState"))
            assert s["available"] and not s["airplane"], s

            # Empty stdout "" on exit 0 MUST clear devices to []
            rfkill_mode.write_text("empty_str")
            ipc("rfkillRead")
            wait_for(lambda: len(json.loads(ipc("rfkillState"))["devices"]) == 0, "rfkill cleared on empty stdout", proc=proc)
            assert not json.loads(ipc("rfkillState"))["available"]

            # Re-populate with blocked radio, then empty JSON object "{}" on exit 0 MUST clear devices to []
            rfkill_mode.write_text("blocked")
            ipc("rfkillRead")
            wait_for(lambda: json.loads(ipc("rfkillState"))["airplane"], "rfkill blocked radio", proc=proc)
            rfkill_mode.write_text("empty_obj")
            ipc("rfkillRead")
            wait_for(lambda: len(json.loads(ipc("rfkillState"))["devices"]) == 0, "rfkill cleared on {}", proc=proc)

            # Re-populate with 1 radio, then empty array {"rfkilldevices": []} on exit 0 clears to []
            rfkill_mode.write_text("one")
            ipc("rfkillRead")
            wait_for(lambda: len(json.loads(ipc("rfkillState"))["devices"]) == 1, "rfkill repopulated", proc=proc)
            rfkill_mode.write_text("empty_arr")
            ipc("rfkillRead")
            wait_for(lambda: len(json.loads(ipc("rfkillState"))["devices"]) == 0, "rfkill cleared on []", proc=proc)

            # Re-populate with 1 radio: non-zero exit (printing "" or "{}") and malformed/bad JSON MUST preserve devices!
            rfkill_mode.write_text("one")
            ipc("rfkillRead")
            wait_for(lambda: len(json.loads(ipc("rfkillState"))["devices"]) == 1, "rfkill repopulated before failures", proc=proc)
            for bad_mode in ("fail_empty", "fail_obj", "malformed", "bad_shape"):
                rfkill_mode.write_text(bad_mode)
                ipc("rfkillRead")
                time.sleep(0.12)
                s = json.loads(ipc("rfkillState"))
                assert len(s["devices"]) == 1 and s["available"], (bad_mode, s)

            log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text(errors="replace"))
            bad = [
                line for line in log.splitlines()
                if any(tok in line for tok in ("WARN scene:", "TypeError", "ReferenceError", "Unable to assign", "Failed to load"))
                or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
            ]
            assert not bad, "Unexpected QML diagnostics:\n" + "\n".join(bad)
            print("PASS CliRunner + Rfkill: stream grace (<grace succeeds, >grace incomplete), killedIsTimeout (SIGKILL/124 + incomplete -> 124), startFailed immediate, Rfkill empty \"\"/{}/[] clears vs non-zero/malformed preserves, 0 warnings")
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(rt)


if __name__ == "__main__":
    main()
