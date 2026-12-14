#!/usr/bin/env python3
"""Tests for automatic Office web app uploads (queue, open-file, open-link, extension)."""
import json
import os
from pathlib import Path
import stat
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


if __name__ == "__main__":
    unittest.main()
