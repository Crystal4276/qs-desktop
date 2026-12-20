#!/usr/bin/env python3
"""Regression tests for Notifs (REV-12 URI safety, NotifsCodec.js pure helpers, and coalesced batch serialization).

Covers:
- Direct QV4 unit tests for services/NotifsCodec.js (markup/plain/urls/render, URI/icon safety & confinement,
  incremental history serialization & reload restoration).
- Full D-Bus icon safety (accents, spaces, valid %25, malformed bare %, missing icons, image://icon//, pruneIcons()).
- Coalesced batch serialization counts (fill(100), push(5), markSeen, closeAll(10), 105 D-Bus DND, clearHistory(100)).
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
import "services/NotifsCodec.js" as Codec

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

        function setDnd(on: bool): void {
            Notifs.setDoNotDisturb(on);
        }

        function resetMetrics(): void {
            Notifs._testHistFlushes = 0;
            Notifs._testHistEncoded = 0;
            Notifs._testLiveFlushes = 0;
            Notifs._testIconFlushes = 0;
        }

        function batchFill(n: int): void {
            for (let i = 0; i < n; i++)
                Notifs.archive({ summary: `Batch ${i}`, appName: "BatchApp", body: `Body ${i}`, icon: "", timestamp: Date.now() }, false);
        }

        function markSeen(): void {
            Notifs.markSeen();
        }

        function probeArchiveReuse(): string {
            Notifs.clearHistory();
            const shared = { summary: "First", appName: "Reuse", body: "Body 1", icon: "", timestamp: 100 };
            Notifs.archive(shared, false);
            const firstKey = shared.key;
            shared.summary = "Second";
            shared.body = "Body 2";
            Notifs.archive(shared, true);
            const secondKey = shared.key;
            Notifs.flushPersist();
            const h = Notifs.history;
            return JSON.stringify({
                firstKey: firstKey,
                secondKey: secondKey,
                len: h.length,
                frozen0: Object.isFrozen(h[0]),
                frozen1: Object.isFrozen(h[1]),
                e0: { key: h[0].key, summary: h[0].summary, body: h[0].body, seen: h[0].seen },
                e1: { key: h[1].key, summary: h[1].summary, body: h[1].body, seen: h[1].seen }
            });
        }

        function runCodecUnitTests(): string {
            const fail = msg => { throw new Error(msg); };
            const eq = (a, b, label) => {
                if (a !== b)
                    fail(`${label}: expected ${JSON.stringify(b)}, got ${JSON.stringify(a)}`);
            };
            const deq = (a, b, label) => eq(JSON.stringify(a), JSON.stringify(b), label);

            // 1. Text, markup, entities, URLs, render, hints.
            eq(Codec.codePoint(0x1f600, "&#x1f600;"), "\u{1f600}", "codePoint valid");
            eq(Codec.codePoint(999999999, "&#999999999;"), "&#999999999;", "codePoint out-of-range");
            eq(Codec.plain("  <b>Hi</b><br/>A &amp; B &lt;3&gt; &quot;q&quot; &apos;s&apos; &#169; &#x41;  "), "Hi\nA & B <3> \"q\" 's' © A", "plain");
            eq(Codec.escapeMarkup("a & <b>"), "a &amp; &lt;b&gt;", "escapeMarkup");
            eq(Codec.bodyMarkup("3 < 5 & <b>ok</b> &amp; <a href=\"https://a.test\">link</a><br/><img alt=\"pic\" src=\"x\"><img src=\"y\">"),
               "3 &lt; 5 &amp; <b>ok</b> &amp; link\npic[image]", "bodyMarkup");
            deq(Codec.urlsOf("See www.example.com", "<a href=\"https://a.test/x\">https://a.test/x</a> <img src=\"https://img.test/1.png\">"),
                ["https://a.test/x", "https://img.test/1.png", "www.example.com"], "urlsOf");
            eq(Codec.render({ summary: "A & B", body: "Line 1\nLine 2", hasActions: true, urls: ["https://a.test"], dupCount: 2, timestamp: 1000 }, 2000, 60),
               "(2AU) <b>A &amp; B</b><br>Line 1<br>Line 2", "render fresh");
            eq(Codec.render({ summary: "Old", body: "", hasActions: false, urls: [], dupCount: 0, timestamp: 0 }, 3723000, 60),
               "<b>Old</b> (1h 2m 3s old)", "render aged");
            eq(Codec.progressOf(undefined), -1, "progressOf undefined");
            eq(Codec.progressOf({ value: -5 }), -1, "progressOf negative");
            eq(Codec.progressOf({ value: 42.6 }), 43, "progressOf round");
            eq(Codec.stackTagOf({ "x-dunst-stack-tag": "vol" }), "vol", "stackTagOf dunst");
            eq(Codec.stackTagOf({ synchronous: "s1" }), "s1", "stackTagOf sync");

            // 2. Icons, URI safety, confinement, prune planning.
            eq(Codec.isDataImage("image://qsimage/1"), true, "isDataImage qsimage");
            eq(Codec.isDataImage("image://icon/dialog-information"), false, "isDataImage icon");
            eq(Codec.sameIcon("image://icon/a", "image://icon/b"), false, "sameIcon diff theme");
            eq(Codec.sameIcon("file:///tmp/1.png", "file:///tmp/2.png"), true, "sameIcon files");
            eq(Codec.safeDecodeUri("caf%C3%A9%20100%25"), "café 100%", "safeDecodeUri ok");
            eq(Codec.safeDecodeUri("100%.png"), null, "safeDecodeUri malformed");
            const fUrl = p => `file://${p.split("/").map(encodeURIComponent).join("/")}`;
            const iSrc = s => s.startsWith("/") ? fUrl(s) : `image://icon/${s}`;
            eq(Codec.iconSource("https://evil.test/px.png", "dialog-information", fUrl, iSrc), "image://icon/dialog-information", "reject https image");
            eq(Codec.iconSource("", "http://evil.test/px.png", fUrl, iSrc), "", "reject http appIcon");
            eq(Codec.iconSource("file:///tmp/100%.png", "dialog-information", fUrl, iSrc), "image://icon/dialog-information", "fallback bad file URI");
            eq(Codec.iconSource("image://icon//tmp/100%.png", "dialog-information", fUrl, iSrc), "file:///tmp/100%25.png", "image://icon// bare %");
            eq(Codec.isConfinedPath("/rt/icons/i1/1.png", "/rt/icons"), true, "confined ok");
            eq(Codec.isConfinedPath("/rt/icons-evil/1.png", "/rt/icons"), false, "confined prefix sibling");
            eq(Codec.isConfinedPath("/rt/icons/i1/../../etc/passwd", "/rt/icons"), false, "confined traversal");
            eq(Codec.isConfinedPath("/rt/icons/i1/.", "/rt/icons"), false, "confined dot");
            eq(Codec.isConfinedPath("/rt/icons/i1/a\0b.png", "/rt/icons"), false, "confined NUL in path");
            eq(Codec.isConfinedPath("/rt/icons/i1/a.png", "/rt/\0icons"), false, "confined NUL in root");
            eq(Codec.safeFileUrl("file:///tmp/a%00b.png", fUrl), "", "safeFileUrl NUL rejected");
            eq(Codec.volatileIconPath("file:///tmp/a.png", "/rt/icons", ["/tmp/"]), "/tmp/a.png", "volatile ok");
            eq(Codec.volatileIconPath("file:///tmp/../../etc/hosts", "/rt/icons", ["/tmp/"]), null, "volatile rejects .. traversal");
            eq(Codec.volatileIconPath("file:///tmp/sub/./a.png", "/rt/icons", ["/tmp/"]), null, "volatile rejects . segment");
            eq(Codec.volatileIconPath("file:///tmp/a.png%00.jpg", "/rt/icons", ["/tmp/"]), null, "volatile rejects NUL byte");
            eq(Codec.volatileIconPath("file:///tmp/", "/rt/icons", ["/tmp/"]), null, "volatile rejects dir itself");
            eq(Codec.volatileIconPath("file:///rt/icons/i1/1.png", "/rt/icons", ["/rt/"]), null, "volatile skip cached");
            eq(Codec.volatileIconPath("file:///rt/icons", "/rt/icons", ["/rt/"]), null, "volatile skip iconRoot itself");
            eq(Codec.volatileIconPath("file:///rt/icons/", "/rt/icons", ["/rt/"]), null, "volatile skip iconRoot trailing slash");
            eq(Codec.volatileIconPath("file:///rt/icons-other/a.png", "/rt/icons", ["/rt/"]), "/rt/icons-other/a.png", "volatile allows sibling dir");
            eq(Codec.cachedIconExtension("/tmp/foo.PNG"), ".PNG", "ext normal");
            eq(Codec.cachedIconExtension("/tmp/.hidden"), "", "ext hidden");
            const plan = Codec.planIconPrune({
                "1|a": "file:///rt/icons/i1/keep.png",
                "2|b": "file:///rt/icons/i1/drop.png",
                "3|dup": "file:///rt/icons/i1/drop.png",
                "4|trav": "file:///rt/icons/i1/../../outside.png",
                "5|bad": "file:///rt/icons/i1/100%.png",
                "6|out": "file:///tmp/outside.png"
            }, [{ icon: "file:///rt/icons/i1/keep.png", fallbackIcon: "" }], [], [], "/rt/icons");
            eq(plan.changed, true, "prune changed");
            deq(plan.kept, { "1|a": "file:///rt/icons/i1/keep.png" }, "prune kept");
            deq(plan.paths, ["/rt/icons/i1/drop.png"], "prune confined & deduped paths");

            // 3. Persistence preparation & incremental history serialization cache.
            const items = [];
            for (let i = 0; i < 100; i++)
                items.push({ key: i + 1, summary: `M${i}`, seen: i < 95, icon: "image://icon/a" });
            const r1 = Codec.serializeHistory(items, new Map());
            eq(r1.encoded, 100, "first serialize encodes all 100");
            const next5 = items.slice(5).concat([
                { key: 101, summary: "M100", seen: false, icon: "image://icon/a" },
                { key: 102, summary: "M101", seen: false, icon: "image://icon/a" },
                { key: 103, summary: "M102", seen: false, icon: "image://icon/a" },
                { key: 104, summary: "M103", seen: false, icon: "image://icon/a" },
                { key: 105, summary: "M104", seen: false, icon: "image://icon/a" }
            ]);
            const r2 = Codec.serializeHistory(next5, r1.cache);
            eq(r2.encoded, 5, "incremental append encodes only 5 new entries");
            eq(JSON.parse(r2.json).length, 100, "incremental JSON length");
            eq(JSON.parse(r2.json)[99].summary, "M104", "incremental JSON last");
            const marked = next5.map(h => h.seen ? h : Object.assign({}, h, { seen: true }));
            const r3 = Codec.serializeHistory(marked, r2.cache);
            eq(r3.encoded, 10, "markSeen encodes only previously unseen entries");
            const removed = marked.slice(1);
            const r4 = Codec.serializeHistory(removed, r3.cache);
            eq(r4.encoded, 0, "removal encodes 0 entries");

            // Invalidation on any field mutation of an unfrozen entry, nested object safety, frozen O(1) path, and null/undefined safety.
            const mut = { key: 1, summary: "S0", body: "B0", icon: "i0", seen: false };
            const m1 = Codec.serializeHistory([mut], new Map());
            eq(m1.encoded, 1, "mut initial encode");
            eq(Codec.serializeHistory([mut], m1.cache).encoded, 0, "mut unchanged hits cache");
            mut.body = "B1";
            const m2 = Codec.serializeHistory([mut], m1.cache);
            eq(m2.encoded, 1, "mut body invalidates cache");
            eq(JSON.parse(m2.json)[0].body, "B1", "mut body updated JSON");
            mut.icon = "i1";
            const m3 = Codec.serializeHistory([mut], m2.cache);
            eq(m3.encoded, 1, "mut icon invalidates cache");
            eq(JSON.parse(m3.json)[0].icon, "i1", "mut icon updated JSON");
            mut.summary = "S1";
            const m4 = Codec.serializeHistory([mut], m3.cache);
            eq(m4.encoded, 1, "mut summary invalidates cache");
            eq(JSON.parse(m4.json)[0].summary, "S1", "mut summary updated JSON");
            mut.extra = 42;
            const m5 = Codec.serializeHistory([mut], m4.cache);
            eq(m5.encoded, 1, "mut added key invalidates cache");
            eq(JSON.parse(m5.json)[0].extra, 42, "mut added key JSON");
            delete mut.extra;
            const m6 = Codec.serializeHistory([mut], m5.cache);
            eq(m6.encoded, 1, "mut deleted key invalidates cache");
            eq(JSON.parse(m6.json)[0].extra, undefined, "mut deleted key JSON");

            const nested = Object.freeze({ key: 2, meta: { v: 1 } });
            const n1 = Codec.serializeHistory([nested], new Map());
            nested.meta.v = 2;
            const n2 = Codec.serializeHistory([nested], n1.cache);
            eq(n2.encoded, 1, "nested non-primitive value is never served stale");
            eq(JSON.parse(n2.json)[0].meta.v, 2, "nested mutation reflected in JSON");

            const frozenFlat = Object.freeze({ key: 3, summary: "Frozen", body: "Immutable", icon: "a", seen: false });
            const f1 = Codec.serializeHistory([frozenFlat], new Map());
            eq(f1.cache.get(frozenFlat).frozen, true, "frozen flat entry marked frozen fast path");
            const f2 = Codec.serializeHistory([frozenFlat], f1.cache);
            eq(f2.encoded, 0, "frozen flat entry hits O(1) cache");

            const nullRes = Codec.serializeHistory([null, undefined, frozenFlat], f2.cache);
            eq(nullRes.encoded, 2, "null/undefined do not throw and frozen entry still hits cache");
            eq(nullRes.json, JSON.stringify([null, undefined, frozenFlat]), "null/undefined JSON matches JSON.stringify");

            const restored = Codec.restoreHistory(JSON.stringify([
                { key: 1, summary: "DataImg", icon: "image://qsimage/9", fallbackIcon: "image://icon/app", imageKey: 7 },
                { key: 2, summary: "FileImg", icon: "file:///rt/icons/i1/1.png", fallbackIcon: "", imageKey: 0 }
            ]), [{ key: 3, summary: "Preload", icon: "", fallbackIcon: "", imageKey: 0 }], 2);
            eq(restored.length, 2, "restoreHistory cap");
            eq(restored[0].summary, "FileImg", "restoreHistory order");
            eq(restored[1].summary, "Preload", "restoreHistory merge preload");
            const stripped = Codec.restoreHistory(JSON.stringify([
                { key: 1, summary: "DataImg", icon: "image://qsimage/9", fallbackIcon: "image://icon/app", imageKey: 7 }
            ]), [], 100);
            eq(stripped[0].icon, "image://icon/app", "restoreHistory data image fallback");
            eq(stripped[0].imageKey, 0, "restoreHistory imageKey cleared");
            deq(Codec.restoreHistory("{bad json", [], 100), [], "restoreHistory invalid JSON");
            const part = Codec.partitionLiveStates([
                { id: 12, order: 1, dupCount: 0, timestamp: 10, redisplayed: false, historyKey: 0 },
                { id: 0, order: 2, dupCount: 1, timestamp: 20, redisplayed: true, saved: { icon: "image://qsimage/3", fallbackIcon: "image://icon/fb", imageKey: 5 } }
            ]);
            eq(part.pending[12].order, 1, "partition pending");
            eq(part.redisplayed.length, 1, "partition redisplayed");
            eq(part.redisplayed[0].saved.icon, "image://icon/fb", "partition redisplayed data image stripped");
            eq(part.redisplayed[0].saved.imageKey, 0, "partition redisplayed imageKey cleared");
            deq(Codec.restoreIconFiles("not-json", { k: "v" }), { k: "v" }, "restoreIconFiles invalid JSON");
            return "OK";
        }

        function state(): string {
            return JSON.stringify({
                iconCache: Notifs.iconCache,
                iconFilesCount: Object.keys(Notifs.iconFiles).length,
                histFlushes: Notifs._testHistFlushes,
                histEncoded: Notifs._testHistEncoded,
                liveFlushes: Notifs._testLiveFlushes,
                iconFlushes: Notifs._testIconFlushes,
                quietCount: Notifs.quiet.length,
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
                    fallbackIcon: h.fallbackIcon,
                    seen: h.seen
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
        # Instrument Notifs.qml in the temporary copy to measure coalesced persistence counts.
        nq = root / "services/Notifs.qml"
        nsrc = nq.read_text()
        nbefore = nsrc
        nsrc = nsrc.replace(
            "    id: root\n",
            "    id: root\n    property int _testHistFlushes: 0\n    property int _testHistEncoded: 0\n"
            "    property int _testLiveFlushes: 0\n    property int _testIconFlushes: 0\n",
            1,
        )
        nsrc = nsrc.replace(
            "persist.history = res.json;",
            "_testHistFlushes++; _testHistEncoded += res.encoded; persist.history = res.json;",
            1,
        )
        nsrc = nsrc.replace(
            "persist.live = Codec.serializeLive(restored, popups, quiet);",
            "_testLiveFlushes++; persist.live = Codec.serializeLive(restored, popups, quiet);",
            1,
        )
        nsrc = nsrc.replace(
            "persist.iconFiles = Codec.serializeIconFiles(iconFiles);",
            "_testIconFlushes++; persist.iconFiles = Codec.serializeIconFiles(iconFiles);",
            1,
        )
        assert nsrc != nbefore and "_testHistFlushes++" in nsrc and "_testLiveFlushes++" in nsrc, "failed to instrument Notifs.qml"
        nq.write_text(nsrc)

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

            # 0. Direct QV4 unit tests for extracted services/NotifsCodec.js helpers.
            assert ipc("runCodecUnitTests") == "OK", "NotifsCodec.js unit tests failed"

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
            # Path traversal through volatile /tmp/ must NOT copy /etc/hosts into iconCache.
            assert ipc("probeKeepIcon", "file:///tmp/../../etc/hosts", "998") == "file:///tmp/../../etc/hosts"
            assert ipc("probeKeepIcon", "file:///tmp/a.png%00.jpg", "997") == "file:///tmp/a.png%00.jpg"

            # Close all -> archived into history with text & icons preserved; verify coalesced batch flush (1 hist + 1 live).
            ipc("resetMetrics")
            ipc("closeAll")
            wait_for(lambda: len(st()["popups"]) == 0 and len(st()["history"]) == 10, "all 10 archived in history", proc=proc)
            s_closed = st()
            assert s_closed["histFlushes"] == 1 and s_closed["histEncoded"] == 10 and s_closed["liveFlushes"] == 1, s_closed
            hist_by_sum = {h["summary"]: h for h in s_closed["history"]}
            assert hist_by_sum["bare-pct-hint"]["body"] == "Keep text on bad hint"
            assert hist_by_sum["bare-pct-hint"]["icon"] == "image://icon/dialog-information"
            assert hist_by_sum["bare-pct-appicon"]["body"] == "Keep text on bad appicon"

            # Inject a malformed URI, a traversal URI, and an outside-iconRoot sentinel alongside real cached copies before pruning:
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
            ipc("injectIconFile", "corrupt|traversal", cache_prefix + "../../" + quote(outside_sentinel.name))

            ipc("clearHistory")
            ipc("prune")
            wait_for(lambda: st()["iconFilesCount"] == 0, "pruned cached icons", proc=proc)
            wait_for(lambda: all(not p.exists() for p in cached_copies), "cached copies deleted from disk")
            assert outside_sentinel.exists(), "pruneIcons() must never delete files outside iconRoot"

            # Reusing the same object across two archive() calls must clone & freeze without mutating the earlier entry.
            reuse = json.loads(ipc("probeArchiveReuse"))
            assert reuse["len"] == 2 and reuse["firstKey"] != reuse["secondKey"], reuse
            assert reuse["frozen0"] is True and reuse["frozen1"] is True, reuse
            assert reuse["e0"] == {"key": reuse["firstKey"], "summary": "First", "body": "Body 1", "seen": False}, reuse
            assert reuse["e1"] == {"key": reuse["secondKey"], "summary": "Second", "body": "Body 2", "seen": True}, reuse
            ipc("clearHistory")
            wait_for(lambda: len(st()["history"]) == 0, "history cleared after archive reuse check", proc=proc)

            # Coalesced batch serialization & incremental entry cache checks:
            # 1) 100 archived items in a single batch -> 1 history flush, 100 entries encoded (vs 100 flushes / 5050 encoded before).
            ipc("resetMetrics")
            ipc("batchFill", "100")
            wait_for(lambda: st()["histFlushes"] >= 1 and len(st()["history"]) == 100, "batchFill(100) flushed", proc=proc)
            s_b100 = st()
            assert s_b100["histFlushes"] == 1 and s_b100["histEncoded"] == 100, s_b100

            # 2) markSeen + push 5 more + markSeen -> only the 5 newly added / newly seen entries are serialized.
            ipc("markSeen")
            wait_for(lambda: all(h["seen"] for h in st()["history"]), "all 100 marked seen", proc=proc)
            ipc("resetMetrics")
            ipc("batchFill", "5")
            wait_for(lambda: st()["histFlushes"] >= 1, "push(5) flushed", proc=proc)
            s_p5 = st()
            assert s_p5["histFlushes"] == 1 and s_p5["histEncoded"] == 5, s_p5
            ipc("resetMetrics")
            ipc("markSeen")
            wait_for(lambda: st()["histFlushes"] >= 1, "markSeen(5) flushed", proc=proc)
            s_ms5 = st()
            assert s_ms5["histFlushes"] == 1 and s_ms5["histEncoded"] == 5, s_ms5

            # 3) 105 native D-Bus notifications in DND -> incremental cache encodes only 105 entries total (vs 5550 before),
            #    no double live write on eviction, and clearHistory(100 quiet) coalesces to 1 hist + 1 live flush.
            ipc("clearHistory")
            wait_for(lambda: len(st()["history"]) == 0, "history cleared before DND burst", proc=proc)
            ipc("setDnd", "true")
            ipc("resetMetrics")
            for i in range(105):
                notify(f"DndBurst {i}", "Burst body", "dialog-information")
            wait_for(lambda: len(st()["history"]) == 100 and st()["quietCount"] == 100 and st()["histFlushes"] >= 105, "105 DND burst flushed", proc=proc)
            s_dnd = st()
            assert s_dnd["histEncoded"] == 105, f"expected 105 encoded entries (incremental cache), got {s_dnd}"
            assert s_dnd["liveFlushes"] == 105, f"expected 105 live flushes (no eviction double-write), got {s_dnd}"
            ipc("resetMetrics")
            ipc("clearHistory")
            wait_for(lambda: len(st()["history"]) == 0 and st()["quietCount"] == 0 and st()["histFlushes"] >= 1, "clearHistory(100 quiet) flushed", proc=proc)
            s_clr = st()
            assert s_clr["histFlushes"] == 1 and s_clr["liveFlushes"] == 1, s_clr

            log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text(errors="replace"))
            bad = [
                line for line in log.splitlines()
                if any(tok in line for tok in ("URIError", "WARN scene:", "TypeError", "ReferenceError", "Unable to assign", "Failed to load"))
                or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
            ]
            assert not bad, "Unexpected QML diagnostics:\n" + "\n".join(bad)
            print("PASS NotifsCodec unit tests, URI safety (full D-Bus), & coalesced batch serialization (fill/push/markSeen/closeAll/105 DND/clearHistory), 0 warnings")
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(rt)


if __name__ == "__main__":
    main()
