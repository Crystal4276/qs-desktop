#!/usr/bin/env python3
"""Regression tests for REV-12 (Notifications): safe URI decoding and fallback across the full D-Bus path.

Covers accents, spaces, valid %25, malformed bare %, missing icons, image://icon// URIs, history, and pruneIcons().
"""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, unquote

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.wayland_input import stop_proc_group, unmount_portal_doc

# Valid 1x1 PNG bytes.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
)

TEST_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    readonly property var svc: Notifs

    IpcHandler {
        target: "notifs-uri-test"

        function probeIconSource(image: string, appIcon: string): string {
            return Notifs.iconSource(image, appIcon);
        }

        function probeKeepIcon(source: string, id: int): string {
            return Notifs.keepIcon(source, id);
        }

        function closeAll(): void {
            Notifs.closeAll();
        }

        function clearHistory(): void {
            Notifs.clearHistory();
        }

        function prune(): void {
            Notifs.pruneIcons();
        }

        function injectIconFile(key: string, url: string): void {
            Notifs.iconFiles = Object.assign({}, Notifs.iconFiles, { [key]: url });
        }

        function state(): string {
            return JSON.stringify({
                iconCache: Notifs.iconCache,
                iconFilesCount: Object.keys(Notifs.iconFiles).length,
                popups: Notifs.popups.map(e => ({
                    summary: e.summary,
                    body: e.body,
                    icon: e.icon,
                    fallbackIcon: e.fallbackIcon
                })),
                history: Notifs.history.map(h => ({
                    summary: h.summary,
                    body: h.body,
                    icon: h.icon,
                    fallbackIcon: h.fallbackIcon
                }))
            });
        }
    }
}
'''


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


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="qsni-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = work / "shell"
        shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", ".shots", ".agents", ".codex", ".aws", "__pycache__"))
        host_file = root / "hosts" / f"{Path('/proc/sys/kernel/hostname').read_text().strip()}.json"
        host_file.write_text(json.dumps({"doNotDisturb": {"schedule": False}}) + "\n")
        (root / "shell.qml").write_text(TEST_SHELL)

        icons_dir = work / "icons"
        icons_dir.mkdir()
        accent_png = icons_dir / "café-été.png"
        space_png = icons_dir / "my icon file.png"
        pct_png = icons_dir / "100%.png"
        for p in (accent_png, space_png, pct_png):
            p.write_bytes(PNG_1X1)
        missing_png = icons_dir / "missing.png"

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
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
        )
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(k, None)

        bus_file = work / "bus"
        log_path = work / "qs.log"
        with log_path.open("w") as lf:
            proc = subprocess.Popen(
                [
                    "dbus-run-session", "--", "sh", "-c",
                    'printf "%s" "$DBUS_SESSION_BUS_ADDRESS" > "$1"; exec qs -p "$2"',
                    "sh", str(bus_file), str(root),
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            wait_for(lambda: bus_file.exists() and bus_file.read_text().strip(), "private D-Bus address", proc=proc)
            env["DBUS_SESSION_BUS_ADDRESS"] = bus_file.read_text().strip()
            assert env["DBUS_SESSION_BUS_ADDRESS"] != os.environ.get("DBUS_SESSION_BUS_ADDRESS")

            pid = wait_for(lambda: run("pgrep", "-P", str(proc.pid), "-x", "qs"), "qs pid", proc=proc)
            wait_for(lambda: "target notifs-uri-test" in run("qs", "ipc", "--pid", pid, "show", env=env), "IPC ready", proc=proc)

            # Verify our isolated Quickshell owns org.freedesktop.Notifications on the private bus.
            owner = run(
                "/usr/bin/gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                "--object-path", "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.GetConnectionUnixProcessID",
                "org.freedesktop.Notifications", env=env,
            )
            assert re.search(rf"uint32 {pid}\b", owner), owner

            def ipc(method, *args):
                return run("qs", "ipc", "--pid", pid, "call", "notifs-uri-test", method, *map(str, args), env=env)

            def st():
                return json.loads(ipc("state"))

            def notify(summary: str, body: str, app_icon: str, image_path: str | None = None):
                hints = "{}" if image_path is None else f'{{"image-path": <{json.dumps(image_path)}>}}'
                run(
                    "/usr/bin/gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                    "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
                    "UriTest", "0", app_icon, summary, body, "[]", hints, "5000", env=env,
                )

            # 1. Accents (encoded file:// URI + unencoded UTF-8 file:// URI)
            notify("accent-encoded", "Body accent enc", "dialog-information", "file://" + quote(str(accent_png)))
            notify("accent-utf8", "Body accent utf8", "dialog-information", f"file://{accent_png}")
            # 2. Spaces (encoded %20 + bare path)
            notify("space-encoded", "Body space enc", "dialog-information", "file://" + quote(str(space_png)))
            notify("space-bare", "Body space bare", "dialog-information", str(space_png))
            # 3. Valid %25 (encoded literal % pointing to real 100%.png + bare path)
            notify("pct25-uri", "Body pct25 uri", "dialog-information", "file://" + quote(str(pct_png)))
            notify("pct25-bare", "Body pct25 bare", "dialog-information", str(pct_png))
            # 4. Malformed bare % in file:// URI (image-path hint AND app_icon)
            notify("bare-pct-hint", "Keep text on bad hint", "dialog-information", f"file://{pct_png}")
            notify("bare-pct-appicon", "Keep text on bad appicon", f"file://{pct_png}", None)
            # 5. Missing icons (missing file + missing theme icon)
            notify("missing-file", "Body missing file", "dialog-information", f"file://{missing_png}")
            notify("missing-theme", "Body missing theme", "dialog-information", "nonexistent-qs-icon-xyz-999")

            wait_for(lambda: len(st()["popups"]) == 10, "all 10 D-Bus notifications received", proc=proc)
            s = st()
            by_sum = {p["summary"]: p for p in s["popups"]}
            cache_prefix = "file://" + quote(s["iconCache"]) + "/"

            # Valid local files in /tmp MUST be copied into Notifs.iconCache with valid PNG content.
            for name in ("accent-encoded", "accent-utf8", "space-encoded", "space-bare", "pct25-uri", "pct25-bare"):
                entry = by_sum[name]
                assert entry["icon"].startswith(cache_prefix), (name, entry, cache_prefix)
                copied_path = Path(unquote(entry["icon"][7:]))
                assert copied_path.exists() and copied_path.read_bytes() == PNG_1X1, (name, copied_path)

            # Malformed bare % in image-path falls back cleanly to appIcon (dialog-information) and keeps text!
            assert by_sum["bare-pct-hint"]["body"] == "Keep text on bad hint"
            assert by_sum["bare-pct-hint"]["icon"] == "image://icon/dialog-information", by_sum["bare-pct-hint"]
            assert by_sum["bare-pct-hint"]["fallbackIcon"] == "image://icon/dialog-information", by_sum["bare-pct-hint"]

            # Malformed bare % in app_icon degrades cleanly to "" (graphical fallback) and keeps text!
            assert by_sum["bare-pct-appicon"]["body"] == "Keep text on bad appicon"
            assert by_sum["bare-pct-appicon"]["icon"] == "" and by_sum["bare-pct-appicon"]["fallbackIcon"] == "", by_sum["bare-pct-appicon"]

            # Missing file preserves valid fallbackIcon; missing theme icon falls back to appIcon.
            assert by_sum["missing-file"]["fallbackIcon"] == "image://icon/dialog-information", by_sum["missing-file"]
            assert by_sum["missing-theme"]["icon"] == "image://icon/dialog-information", by_sum["missing-theme"]

            # Direct file://, image://icon//, image://icon/, and keepIcon malformed URI checks.
            assert ipc("probeIconSource", "file:///tmp/100%.png", "dialog-information") == "image://icon/dialog-information"
            assert ipc("probeIconSource", "file:///tmp/100%.png", "file:///tmp/bad%.png") == ""
            assert ipc("probeIconSource", "image://icon//tmp/100%.png", "dialog-information") == "file:///tmp/100%25.png"
            assert ipc("probeIconSource", "image://icon/bad%ZZ", "dialog-information") == "image://icon/dialog-information"
            assert ipc("probeIconSource", "image://icon//tmp/100%25.png", "dialog-information") == "file:///tmp/100%25.png"
            assert ipc("probeKeepIcon", "file:///tmp/100%.png", "999") == "file:///tmp/100%.png"

            # Close all -> archived into history with text & icons preserved; clear + prune deletes cached copies cleanly.
            ipc("closeAll")
            wait_for(lambda: len(st()["popups"]) == 0 and len(st()["history"]) == 10, "all 10 archived in history", proc=proc)
            hist_by_sum = {h["summary"]: h for h in st()["history"]}
            assert hist_by_sum["bare-pct-hint"]["body"] == "Keep text on bad hint"
            assert hist_by_sum["bare-pct-hint"]["icon"] == "image://icon/dialog-information"
            assert hist_by_sum["bare-pct-appicon"]["body"] == "Keep text on bad appicon"

            # Inject a malformed URI and an outside-iconRoot sentinel alongside real cached copies before pruning:
            # pruneIcons() MUST delete real cached copies without URIError and MUST NOT delete anything outside iconRoot.
            outside_sentinel = icons_dir / "keep-outside-sentinel.png"
            outside_sentinel.write_bytes(PNG_1X1)
            cached_copies = [
                Path(unquote(by_sum[name]["icon"][7:]))
                for name in ("accent-encoded", "accent-utf8", "space-encoded", "space-bare", "pct25-uri", "pct25-bare")
            ]
            assert all(p.exists() for p in cached_copies)
            ipc("injectIconFile", "corrupt|bad-uri", "file:///tmp/100%.png")
            ipc("injectIconFile", "corrupt|outside", "file://" + quote(str(outside_sentinel)))

            ipc("clearHistory")
            ipc("prune")
            wait_for(lambda: st()["iconFilesCount"] == 0, "pruned cached icons", proc=proc)
            wait_for(lambda: all(not p.exists() for p in cached_copies), "cached copies deleted from disk")
            assert outside_sentinel.exists(), "pruneIcons() must never delete files outside iconRoot"

            log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text(errors="replace"))
            bad = [
                line for line in log.splitlines()
                if any(tok in line for tok in ("URIError", "WARN scene:", "TypeError", "ReferenceError", "Unable to assign", "Failed to load"))
                or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
            ]
            assert not bad, "Unexpected QML diagnostics:\n" + "\n".join(bad)
            print("PASS Notifs URI safety (full D-Bus): accents, spaces, %25, bare %, missing icons, image://icon//, history & pruneIcons, 0 URIError/warnings")
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(rt)


if __name__ == "__main__":
    main()
