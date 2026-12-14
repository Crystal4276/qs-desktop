#!/usr/bin/env python3
"""Tests for automatic Office web app uploads (queue, open-file, open-link, extension)."""
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest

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
        claimed = oq.claim(str(self.profile_a), rec1["id"], now=1010.0)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["name"], f1.name)
        self.assertEqual(claimed["path"], str(f1.resolve()))
        self.assertEqual(claimed["mime"], "application/vnd.openxmlformats-officedocument.presentationml.presentation")
        self.assertIsNone(oq.claim(str(self.profile_a), rec1["id"], now=1010.0))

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
        self.assertIsNotNone(oq.claim(str(self.profile_a), rec2["id"], now=2010.0))
        self.assertIsNone(oq.take_claimed(str(self.profile_a), rec2["id"], now=2320.0))

    def test_profile_isolation_and_traversal_id(self):
        import office_queue as oq

        f = self.tmp / "secret.xlsx"
        f.write_bytes(b"PK\x03\x04xls")
        status, rec = oq.enqueue(str(self.profile_a), str(f), now=3000.0)
        self.assertEqual(status, "ok")

        # Profile B cannot see or claim Profile A's queued file.
        self.assertIsNone(oq.peek(str(self.profile_b), now=3001.0))
        self.assertIsNone(oq.claim(str(self.profile_b), rec["id"], now=3001.0))
        self.assertFalse(oq.complete(str(self.profile_b), rec["id"]))

        # Traversal or non-hex IDs are rejected outright.
        for bad_id in ("../escape", "deadbeef/../../x", "", "not-hex!", "a" * 10):
            self.assertFalse(oq.valid_id(bad_id))
            self.assertIsNone(oq.claim(str(self.profile_a), bad_id, now=3001.0))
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
            import time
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

        # File grows past cap before claim.
        deck.write_bytes(b"B" * 128)
        frames = self.run_host(
            {"action": "claim_upload", "id": rec["id"]},
            profile=self.profile_a,
            extra_env={"QS_OFFICE_MAX_BYTES": "64"},
        )
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][1]["type"], "error")


if __name__ == "__main__":
    unittest.main()
