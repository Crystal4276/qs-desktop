#!/usr/bin/env python3
"""Tests for automatic Office web app uploads (queue, open-file, open-link, extension)."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import unquote

REPO = Path(__file__).resolve().parent.parent
WEBAPPS = REPO / "dotfiles/webapps"
sys.path.insert(0, str(WEBAPPS))


def write_stub(directory: Path, name: str, body: str) -> Path:
    script = directory / name
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    script.chmod(0o755)
    return script


class OfficeQueueTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="qs-office-q-")
        self.tmp = Path(self._tmp.name)
        self.qroot = self.tmp / "queue"
        self.old_env = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        self.profile_a = self.tmp / "profiles/Powerpoint0904"
        self.profile_b = self.tmp / "profiles/Word9053"
        self.profile_a.mkdir(parents=True)
        self.profile_b.mkdir(parents=True)

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
        else:
            os.environ["QS_OFFICE_QUEUE_DIR"] = self.old_env
        self._tmp.cleanup()

    def test_enqueue_peek_claim_complete_fifo(self):
        import office_queue as oq

        f1 = self.tmp / "Présentation (finale) 1.pptx"
        f2 = self.tmp / "deck 2.pptx"
        f1.write_bytes(b"PK\x03\x04one")
        f2.write_bytes(b"PK\x03\x04two")

        status1, rec1 = oq.enqueue(str(self.profile_a), str(f1), now=1000.0)
        status2, rec2 = oq.enqueue(str(self.profile_a), str(f2), now=1001.0)
        self.assertEqual(status1, "ok")
        self.assertEqual(status2, "ok")
        self.assertNotEqual(rec1["id"], rec2["id"])

        # Strict private permissions on root, profile subdir, and entry files.
        self.assertEqual(stat.S_IMODE(self.qroot.stat().st_mode), 0o700)
        pdir = self.qroot / oq.profile_key(str(self.profile_a))
        self.assertEqual(stat.S_IMODE(pdir.stat().st_mode), 0o700)
        entries = sorted(pdir.glob("*.json"))
        self.assertEqual(len(entries), 2)
        for entry in entries:
            self.assertEqual(stat.S_IMODE(entry.stat().st_mode), 0o600)

        # Peek is non-destructive and FIFO.
        p1 = oq.peek(str(self.profile_a), now=1005.0)
        p1_again = oq.peek(str(self.profile_a), now=1010.0)
        self.assertEqual(p1["id"], rec1["id"])
        self.assertEqual(p1["name"], f1.name)
        self.assertEqual(p1, p1_again)

        # Claim is atomic and single-winner.
        c_status, claimed = oq.claim_file(str(self.profile_a), rec1["id"], now=1010.0)
        self.assertEqual(c_status, "ok")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["name"], f1.name)
        self.assertEqual(claimed["path"], str(f1.resolve()))
        self.assertEqual(claimed["mime"], "application/vnd.openxmlformats-officedocument.presentationml.presentation")
        self.assertEqual(oq.claim_file(str(self.profile_a), rec1["id"], now=1010.0), ("none", None))

        # Second queued item is now at the front of the queue.
        p2 = oq.peek(str(self.profile_a), now=1011.0)
        self.assertEqual(p2["id"], rec2["id"])

        # Complete removes the claimed metadata.
        self.assertTrue(oq.complete(str(self.profile_a), rec1["id"]))
        self.assertFalse(oq.complete(str(self.profile_a), rec1["id"]))

    def test_symlink_preserves_basename_and_file_uri(self):
        import office_queue as oq

        target = self.tmp / "blob_without_ext"
        target.write_bytes(b"PK\x03\x04slide")
        link = self.tmp / "Mon rapport été.pptx"
        link.symlink_to(target)

        uri = f"file://{str(link).replace(' ', '%20').replace('é', '%C3%A9')}"
        status, rec = oq.enqueue(str(self.profile_a), uri, now=2000.0)
        self.assertEqual(status, "ok")
        self.assertEqual(rec["name"], "Mon rapport été.pptx")
        self.assertEqual(rec["path"], str(target.resolve()))
        self.assertEqual(rec["mime"], "application/vnd.openxmlformats-officedocument.presentationml.presentation")

    def test_expiry_pruning_and_sso_survival(self):
        import office_queue as oq

        f = self.tmp / "sso.docx"
        f.write_bytes(b"PK\x03\x04doc")
        status, rec = oq.enqueue(str(self.profile_a), str(f), now=1000.0)
        self.assertEqual(status, "ok")

        # Survives repeated peeks while SSO redirect happens within TTL (120 s).
        self.assertIsNotNone(oq.peek(str(self.profile_a), now=1060.0))
        self.assertIsNotNone(oq.peek(str(self.profile_a), now=1119.0))
        # Expired after PENDING_TTL_S (120 s).
        self.assertIsNone(oq.peek(str(self.profile_a), now=1121.0))

        # Claimed entries survive up to CLAIMED_TTL_S (300 s), then are pruned.
        status2, rec2 = oq.enqueue(str(self.profile_a), str(f), now=2000.0)
        self.assertEqual(status2, "ok")
        self.assertEqual(oq.claim_file(str(self.profile_a), rec2["id"], now=2010.0)[0], "ok")
        self.assertIsNone(oq.take_claimed(str(self.profile_a), rec2["id"], now=2320.0))

        # Orphaned .take-* temp files are also pruned.
        pdir = self.qroot / oq.profile_key(str(self.profile_a))
        orphan = pdir / ".take-deadbeef-1234"
        orphan.write_text("{}", encoding="utf-8")
        os.utime(orphan, (2000.0, 2000.0))
        oq.prune(pdir, now=2200.0)
        self.assertFalse(orphan.exists())

    def test_profile_isolation_and_traversal_id(self):
        import office_queue as oq

        f = self.tmp / "secret.xlsx"
        f.write_bytes(b"PK\x03\x04xls")
        status, rec = oq.enqueue(str(self.profile_a), str(f), now=3000.0)
        self.assertEqual(status, "ok")

        # Profile B cannot see or claim Profile A's queued file.
        self.assertIsNone(oq.peek(str(self.profile_b), now=3001.0))
        self.assertEqual(oq.claim_file(str(self.profile_b), rec["id"], now=3001.0), ("none", None))
        self.assertFalse(oq.complete(str(self.profile_b), rec["id"]))

        # Traversal, non-hex, and trailing-newline IDs are rejected outright.
        for bad_id in ("../escape", "deadbeef/../../x", "", "not-hex!", "a" * 10, "a" * 32 + "\n"):
            self.assertFalse(oq.valid_id(bad_id))
            self.assertEqual(oq.claim_file(str(self.profile_a), bad_id, now=3001.0), ("none", None))
            self.assertFalse(oq.complete(str(self.profile_a), bad_id))
            self.assertIsNone(oq.take_claimed(str(self.profile_a), bad_id, now=3001.0))

    def test_size_cap_and_non_regular_file(self):
        import office_queue as oq

        missing = self.tmp / "missing.pptx"
        self.assertEqual(oq.enqueue(str(self.profile_a), str(missing), now=4000.0)[0], "invalid")

        folder = self.tmp / "dir.pptx"
        folder.mkdir()
        self.assertEqual(oq.enqueue(str(self.profile_a), str(folder), now=4000.0)[0], "invalid")

        big = self.tmp / "big.pptx"
        big.write_bytes(b"x" * 64)
        status, info = oq.enqueue(str(self.profile_a), str(big), now=4000.0, max_bytes=32)
        self.assertEqual(status, "too_large")
        self.assertEqual(info["name"], "big.pptx")
        self.assertIsNone(oq.peek(str(self.profile_a), now=4001.0))

    def test_profile_dir_from_args(self):
        import office_queue as oq

        self.assertEqual(
            oq.profile_dir_from_args(["chromium", "--app=https://x", "--user-data-dir=/a/b c"]),
            "/a/b c",
        )
        self.assertEqual(
            oq.profile_dir_from_args(["chromium", "--user-data-dir", "/a/b"]),
            "/a/b",
        )
        self.assertIsNone(oq.profile_dir_from_args(["chromium", "--app=https://x"]))

    def test_profile_dir_from_cmdline_bytes_chromium_single_slot_with_spaces(self):
        import office_queue as oq

        spaced = self.tmp / "dir with space" / "Powerpoint profile"
        spaced.mkdir(parents=True)
        # Real Chromium single-slot space-joined cmdline (no quotes around spaces).
        raw = f"/usr/lib/chromium/chromium --headless=new --user-data-dir={spaced} --noerrdialogs https://x\x00".encode()
        self.assertEqual(oq.profile_dir_from_cmdline(raw), str(spaced))

        # Positional URL directly after --user-data-dir without another --flag.
        raw2 = f"/usr/lib/chromium/chromium --user-data-dir={spaced} https://powerpoint.cloud.microsoft/\x00".encode()
        self.assertEqual(oq.profile_dir_from_cmdline(raw2), str(spaced))

        # Standard NUL-separated argv.
        raw3 = b"python3\x00wrapper.py\x00--user-data-dir=" + str(spaced).encode() + b"\x00"
        self.assertEqual(oq.profile_dir_from_cmdline(raw3), str(spaced))

        # Last --user-data-dir wins, and flags after -- are ignored (Chromium semantics).
        other = self.tmp / "other_profile"
        other.mkdir()
        self.assertEqual(
            oq.profile_dir_from_args(["chromium", f"--user-data-dir={spaced}", f"--user-data-dir={other}"]),
            str(other),
        )
        self.assertIsNone(oq.profile_dir_from_args(["chromium", "--", f"--user-data-dir={other}"]))
        raw4 = f"/usr/lib/chromium/chromium --app=https://x/?q= --user-data-dir={spaced} --user-data-dir={other} --noerrdialogs\x00".encode()
        self.assertEqual(oq.profile_dir_from_cmdline(raw4), str(other))
        # Single-slot cmdline ignores --user-data-dir after ' -- '.
        raw5 = f"/usr/lib/chromium/chromium --app=https://x -- --user-data-dir={other}\x00".encode()
        self.assertIsNone(oq.profile_dir_from_cmdline(raw5))
        # Empty NUL-separated argument after --user-data-dir does not shift following flag.
        raw6 = b"chromium\x00--user-data-dir\x00\x00--app=https://x\x00"
        self.assertIsNone(oq.profile_dir_from_cmdline(raw6))
        # Main Chromium browser detection stops ancestor walk.
        self.assertTrue(oq._is_main_chromium_browser(b"/usr/lib/chromium/chromium --ozone-platform=wayland\x00"))
        self.assertFalse(oq._is_main_chromium_browser(b"/usr/lib/chromium/chromium --type=renderer\x00"))

    def test_queue_root_symlink_rejected_and_nul_uri_rejected(self):
        import office_queue as oq

        f = self.tmp / "ok.pptx"
        f.write_bytes(b"PK\x03\x04")
        # NUL byte in file:// URI returns invalid cleanly instead of raising ValueError.
        self.assertEqual(oq.enqueue(str(self.profile_a), "file:///tmp/bad%00name.pptx")[0], "invalid")

        # Symlink at queue root is refused by BOTH producer (enqueue) and consumers (peek/claim/complete/take).
        real_dir = self.tmp / "real_target"
        pdir_in_target = real_dir / oq.profile_key(str(self.profile_a))
        pdir_in_target.mkdir(parents=True)
        forged_id = "a" * 32
        forged = pdir_in_target / f"00000000000000000001-{forged_id}.json"
        forged.write_text(json.dumps({"id": forged_id, "path": str(f), "name": "ok.pptx", "created": 9e12}), encoding="utf-8")
        untouched = pdir_in_target / "unrelated.json"
        untouched.write_text("{}", encoding="utf-8")
        self.qroot.symlink_to(real_dir)
        with self.assertRaises(PermissionError):
            oq.enqueue(str(self.profile_a), str(f))
        self.assertIsNone(oq.peek(str(self.profile_a)))
        self.assertEqual(oq.claim_file(str(self.profile_a), forged_id), ("none", None))
        self.assertFalse(oq.complete(str(self.profile_a), forged_id))
        self.assertIsNone(oq.take_claimed(str(self.profile_a), forged_id))
        # Consumers must not prune or mutate files inside the symlink target.
        self.assertTrue(untouched.exists())

        # Overly permissive (0o777) queue directory is also refused by consumers.
        self.qroot.unlink()
        self.qroot.mkdir(mode=0o777)
        os.chmod(self.qroot, 0o777)
        pdir_bad = self.qroot / oq.profile_key(str(self.profile_a))
        pdir_bad.mkdir(mode=0o777)
        os.chmod(pdir_bad, 0o777)
        (pdir_bad / f"00000000000000000001-{forged_id}.json").write_text(
            json.dumps({"id": forged_id, "path": str(f), "name": "ok.pptx", "created": 9e12}),
            encoding="utf-8",
        )
        self.assertIsNone(oq.peek(str(self.profile_a)))
        self.assertEqual(oq.claim_file(str(self.profile_a), forged_id), ("none", None))

    def test_profile_key_handles_surrogate_bytes(self):
        import office_queue as oq

        key = oq.profile_key("/tmp/nonutf8_\udcff_profile")
        self.assertEqual(len(key), 32)

    def test_refresh_stale_service_worker_safety(self):
        import office_queue as oq

        prof = self.tmp / "sw_profile"
        default_dir = prof / "Default"
        sw_dir = default_dir / "Service Worker"
        sw_dir.mkdir(parents=True)
        (sw_dir / "cache.bin").write_bytes(b"old")
        (default_dir / "Cookies").write_bytes(b"keep-me")
        prefs = default_dir / "Preferences"
        ext_dir = WEBAPPS / "open-links"
        cur_ver = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))["version"]

        # 1. Matching version -> no-op.
        prefs.write_text(json.dumps({
            "extensions": {"settings": {"mopkhfonaekokcaeedagokokajbmahjb": {
                "service_worker_registration_info": {"version": cur_ver}
            }}}
        }), encoding="utf-8")
        self.assertFalse(oq.refresh_stale_service_worker(str(prof), ext_dir))
        self.assertTrue(sw_dir.exists())

        # 2. Stale version with LIVE SingletonLock -> must NOT touch Service Worker.
        prefs.write_text(json.dumps({
            "extensions": {"settings": {"mopkhfonaekokcaeedagokokajbmahjb": {
                "service_worker_registration_info": {"version": "1.0"}
            }}}
        }), encoding="utf-8")
        lock = prof / "SingletonLock"
        lock.symlink_to(f"{socket.gethostname()}-{os.getpid()}")
        self.assertFalse(oq.refresh_stale_service_worker(str(prof), ext_dir))
        self.assertTrue(sw_dir.exists())
        lock.unlink()

        # 3. Symlinked Service Worker dir -> refused (never follows symlink).
        shutil.rmtree(sw_dir)
        real_target = self.tmp / "precious"
        real_target.mkdir()
        (real_target / "keep.txt").write_text("safe", encoding="utf-8")
        sw_dir.symlink_to(real_target)
        self.assertFalse(oq.refresh_stale_service_worker(str(prof), ext_dir))
        self.assertTrue((real_target / "keep.txt").exists())
        sw_dir.unlink()

        # 4. Stale version, idle profile -> removes ONLY Service Worker, preserves Cookies & Preferences.
        sw_dir.mkdir()
        (sw_dir / "cache.bin").write_bytes(b"old")
        self.assertTrue(oq.refresh_stale_service_worker(str(prof), ext_dir))
        self.assertFalse(sw_dir.exists())
        self.assertEqual((default_dir / "Cookies").read_bytes(), b"keep-me")
        self.assertTrue(prefs.exists())


class OpenFileRelayTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="qs-open-file-")
        self.tmp = Path(self._tmp.name)
        self.qroot = self.tmp / "queue"
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        self.log_dir = self.tmp / "logs"
        self.log_dir.mkdir()
        self.profile = self.tmp / "profiles/Powerpoint0904"
        self.profile.mkdir(parents=True)

        write_stub(self.bin_dir, "wl-copy", f'printf "%s\\n" "$@" >> "{self.log_dir}/wl-copy.log"\n')
        write_stub(self.bin_dir, "notify-send", f'printf "%s\\n" "$@" >> "{self.log_dir}/notify.log"\n')
        write_stub(self.bin_dir, "fake-chromium", f'printf "%s\\n" "$@" > "{self.log_dir}/chromium.log"\n')

        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin_dir}:{self.env.get('PATH', '')}"
        self.env["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)

    def tearDown(self):
        self._tmp.cleanup()

    def test_open_file_happy_path_no_clipboard_no_notify(self):
        import office_queue as oq

        deck = self.tmp / "My Deck (v2).pptx"
        deck.write_bytes(b"PK\x03\x04pptx")

        r = subprocess.run(
            [
                str(WEBAPPS / "open-file"),
                str(deck),
                "--",
                "fake-chromium",
                "--app=https://www.office.com/launch/powerpoint",
                f"--user-data-dir={self.profile}",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        # Chromium launched WITHOUT the file argument.
        chrome_args = (self.log_dir / "chromium.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            chrome_args,
            ["--app=https://www.office.com/launch/powerpoint", f"--user-data-dir={self.profile}"],
        )
        # Silent happy path: no clipboard write, no notification.
        self.assertFalse((self.log_dir / "wl-copy.log").exists())
        self.assertFalse((self.log_dir / "notify.log").exists())
        # Queued for the exact profile.
        old = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            pending = oq.peek(str(self.profile))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        self.assertIsNotNone(pending)
        self.assertEqual(pending["name"], deck.name)

    def test_open_file_without_file_execs_directly(self):
        r = subprocess.run(
            [
                str(WEBAPPS / "open-file"),
                "--",
                "fake-chromium",
                "--app=https://www.office.com/launch/powerpoint",
                f"--user-data-dir={self.profile}",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.qroot.exists())
        self.assertFalse((self.log_dir / "wl-copy.log").exists())
        self.assertFalse((self.log_dir / "notify.log").exists())
        chrome_args = (self.log_dir / "chromium.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(chrome_args[0], "--app=https://www.office.com/launch/powerpoint")

    def test_open_file_oversize_falls_back_to_clipboard(self):
        big = self.tmp / "huge.pptx"
        big.write_bytes(b"A" * 64)
        env = dict(self.env, QS_OFFICE_MAX_BYTES="16")

        r = subprocess.run(
            [
                str(WEBAPPS / "open-file"),
                str(big),
                "--",
                "fake-chromium",
                f"--user-data-dir={self.profile}",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            (self.log_dir / "wl-copy.log").read_text(encoding="utf-8").splitlines(),
            ["--", str(big)],
        )
        notify_text = (self.log_dir / "notify.log").read_text(encoding="utf-8")
        self.assertIn("huge.pptx", notify_text)
        self.assertIn("250 MiB", notify_text)

    def test_open_file_dash_filename_nul_uri_and_safepath(self):
        # Filename starting with '-' must be passed after '--' to notify-send.
        dash_file = self.tmp / "-v.pptx"
        dash_file.write_bytes(b"A" * 32)
        env = dict(self.env, QS_OFFICE_MAX_BYTES="8", PYTHONSAFEPATH="1")
        r = subprocess.run(
            [str(WEBAPPS / "open-file"), str(dash_file), "--", "fake-chromium", f"--user-data-dir={self.profile}"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        notify_lines = (self.log_dir / "notify.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(notify_lines[0], "--")
        self.assertEqual(notify_lines[1], "-v.pptx")

        # Embedded NUL in file:// URI must NOT stop Chromium from launching.
        (self.log_dir / "chromium.log").unlink(missing_ok=True)
        r2 = subprocess.run(
            [str(WEBAPPS / "open-file"), "file:///tmp/bad%00.pptx", "--", "fake-chromium", f"--user-data-dir={self.profile}"],
            env=dict(self.env, PYTHONSAFEPATH="1"),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue((self.log_dir / "chromium.log").exists())

        # Symlinked queue dir must still launch Chromium with clipboard fallback.
        real_target = self.tmp / "qtarget"
        real_target.mkdir()
        bad_qroot = self.tmp / "bad-queue-link"
        bad_qroot.symlink_to(real_target)
        ok_file = self.tmp / "launch-anyway.pptx"
        ok_file.write_bytes(b"PK\x03\x04")
        (self.log_dir / "chromium.log").unlink(missing_ok=True)
        (self.log_dir / "wl-copy.log").unlink(missing_ok=True)
        r3 = subprocess.run(
            [str(WEBAPPS / "open-file"), str(ok_file), "--", "fake-chromium", f"--user-data-dir={self.profile}"],
            env=dict(self.env, QS_OFFICE_QUEUE_DIR=str(bad_qroot)),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertTrue((self.log_dir / "chromium.log").exists())
        self.assertIn(str(ok_file), (self.log_dir / "wl-copy.log").read_text(encoding="utf-8"))


def encode_native(msg: dict) -> bytes:
    body = json.dumps(msg).encode("utf-8")
    return struct.pack("=I", len(body)) + body


def decode_native_stream(raw: bytes) -> list[tuple[int, dict]]:
    out = []
    pos = 0
    while pos + 4 <= len(raw):
        (size,) = struct.unpack("=I", raw[pos:pos + 4])
        pos += 4
        chunk = raw[pos:pos + size]
        pos += size
        out.append((size, json.loads(chunk.decode("utf-8"))))
    assert pos == len(raw), f"trailing bytes in native stream: {len(raw) - pos}"
    return out


class OpenLinkNativeHostTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="qs-open-link-")
        self.tmp = Path(self._tmp.name)
        self.qroot = self.tmp / "queue"
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        self.log_dir = self.tmp / "logs"
        self.log_dir.mkdir()
        self.profile_a = self.tmp / "profiles/Powerpoint0904"
        self.profile_b = self.tmp / "profiles/Word9053"
        self.profile_a.mkdir(parents=True)
        self.profile_b.mkdir(parents=True)

        write_stub(self.bin_dir, "wl-copy", f'printf "%s\\n" "$@" >> "{self.log_dir}/wl-copy.log"\n')
        write_stub(self.bin_dir, "notify-send", f'printf "%s\\n" "$@" >> "{self.log_dir}/notify.log"\n')
        write_stub(self.bin_dir, "chromium", f'printf "%s\\n" "$@" > "{self.log_dir}/chromium.log"\n')

        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin_dir}:{self.env.get('PATH', '')}"
        self.env["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)

    def tearDown(self):
        self._tmp.cleanup()

    def run_host(self, msg: dict, profile: Path | None = None, extra_env: dict | None = None) -> list[tuple[int, dict]]:
        env = dict(self.env)
        if profile is not None:
            env["QS_OFFICE_PROFILE_DIR"] = str(profile)
        else:
            env.pop("QS_OFFICE_PROFILE_DIR", None)
        if extra_env:
            env.update(extra_env)
        r = subprocess.run(
            [str(WEBAPPS / "open-link")],
            input=encode_native(msg),
            capture_output=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        return decode_native_stream(r.stdout)

    def test_open_link_url_backward_compat(self):
        bad = self.run_host({"url": "javascript:alert(1)"})
        self.assertEqual([m for _, m in bad], [{"ok": False}])
        self.assertFalse((self.log_dir / "chromium.log").exists())

        good = self.run_host({"url": "https://example.test/path?x=1"})
        self.assertEqual([m for _, m in good], [{"ok": True}])
        # Wait briefly for detached stub chromium to write its log.
        for _ in range(20):
            if (self.log_dir / "chromium.log").exists():
                break
            time.sleep(0.05)
        self.assertEqual(
            (self.log_dir / "chromium.log").read_text(encoding="utf-8").splitlines(),
            ["--", "https://example.test/path?x=1"],
        )

    def test_open_link_peek_claim_chunked_complete(self):
        import office_queue as oq

        payload = os.urandom(1_300_000)  # > 1 MiB Chromium native messaging limit
        deck = self.tmp / "big presentation.pptx"
        deck.write_bytes(payload)

        old = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            status, rec = oq.enqueue(str(self.profile_a), str(deck))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        self.assertEqual(status, "ok")

        # Peek twice: non-destructive.
        for _ in range(2):
            frames = self.run_host({"action": "peek_upload"}, profile=self.profile_a)
            self.assertEqual(len(frames), 1)
            self.assertEqual(frames[0][1]["pending"], True)
            self.assertEqual(frames[0][1]["id"], rec["id"])
            self.assertEqual(frames[0][1]["name"], deck.name)

        # Claim streams meta + chunks (each < 1 MiB JSON) + done.
        frames = self.run_host({"action": "claim_upload", "id": rec["id"]}, profile=self.profile_a)
        self.assertGreaterEqual(len(frames), 4)
        for byte_len, _ in frames:
            self.assertLess(byte_len, 1_000_000)
        self.assertEqual(frames[0][1]["type"], "meta")
        self.assertEqual(frames[0][1]["name"], deck.name)
        self.assertEqual(frames[0][1]["size"], len(payload))
        self.assertEqual(frames[-1][1]["type"], "done")
        chunks = [base64.b64decode(m["data"]) for _, m in frames[1:-1]]
        self.assertTrue(all(m["type"] == "chunk" for _, m in frames[1:-1]))
        self.assertEqual(hashlib.sha256(b"".join(chunks)).hexdigest(), hashlib.sha256(payload).hexdigest())

        # Second claim on same ID returns none.
        frames2 = self.run_host({"action": "claim_upload", "id": rec["id"]}, profile=self.profile_a)
        self.assertEqual([m for _, m in frames2], [{"type": "none"}])

        # Complete removes claimed record once.
        done1 = self.run_host({"action": "complete_upload", "id": rec["id"]}, profile=self.profile_a)
        done2 = self.run_host({"action": "complete_upload", "id": rec["id"]}, profile=self.profile_a)
        self.assertEqual([m for _, m in done1], [{"ok": True}])
        self.assertEqual([m for _, m in done2], [{"ok": False}])

    def test_open_link_profile_isolation_via_proc(self):
        import office_queue as oq

        deck = self.tmp / "isolated.pptx"
        deck.write_bytes(b"PK\x03\x04iso")
        old = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            status, rec = oq.enqueue(str(self.profile_a), str(deck))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        self.assertEqual(status, "ok")

        # Launch a parent Python process with --user-data-dir=<profile> in its real /proc cmdline (no env override!).
        wrapper = (
            "import subprocess, sys\n"
            "r = subprocess.run([sys.argv[1]], input=sys.stdin.buffer.read(), capture_output=True)\n"
            "sys.stdout.buffer.write(r.stdout)\n"
            "sys.exit(r.returncode)\n"
        )
        env = dict(self.env)
        env.pop("QS_OFFICE_PROFILE_DIR", None)

        r_b = subprocess.run(
            [sys.executable, "-c", wrapper, str(WEBAPPS / "open-link"), f"--user-data-dir={self.profile_b}"],
            input=encode_native({"action": "peek_upload"}),
            capture_output=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(r_b.returncode, 0, r_b.stderr)
        self.assertEqual([m for _, m in decode_native_stream(r_b.stdout)], [{"pending": False}])

        r_a = subprocess.run(
            [sys.executable, "-c", wrapper, str(WEBAPPS / "open-link"), f"--user-data-dir={self.profile_a}"],
            input=encode_native({"action": "peek_upload"}),
            capture_output=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(r_a.returncode, 0, r_a.stderr)
        frames_a = decode_native_stream(r_a.stdout)
        self.assertEqual(frames_a[0][1]["pending"], True)
        self.assertEqual(frames_a[0][1]["id"], rec["id"])

    def test_open_link_fallback_copies_queued_path_only(self):
        import office_queue as oq

        deck = self.tmp / "fallback deck.pptx"
        deck.write_bytes(b"PK\x03\x04fb")
        old = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            status, rec = oq.enqueue(str(self.profile_a), str(deck))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        self.assertEqual(status, "ok")

        # Claim first, then fallback uses stored server record.
        self.run_host({"action": "claim_upload", "id": rec["id"]}, profile=self.profile_a)
        res = self.run_host({"action": "fallback_upload", "id": rec["id"]}, profile=self.profile_a)
        self.assertEqual([m for _, m in res], [{"ok": True}])
        self.assertEqual(
            (self.log_dir / "wl-copy.log").read_text(encoding="utf-8").splitlines(),
            ["--", str(deck)],
        )
        self.assertIn("fallback deck.pptx", (self.log_dir / "notify.log").read_text(encoding="utf-8"))

        # Unknown / traversal IDs return False and never invoke wl-copy again.
        (self.log_dir / "wl-copy.log").unlink()
        for bad in (rec["id"], "../etc/passwd", "0" * 32):
            res_bad = self.run_host({"action": "fallback_upload", "id": bad}, profile=self.profile_a)
            self.assertEqual([m for _, m in res_bad], [{"ok": False}])
        self.assertFalse((self.log_dir / "wl-copy.log").exists())

    def test_open_link_rejects_file_grown_over_cap(self):
        import office_queue as oq

        deck = self.tmp / "growing.pptx"
        deck.write_bytes(b"A" * 16)
        old = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            status, rec = oq.enqueue(str(self.profile_a), str(deck), max_bytes=64)
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        self.assertEqual(status, "ok")

        # File grows past cap before claim: error returned AND user gets clipboard/notification fallback.
        deck.write_bytes(b"B" * 128)
        frames = self.run_host(
            {"action": "claim_upload", "id": rec["id"]},
            profile=self.profile_a,
            extra_env={"QS_OFFICE_MAX_BYTES": "64"},
        )
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][1]["type"], "error")
        self.assertEqual(frames[0][1]["reason"], "too_large")
        self.assertIn(str(deck), (self.log_dir / "wl-copy.log").read_text(encoding="utf-8"))
        self.assertIn("growing.pptx", (self.log_dir / "notify.log").read_text(encoding="utf-8"))

    def test_open_link_fifo_toctou_broken_pipe_and_zero_byte(self):
        import office_queue as oq

        # 1. FIFO swapped in after enqueue must NOT block (O_NONBLOCK) and must return error.
        victim = self.tmp / "swap.pptx"
        victim.write_bytes(b"PK\x03\x04")
        old = os.environ.get("QS_OFFICE_QUEUE_DIR")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            _, rec = oq.enqueue(str(self.profile_a), str(victim))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        victim.unlink()
        os.mkfifo(victim)
        frames = self.run_host(
            {"action": "claim_upload", "id": rec["id"]},
            profile=self.profile_a,
            extra_env={"PYTHONSAFEPATH": "1"},
        )
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][1]["type"], "error")
        self.assertEqual(frames[0][1]["reason"], "not_regular")

        # 2. BrokenPipe mid-stream must exit 0 cleanly with empty stderr and remove .claimed.
        big = self.tmp / "pipe.pptx"
        big.write_bytes(os.urandom(2_500_000))
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            _, rec2 = oq.enqueue(str(self.profile_a), str(big))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        env = dict(self.env, QS_OFFICE_PROFILE_DIR=str(self.profile_a), PYTHONSAFEPATH="1")
        p = subprocess.Popen(
            [str(WEBAPPS / "open-link")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        assert p.stdin and p.stdout and p.stderr
        p.stdin.write(encode_native({"action": "claim_upload", "id": rec2["id"]}))
        p.stdin.close()
        hdr = p.stdout.read(4)
        self.assertEqual(len(hdr), 4)
        p.stdout.read(struct.unpack("=I", hdr)[0])
        p.stdout.close()  # triggers BrokenPipeError on next chunk write
        stderr = p.stderr.read()
        p.stderr.close()
        rc = p.wait(timeout=5)
        self.assertEqual(rc, 0, stderr.decode("utf-8", "replace"))
        self.assertEqual(stderr, b"")
        pdir = self.qroot / oq.profile_key(str(self.profile_a))
        self.assertFalse((pdir / f"{rec2['id']}.claimed").exists())

        # 3. Symlink swapped in after enqueue must be rejected (O_NOFOLLOW / lstat).
        sym_victim = self.tmp / "sym.pptx"
        secret_other = self.tmp / "other.txt"
        sym_victim.write_bytes(b"PK\x03\x04")
        secret_other.write_bytes(b"SECRET")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            _, rec_sym = oq.enqueue(str(self.profile_a), str(sym_victim))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        sym_victim.unlink()
        sym_victim.symlink_to(secret_other)
        frames_sym = self.run_host({"action": "claim_upload", "id": rec_sym["id"]}, profile=self.profile_a)
        self.assertEqual(len(frames_sym), 1)
        self.assertEqual(frames_sym[0][1]["type"], "error")
        self.assertEqual(frames_sym[0][1]["reason"], "not_regular")

        # 4. Small-frame BrokenPipeError (<= 8 KiB buffer) must also exit 0 with empty stderr.
        p_small = subprocess.Popen(
            [str(WEBAPPS / "open-link")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        assert p_small.stdin and p_small.stdout and p_small.stderr
        p_small.stdout.close()  # close BEFORE open-link writes its tiny {"pending": false} reply
        p_small.stdin.write(encode_native({"action": "peek_upload"}))
        p_small.stdin.close()
        err_small = p_small.stderr.read()
        p_small.stderr.close()
        self.assertEqual(p_small.wait(timeout=5), 0, err_small.decode("utf-8", "replace"))
        self.assertEqual(err_small, b"")

        # 5. 0-byte regular file streams cleanly (meta + done, 0 chunks).
        empty = self.tmp / "empty.csv"
        empty.write_bytes(b"")
        os.environ["QS_OFFICE_QUEUE_DIR"] = str(self.qroot)
        try:
            _, rec3 = oq.enqueue(str(self.profile_a), str(empty))
        finally:
            if old is None:
                os.environ.pop("QS_OFFICE_QUEUE_DIR", None)
            else:
                os.environ["QS_OFFICE_QUEUE_DIR"] = old
        frames3 = self.run_host({"action": "claim_upload", "id": rec3["id"]}, profile=self.profile_a)
        self.assertEqual([m["type"] for _, m in frames3], ["meta", "done"])
        self.assertEqual(frames3[0][1]["size"], 0)


class ChromiumExtensionTests(unittest.TestCase):
    EXPECTED_MATCHES = [
        "https://powerpoint.cloud.microsoft/*",
        "https://word.cloud.microsoft/*",
        "https://excel.cloud.microsoft/*",
    ]

    def test_manifest_scoping(self):
        manifest = json.loads((WEBAPPS / "open-links/manifest.json").read_text(encoding="utf-8"))
        self.assertIn("scripting", manifest.get("permissions", []))
        self.assertEqual(sorted(manifest.get("host_permissions", [])), sorted(self.EXPECTED_MATCHES))
        cs = manifest.get("content_scripts", [])
        self.assertEqual(len(cs), 1)
        self.assertEqual(sorted(cs[0]["matches"]), sorted(self.EXPECTED_MATCHES))
        self.assertEqual(cs[0]["js"], ["upload.js"])
        self.assertTrue((WEBAPPS / "open-links/upload.js").is_file())

    def _run_chromium_scenario(self, url_paths: str | list[str], files: list[tuple[str, bytes]] | None,
                               shorten_timeout_ms: int | None = None,
                               expected_uploads: int = 1,
                               extra_wait_s: float = 12.0):
        self.assertTrue(shutil.which("chromium"), "chromium must be installed for E2E test")
        paths = [url_paths] if isinstance(url_paths, str) else list(url_paths)
        with tempfile.TemporaryDirectory(prefix="qs-ext-e2e-") as raw_tmp:
            tmp = Path(raw_tmp)
            qroot = tmp / "queue"
            profile = tmp / "profile"
            profile.mkdir(parents=True)
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            log_dir = tmp / "logs"
            log_dir.mkdir()

            write_stub(bin_dir, "wl-copy", f'printf "%s\\n" "$@" >> "{log_dir}/wl-copy.log"\n')
            write_stub(bin_dir, "notify-send", f'printf "%s\\n" "$@" >> "{log_dir}/notify.log"\n')

            # Prepare disposable copy of extension adding only 127.0.0.1 for this local test server.
            ext_dir = tmp / "ext"
            shutil.copytree(WEBAPPS / "open-links", ext_dir)
            mpath = ext_dir / "manifest.json"
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            manifest["host_permissions"] = manifest.get("host_permissions", []) + ["http://127.0.0.1/*"]
            manifest["content_scripts"][0]["matches"] = manifest["content_scripts"][0]["matches"] + ["http://127.0.0.1/*"]
            mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

            if shorten_timeout_ms is not None:
                up = ext_dir / "upload.js"
                src = up.read_text(encoding="utf-8")
                self.assertIn("const FIND_BUTTON_TIMEOUT_MS = 15000;", src)
                up.write_text(src.replace("const FIND_BUTTON_TIMEOUT_MS = 15000;",
                                          f"const FIND_BUTTON_TIMEOUT_MS = {shorten_timeout_ms};"),
                              encoding="utf-8")

            # Native messaging wrapper injecting test queue dir and stub PATH, WITHOUT setting QS_OFFICE_PROFILE_DIR
            # so open-link genuinely verifies Chromium's /proc cmdline --user-data-dir.
            host_wrap = tmp / "open-link-wrap"
            host_wrap.write_text(
                "#!/bin/sh\n"
                f'export QS_OFFICE_QUEUE_DIR="{qroot}"\n'
                f'export PATH="{bin_dir}:$PATH"\n'
                f'exec "{WEBAPPS / "open-link"}" "$@"\n',
                encoding="utf-8",
            )
            host_wrap.chmod(0o755)
            nmh = profile / "NativeMessagingHosts"
            nmh.mkdir(parents=True, exist_ok=True)
            nm_manifest = json.loads((WEBAPPS / "qs_desktop.open_link.json").read_text(encoding="utf-8"))
            nm_manifest["path"] = str(host_wrap)
            (nmh / "qs_desktop.open_link.json").write_text(json.dumps(nm_manifest), encoding="utf-8")

            # Enqueue files via real open-file relay (with /bin/true as dummy command).
            src_files = []
            for file_name, file_bytes in (files or []):
                src_file = tmp / file_name
                src_file.write_bytes(file_bytes)
                src_files.append(str(src_file))
                env = os.environ.copy()
                env["QS_OFFICE_QUEUE_DIR"] = str(qroot)
                env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
                r = subprocess.run(
                    [str(WEBAPPS / "open-file"), str(src_file), "--", "/bin/true", f"--user-data-dir={profile}"],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(r.returncode, 0, r.stderr)

            uploads = []
            diag = {"decoy_clicks": 0, "upload_clicks": 0, "hook_seen": False, "noop_checked": False}
            lock = threading.Lock()
            uploaded_ev = threading.Event()
            visited_ev = threading.Event()

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, fmt, *args):
                    pass

                def do_GET(self):
                    if self.path == "/office":
                        visited_ev.set()
                        html = """<!doctype html><html><body>
                        <div id="root">Office mock</div>
                        <script>
                        const origDispatch = EventTarget.prototype.dispatchEvent;
                        const origClick = HTMLElement.prototype.click;
                        const origShow = HTMLInputElement.prototype.showPicker;
                        setTimeout(() => {
                            const btn = document.createElement('button');
                            btn.setAttribute('data-testid', '0301');
                            btn.textContent = 'Upload a file';
                            btn.addEventListener('click', () => {
                                fetch('/diag?event=upload_click').catch(() => {});
                                const inp = document.createElement('input');
                                inp.type = 'file';
                                inp.accept = '.pptx';
                                inp.addEventListener('change', async () => {
                                    const f = inp.files && inp.files[0];
                                    if (!f) return;
                                    const restored =
                                        EventTarget.prototype.dispatchEvent === origDispatch &&
                                        HTMLElement.prototype.click === origClick &&
                                        HTMLInputElement.prototype.showPicker === origShow;
                                    await fetch('/uploaded', {
                                        method: 'POST',
                                        headers: {
                                            'X-Filename': encodeURIComponent(f.name),
                                            'X-Mime': f.type || '',
                                            'X-Restored': String(restored),
                                        },
                                        body: f,
                                    });
                                });
                                document.body.appendChild(inp);
                                inp.dispatchEvent(new MouseEvent('click'));
                            });
                            document.body.appendChild(btn);
                            setTimeout(() => {
                                const hooked =
                                    Boolean(window[Symbol.for('qs_office_upload_hook')]) ||
                                    EventTarget.prototype.dispatchEvent !== origDispatch;
                                fetch('/diag?event=noop_check&hooked=' + hooked).catch(() => {});
                            }, 900);
                        }, 250);
                        </script></body></html>"""
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(html.encode("utf-8"))
                    elif self.path in ("/office-two-tabs", "/office-delayed"):
                        visited_ev.set()
                        opener = "window.open('/office-delayed', '_blank', 'width=800,height=600');" if self.path == "/office-two-tabs" else ""
                        html = f"""<!doctype html><html><body>
                        <div id="root">Office racing tab</div>
                        <script>
                        {opener}
                        // Both tabs load and peek id1 before either button appears at 600ms, forcing a claim race.
                        setTimeout(() => {{
                            const btn = document.createElement('button');
                            btn.setAttribute('data-testid', '0301');
                            btn.textContent = 'Upload a file';
                            btn.addEventListener('click', () => {{
                                const inp = document.createElement('input');
                                inp.type = 'file';
                                inp.addEventListener('change', async () => {{
                                    const f = inp.files && inp.files[0];
                                    if (!f) return;
                                    await fetch('/uploaded', {{
                                        method: 'POST',
                                        headers: {{
                                            'X-Filename': encodeURIComponent(f.name),
                                            'X-Mime': f.type || '',
                                            'X-Restored': 'true',
                                        }},
                                        body: f,
                                    }});
                                }});
                                document.body.appendChild(inp);
                                inp.dispatchEvent(new MouseEvent('click'));
                            }});
                            document.body.appendChild(btn);
                        }}, 600);
                        </script></body></html>"""
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(html.encode("utf-8"))
                    elif self.path == "/office-sso":
                        html = """<!doctype html><html><body>Signing in...
                        <script>setTimeout(() => { location.href = '/office'; }, 300);</script>
                        </body></html>"""
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(html.encode("utf-8"))
                    elif self.path == "/office-decoy-and-detached":
                        visited_ev.set()
                        # Decoy "Charger plus" present immediately; real icon button (whitespace innerText + aria-label)
                        # starts disabled, becomes enabled at 250ms, and triggers a DETACHED input via input.click().
                        html = """<!doctype html><html><body>
                        <button id="decoy">Charger plus</button>
                        <button id="real" aria-label="Upload a file" disabled><span> </span></button>
                        <script>
                        const origDispatch = EventTarget.prototype.dispatchEvent;
                        const origClick = HTMLElement.prototype.click;
                        const origShow = HTMLInputElement.prototype.showPicker;
                        document.getElementById('decoy').addEventListener('click', () => {
                            fetch('/diag?event=decoy_click').catch(() => {});
                        });
                        const real = document.getElementById('real');
                        real.addEventListener('click', () => {
                            const inp = document.createElement('input');
                            inp.type = 'file';
                            inp.addEventListener('change', async () => {
                                const f = inp.files && inp.files[0];
                                if (!f) return;
                                const restored =
                                    EventTarget.prototype.dispatchEvent === origDispatch &&
                                    HTMLElement.prototype.click === origClick &&
                                    HTMLInputElement.prototype.showPicker === origShow;
                                await fetch('/uploaded', {
                                    method: 'POST',
                                    headers: {
                                        'X-Filename': encodeURIComponent(f.name),
                                        'X-Mime': f.type || '',
                                        'X-Restored': String(restored),
                                    },
                                    body: f,
                                });
                            });
                            // Intentionally NOT appended to document.body!
                            inp.click();
                        });
                        setTimeout(() => { real.disabled = false; }, 250);
                        </script></body></html>"""
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(html.encode("utf-8"))
                    elif self.path == "/office-renamed":
                        visited_ev.set()
                        html = """<!doctype html><html><body>
                        <button id="manual-btn">Send locally</button>
                        <script>
                        const origDispatch = EventTarget.prototype.dispatchEvent;
                        const origClick = HTMLElement.prototype.click;
                        const origShow = HTMLInputElement.prototype.showPicker;
                        document.getElementById('manual-btn').addEventListener('click', () => {
                            const inp = document.createElement('input');
                            inp.type = 'file';
                            inp.addEventListener('change', async () => {
                                const f = inp.files && inp.files[0];
                                if (!f) return;
                                const restored =
                                    EventTarget.prototype.dispatchEvent === origDispatch &&
                                    HTMLElement.prototype.click === origClick &&
                                    HTMLInputElement.prototype.showPicker === origShow;
                                await fetch('/uploaded', {
                                    method: 'POST',
                                    headers: {
                                        'X-Filename': encodeURIComponent(f.name),
                                        'X-Mime': f.type || '',
                                        'X-Restored': String(restored),
                                    },
                                    body: f,
                                });
                            });
                            document.body.appendChild(inp);
                            inp.dispatchEvent(new MouseEvent('click'));
                        });
                        const poll = setInterval(async () => {
                            const r = await fetch('/fallback-fired');
                            if ((await r.text()) === 'yes') {
                                clearInterval(poll);
                                document.getElementById('manual-btn').click();
                            }
                        }, 150);
                        </script></body></html>"""
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(html.encode("utf-8"))
                    elif self.path.startswith("/diag"):
                        with lock:
                            if "event=decoy_click" in self.path:
                                diag["decoy_clicks"] += 1
                            elif "event=upload_click" in self.path:
                                diag["upload_clicks"] += 1
                            elif "event=noop_check" in self.path:
                                diag["noop_checked"] = True
                                if "hooked=true" in self.path:
                                    diag["hook_seen"] = True
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(b"ok")
                    elif self.path == "/fallback-fired":
                        fired = (log_dir / "wl-copy.log").exists() and (log_dir / "notify.log").exists()
                        self.send_response(200)
                        self.send_header("Content-Type", "text/plain")
                        self.end_headers()
                        self.wfile.write(b"yes" if fired else b"no")
                    else:
                        self.send_response(404)
                        self.end_headers()

                def do_POST(self):
                    if self.path == "/uploaded":
                        length = int(self.headers.get("Content-Length", "0"))
                        data = self.rfile.read(length)
                        with lock:
                            uploads.append({
                                "bytes": data,
                                "filename": unquote(self.headers.get("X-Filename", "")),
                                "mime": self.headers.get("X-Mime", ""),
                                "restored": self.headers.get("X-Restored", ""),
                            })
                            if len(uploads) >= expected_uploads:
                                uploaded_ev.set()
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(b"ok")
                    else:
                        self.send_response(404)
                        self.end_headers()

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()

            chrome = subprocess.Popen(
                [
                    "chromium",
                    "--headless=new",
                    f"--user-data-dir={profile}",
                    f"--load-extension={ext_dir}",
                    "--proxy-bypass-list=127.0.0.1",
                    "--disable-popup-blocking",
                    "--no-first-run",
                    "--no-default-browser-check",
                    *[f"http://127.0.0.1:{port}{p}" for p in paths],
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                if expected_uploads > 0:
                    ok = uploaded_ev.wait(timeout=extra_wait_s)
                    time.sleep(0.4)
                else:
                    visited_ev.wait(timeout=10.0)
                    deadline = time.time() + 3.0
                    while time.time() < deadline:
                        with lock:
                            if diag["noop_checked"]:
                                break
                        time.sleep(0.1)
                    ok = len(uploads) > 0
            finally:
                chrome.terminate()
                try:
                    _, stderr = chrome.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    chrome.kill()
                    _, stderr = chrome.communicate()
                server.shutdown()
                server.server_close()

            qfiles = list(qroot.rglob("*")) if qroot.exists() else []
            qfile_names = [p.name for p in qfiles if p.is_file()]
            return {
                "uploaded": ok,
                "uploads": uploads,
                "received": uploads[0] if uploads else {},
                "diag": diag,
                "wl_copy": (log_dir / "wl-copy.log").read_text(encoding="utf-8") if (log_dir / "wl-copy.log").exists() else "",
                "notify": (log_dir / "notify.log").read_text(encoding="utf-8") if (log_dir / "notify.log").exists() else "",
                "queue_files": qfile_names,
                "src_file": src_files[0] if src_files else "",
                "stderr": stderr.decode("utf-8", "replace")[-1200:],
            }

    def test_chromium_extension_auto_upload_e2e(self):
        payload = os.urandom(1_200_000)  # > 1 MiB to verify chunked end-to-end streaming in real Chromium
        res = self._run_chromium_scenario("/office", [("Présentation Q4.pptx", payload)], expected_uploads=1)
        self.assertTrue(res["uploaded"], f"Auto-upload did not complete. stderr:\n{res['stderr']}")
        self.assertEqual(res["received"]["filename"], "Présentation Q4.pptx")
        self.assertEqual(
            res["received"]["mime"],
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
        self.assertEqual(res["received"]["restored"], "true")
        self.assertEqual(
            hashlib.sha256(res["received"]["bytes"]).hexdigest(),
            hashlib.sha256(payload).hexdigest(),
        )
        self.assertEqual(res["wl_copy"], "")
        self.assertEqual(res["notify"], "")
        self.assertEqual(res["queue_files"], [])

    def test_chromium_extension_competing_back_to_back_tabs_e2e(self):
        # Two files queued back-to-back, two tabs peek concurrently before claiming: both must upload without stranding #2.
        p1 = b"PK\x03\x04deck-one"
        p2 = b"PK\x03\x04deck-two"
        res = self._run_chromium_scenario(
            "/office-two-tabs",
            [("Deck 1.pptx", p1), ("Deck 2.pptx", p2)],
            expected_uploads=2,
            extra_wait_s=15.0,
        )
        self.assertTrue(res["uploaded"], f"Got {len(res['uploads'])}/2 uploads. stderr:\n{res['stderr']}")
        by_name = {u["filename"]: u["bytes"] for u in res["uploads"]}
        self.assertEqual(by_name, {"Deck 1.pptx": p1, "Deck 2.pptx": p2})
        self.assertEqual(res["queue_files"], [])

    def test_chromium_extension_decoy_button_aria_label_and_detached_input_e2e(self):
        payload = b"PK\x03\x04detached-aria"
        res = self._run_chromium_scenario(
            "/office-decoy-and-detached",
            [("Detached.pptx", payload)],
            expected_uploads=1,
        )
        self.assertTrue(res["uploaded"], f"Detached/aria-label upload failed. stderr:\n{res['stderr']}")
        self.assertEqual(res["diag"]["decoy_clicks"], 0, "Decoy 'Charger plus' button must not be clicked")
        self.assertEqual(res["received"]["filename"], "Detached.pptx")
        self.assertEqual(res["received"]["bytes"], payload)
        self.assertEqual(res["received"]["restored"], "true")
        self.assertEqual(res["queue_files"], [])

    def test_chromium_extension_survives_sso_redirect_e2e(self):
        payload = b"PK\x03\x04sso-preserved-deck"
        res = self._run_chromium_scenario("/office-sso", [("After SSO.pptx", payload)], expected_uploads=1)
        self.assertTrue(res["uploaded"], f"SSO redirect lost queued upload. stderr:\n{res['stderr']}")
        self.assertEqual(res["received"]["filename"], "After SSO.pptx")
        self.assertEqual(res["received"]["bytes"], payload)
        self.assertEqual(res["queue_files"], [])

    def test_chromium_extension_fallback_one_click_e2e(self):
        payload = b"PK\x03\x04fallback-one-click"
        res = self._run_chromium_scenario(
            "/office-renamed",
            [("Fallback Deck.pptx", payload)],
            shorten_timeout_ms=1000,
            expected_uploads=1,
        )
        self.assertTrue(res["uploaded"], f"1-click fallback did not inject file. stderr:\n{res['stderr']}")
        self.assertEqual(res["received"]["filename"], "Fallback Deck.pptx")
        self.assertEqual(res["received"]["bytes"], payload)
        self.assertEqual(res["received"]["restored"], "true")
        self.assertIn(res["src_file"], res["wl_copy"])
        self.assertIn("Fallback Deck.pptx", res["notify"])
        self.assertEqual(res["queue_files"], [])

    def test_chromium_extension_noop_when_nothing_queued(self):
        res = self._run_chromium_scenario("/office", None, expected_uploads=0)
        self.assertFalse(res["uploaded"])
        self.assertTrue(res["diag"]["noop_checked"])
        self.assertEqual(res["diag"]["upload_clicks"], 0)
        self.assertFalse(res["diag"]["hook_seen"])
        self.assertEqual(res["wl_copy"], "")
        self.assertEqual(res["notify"], "")

    def test_chromium_extension_upgrade_from_cached_v1_service_worker_e2e(self):
        """Upgrading an existing profile that cached v1.0 background.js must run the new service worker."""
        self.assertTrue(shutil.which("chromium"), "chromium must be installed for E2E test")
        with tempfile.TemporaryDirectory(prefix="qs-ext-upgrade-") as raw_tmp:
            tmp = Path(raw_tmp)
            qroot = tmp / "queue"
            profile = tmp / "profile"
            profile.mkdir(parents=True)

            # Step 1: seed profile with original v1.0 extension (service_worker: "background.js", no onMessage).
            ext_dir = tmp / "open-links"
            ext_dir.mkdir()
            cur_manifest = json.loads((WEBAPPS / "open-links/manifest.json").read_text(encoding="utf-8"))
            v1_manifest = {
                "manifest_version": 3,
                "name": cur_manifest["name"],
                "version": "1.0",
                "key": cur_manifest["key"],
                "permissions": ["webNavigation", "nativeMessaging"],
                "background": {"service_worker": "background.js"},
            }
            (ext_dir / "manifest.json").write_text(json.dumps(v1_manifest), encoding="utf-8")
            (ext_dir / "background.js").write_text("chrome.tabs.onRemoved.addListener(() => {});\n", encoding="utf-8")

            p1 = subprocess.Popen(
                [
                    "chromium",
                    "--headless=new",
                    f"--user-data-dir={profile}",
                    f"--load-extension={ext_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "about:blank",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                time.sleep(2.0)
            finally:
                p1.terminate()
                try:
                    p1.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p1.kill()
                    p1.wait()

            prefs = json.loads((profile / "Default/Preferences").read_text(encoding="utf-8", errors="replace"))
            sw_v1 = prefs.get("extensions", {}).get("settings", {}).get(
                "mopkhfonaekokcaeedagokokajbmahjb", {}
            ).get("service_worker_registration_info")
            self.assertEqual(sw_v1, {"version": "1.0"}, "Step 1 must seed cached v1.0 service worker")

            # Step 2: replace extension dir in-place with current repo extension (+ 127.0.0.1 test match).
            shutil.rmtree(ext_dir)
            shutil.copytree(WEBAPPS / "open-links", ext_dir)
            mpath = ext_dir / "manifest.json"
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            manifest["host_permissions"] = manifest.get("host_permissions", []) + ["http://127.0.0.1/*"]
            manifest["content_scripts"][0]["matches"] = manifest["content_scripts"][0]["matches"] + ["http://127.0.0.1/*"]
            mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

            host_wrap = tmp / "open-link-wrap"
            host_wrap.write_text(
                f'#!/bin/sh\nexport QS_OFFICE_QUEUE_DIR="{qroot}"\nexec "{WEBAPPS / "open-link"}" "$@"\n',
                encoding="utf-8",
            )
            host_wrap.chmod(0o755)
            nmh = profile / "NativeMessagingHosts"
            nmh.mkdir(parents=True, exist_ok=True)
            nm_manifest = json.loads((WEBAPPS / "qs_desktop.open_link.json").read_text(encoding="utf-8"))
            nm_manifest["path"] = str(host_wrap)
            (nmh / "qs_desktop.open_link.json").write_text(json.dumps(nm_manifest), encoding="utf-8")

            payload = b"PK\x03\x04upgraded-profile"
            deck = tmp / "Upgraded.pptx"
            deck.write_bytes(payload)
            env = dict(os.environ, QS_OFFICE_QUEUE_DIR=str(qroot))
            subprocess.run(
                [str(WEBAPPS / "open-file"), str(deck), "--", "/bin/true", f"--user-data-dir={profile}"],
                env=env,
                check=True,
            )

            received = {}
            uploaded_ev = threading.Event()

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, fmt, *args):
                    pass

                def do_GET(self):
                    html = """<!doctype html><html><body><button data-testid="0301">Upload a file</button>
                    <script>
                    document.querySelector('button').addEventListener('click', () => {
                        const inp = document.createElement('input');
                        inp.type = 'file';
                        inp.addEventListener('change', async () => {
                            const f = inp.files && inp.files[0];
                            if (!f) return;
                            await fetch('/uploaded', { method: 'POST', headers: {'X-Filename': encodeURIComponent(f.name)}, body: f });
                        });
                        document.body.appendChild(inp);
                        inp.dispatchEvent(new MouseEvent('click'));
                    });
                    </script></body></html>"""
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html.encode("utf-8"))

                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    received["bytes"] = self.rfile.read(length)
                    received["filename"] = unquote(self.headers.get("X-Filename", ""))
                    uploaded_ev.set()
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"ok")

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()

            p2 = subprocess.Popen(
                [
                    "chromium",
                    "--headless=new",
                    f"--user-data-dir={profile}",
                    f"--load-extension={ext_dir}",
                    "--proxy-bypass-list=127.0.0.1",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"http://127.0.0.1:{port}/office",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                ok = uploaded_ev.wait(timeout=10.0)
            finally:
                p2.terminate()
                try:
                    _, err = p2.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    p2.kill()
                    _, err = p2.communicate()
                server.shutdown()
                server.server_close()

            self.assertTrue(ok, f"Upload failed on upgraded v1.0 profile. stderr:\n{err.decode('utf-8', 'replace')[-800:]}")
            self.assertEqual(received.get("filename"), "Upgraded.pptx")
            self.assertEqual(received.get("bytes"), payload)


if __name__ == "__main__":
    unittest.main()
