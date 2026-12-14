"""Per-profile short-lived FIFO queue for automatic Office web app uploads."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import socket
import stat
import subprocess
import time
from urllib.parse import unquote, urlparse

MAX_FILE_BYTES = 250 * 1024 * 1024  # 250 MiB
PENDING_TTL_S = 120
CLAIMED_TTL_S = 300
CHUNK_BYTES = 512 * 1024  # 512 KiB raw -> ~683 KiB base64 JSON (< 1 MiB native messaging limit)

_ID_RE = re.compile(r"\A[0-9a-f]{16,64}\Z")
_EXT_ID = "mopkhfonaekokcaeedagokokajbmahjb"
_CHROMIUM_BINS = {"chromium", "chrome", "google-chrome", "google-chrome-stable", "chromium-browser"}

_OFFICE_MIMES = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pptm": "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
    ".ppsx": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    ".ppsm": "application/vnd.ms-powerpoint.slideshow.macroEnabled.12",
    ".pps": "application/vnd.ms-powerpoint",
    ".ppt": "application/vnd.ms-powerpoint",
    ".potx": "application/vnd.openxmlformats-officedocument.presentationml.template",
    ".potm": "application/vnd.ms-powerpoint.template.macroEnabled.12",
    ".pot": "application/vnd.ms-powerpoint",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".docm": "application/vnd.ms-word.document.macroEnabled.12",
    ".doc": "application/msword",
    ".dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    ".dotm": "application/vnd.ms-word.template.macroEnabled.12",
    ".dot": "application/msword",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".rtf": "application/rtf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
    ".xls": "application/vnd.ms-excel",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".csv": "text/csv",
}


def max_file_bytes() -> int:
    raw = os.environ.get("QS_OFFICE_MAX_BYTES")
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return MAX_FILE_BYTES


def queue_root() -> Path:
    override = os.environ.get("QS_OFFICE_QUEUE_DIR")
    if override:
        return Path(override)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "qs-desktop/office-upload"
    return Path(f"/tmp/qs-desktop-{os.getuid()}/office-upload")


def profile_key(profile_dir: str) -> str:
    canonical = os.path.realpath(profile_dir)
    return hashlib.sha256(os.fsencode(canonical)).hexdigest()[:32]


def profile_dir_from_args(args: list[str]) -> str | None:
    found: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        if arg.startswith("--user-data-dir="):
            val = arg.split("=", 1)[1]
            if val:
                found = val
        elif arg == "--user-data-dir" and i + 1 < len(args):
            if args[i + 1]:
                found = args[i + 1]
            i += 1
        i += 1
    return found


def _extract_single_slot_candidate(line: str, start: int) -> str | None:
    tail = line[start:]
    next_flag = re.search(r"\s+--", tail)
    segment = tail[:next_flag.start()] if next_flag else tail
    candidate = segment.strip()
    if len(candidate) >= 2 and candidate[0] == candidate[-1] and candidate[0] in ("'", '"'):
        candidate = candidate[1:-1]
    if candidate and os.path.isdir(candidate):
        return candidate
    cur = candidate
    while " " in cur:
        cur = cur.rsplit(" ", 1)[0].rstrip()
        if cur and os.path.isdir(cur):
            return cur
    return candidate or None


def profile_dir_from_cmdline(raw_cmd: bytes) -> str | None:
    trimmed = raw_cmd.rstrip(b"\0")
    if not trimmed:
        return None
    parts = [part.decode("utf-8", "surrogateescape") for part in trimmed.split(b"\0")]
    if len(parts) > 1:
        return profile_dir_from_args(parts)

    # Chromium overwrites /proc/<pid>/cmdline into a single space-joined string without quoting spaces.
    line = parts[0]
    sep = re.search(r"\s+--(?:\s|$)", line)
    head = line[:sep.start()] if sep else line
    matches = list(re.finditer(r"(?:^|\s)--user-data-dir(?:=|\s+)", head))
    if not matches:
        return None
    # Chromium's CommandLine keeps the last switch occurrence.
    for match in reversed(matches):
        cand = _extract_single_slot_candidate(head, match.end())
        if cand and os.path.isdir(cand):
            return cand
    try:
        parsed = profile_dir_from_args(shlex.split(head))
        if parsed:
            return parsed
    except ValueError:
        pass
    return _extract_single_slot_candidate(head, matches[-1].end())


def _is_main_chromium_browser(raw_cmd: bytes) -> bool:
    parts = [part.decode("utf-8", "surrogateescape") for part in raw_cmd.rstrip(b"\0").split(b"\0") if part]
    if not parts:
        return False
    if len(parts) == 1:
        first = parts[0].split(" ", 1)[0]
        has_type = " --type=" in parts[0]
    else:
        first = parts[0]
        has_type = any(a.startswith("--type=") for a in parts[1:])
    return os.path.basename(first) in _CHROMIUM_BINS and not has_type


def profile_dir_from_proc(start_pid: int | None = None) -> str | None:
    override = os.environ.get("QS_OFFICE_PROFILE_DIR")
    if override:
        return override
    pid = os.getppid() if start_pid is None else start_pid
    seen: set[int] = set()
    for _ in range(32):
        if pid <= 1 or pid in seen:
            return None
        seen.add(pid)
        try:
            raw_cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return None
        found = profile_dir_from_cmdline(raw_cmd)
        if found:
            return found
        # Stop at a main Chromium browser process lacking --user-data-dir rather than climbing past it.
        if _is_main_chromium_browser(raw_cmd):
            return None
        try:
            status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        match = re.search(r"^PPid:\s*(\d+)", status, re.M)
        if not match:
            return None
        pid = int(match.group(1))
    return None


def valid_id(upload_id: object) -> bool:
    return isinstance(upload_id, str) and bool(_ID_RE.match(upload_id))


def _mkdir_owned(path: Path) -> None:
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise PermissionError(f"Queue path is not a directory: {path}")
    if st.st_uid != os.getuid():
        raise PermissionError(f"Queue directory not owned by current user: {path}")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISDIR(fst.st_mode) or fst.st_uid != os.getuid():
            raise PermissionError(f"Queue directory verification failed: {path}")
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def _verify_owned_dir(path: Path) -> bool:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and (st.st_mode & 0o077) == 0
    except OSError:
        return False
    finally:
        os.close(fd)


def _profile_dir(profile_dir: str, create: bool = False) -> Path | None:
    root = queue_root()
    pdir = root / profile_key(profile_dir)
    if create:
        if os.environ.get("QS_OFFICE_QUEUE_DIR"):
            root.parent.mkdir(parents=True, exist_ok=True)
            _mkdir_owned(root)
        else:
            _mkdir_owned(root.parent)
            _mkdir_owned(root)
        _mkdir_owned(pdir)
        return pdir
    chain = [root, pdir] if os.environ.get("QS_OFFICE_QUEUE_DIR") else [root.parent, root, pdir]
    for d in chain:
        if not _verify_owned_dir(d):
            return None
    return pdir


def _guess_mime(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext in _OFFICE_MIMES:
        return _OFFICE_MIMES[ext]
    guessed, _ = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"


def resolve_local_path(raw_target: str) -> str | None:
    if "\x00" in raw_target:
        return None
    if raw_target.startswith("file://"):
        parsed = urlparse(raw_target)
        if parsed.netloc not in ("", "localhost") or not parsed.path:
            return None
        decoded = unquote(parsed.path)
        if "\x00" in decoded:
            return None
        return os.path.abspath(decoded)
    return os.path.abspath(raw_target)


def _safe_utf8_name(name: str) -> str:
    return name.encode("utf-8", "replace").decode("utf-8")


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def prune(qdir: Path, now: float | None = None) -> None:
    try:
        items = list(qdir.iterdir())
    except OSError:
        return
    ts = time.time() if now is None else now
    for item in items:
        name = item.name
        if name.endswith(".json"):
            rec = _read_json(item)
            created = rec.get("created") if rec else None
            if not isinstance(created, (int, float)) or (ts - created) > PENDING_TTL_S:
                _unlink_quiet(item)
        elif name.endswith(".claimed"):
            try:
                mtime = os.lstat(item).st_mtime
            except OSError:
                continue
            if (ts - mtime) > CLAIMED_TTL_S:
                _unlink_quiet(item)
        elif name.startswith((".tmp-", ".take-")):
            try:
                mtime = os.lstat(item).st_mtime
            except OSError:
                continue
            if (ts - mtime) > PENDING_TTL_S:
                _unlink_quiet(item)


def enqueue(
    profile_dir: str,
    raw_target: str,
    now: float | None = None,
    max_bytes: int | None = None,
) -> tuple[str, dict | str]:
    ts = time.time() if now is None else now
    limit = max_file_bytes() if max_bytes is None else max_bytes

    local_path = resolve_local_path(raw_target)
    if not local_path:
        return "invalid", "Unsupported file URI"

    name = _safe_utf8_name(os.path.basename(local_path) or "document")
    try:
        real_path = os.path.realpath(local_path)
        open_flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(real_path, open_flags)
    except (OSError, ValueError):
        return "invalid", "File not found or unreadable"

    try:
        st = os.fstat(fd)
    except OSError:
        return "invalid", "File not found or unreadable"
    finally:
        os.close(fd)

    if not stat.S_ISREG(st.st_mode):
        return "invalid", "Not a regular file"

    if st.st_size > limit:
        return "too_large", {"name": name, "path": local_path, "size": st.st_size}

    try:
        real_path.encode("utf-8")
        local_path.encode("utf-8")
    except UnicodeEncodeError:
        return "invalid", "File path is not valid UTF-8"

    pdir = _profile_dir(profile_dir, create=True)
    prune(pdir, now=ts)

    upload_id = secrets.token_hex(16)
    record = {
        "id": upload_id,
        "path": real_path,
        "display_path": local_path,
        "name": name,
        "mime": _guess_mime(name),
        "size": st.st_size,
        "created": ts,
    }

    tmp_path = pdir / f".tmp-{upload_id}"
    final_path = pdir / f"{int(ts * 1_000_000_000):020d}-{upload_id}.json"
    payload = json.dumps(record, ensure_ascii=False).encode("utf-8")
    write_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    wfd = os.open(tmp_path, write_flags, 0o600)
    try:
        with os.fdopen(wfd, "wb") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(payload)
        os.replace(tmp_path, final_path)
    except BaseException:
        _unlink_quiet(tmp_path)
        raise
    return "ok", record


def peek(profile_dir: str, now: float | None = None) -> dict | None:
    pdir = _profile_dir(profile_dir, create=False)
    if pdir is None:
        return None
    ts = time.time() if now is None else now
    prune(pdir, now=ts)
    try:
        items = sorted(pdir.glob("*.json"))
    except OSError:
        return None
    for item in items:
        rec = _read_json(item)
        if rec and valid_id(rec.get("id")) and isinstance(rec.get("name"), str):
            return {"id": rec["id"], "name": rec["name"], "size": rec.get("size", 0)}
        _unlink_quiet(item)
    return None


def _find_pending_file(pdir: Path, upload_id: str) -> Path | None:
    suffix = f"-{upload_id}.json"
    try:
        items = sorted(pdir.glob("*.json"))
    except OSError:
        return None
    for item in items:
        if item.name.endswith(suffix):
            return item
    return None


def claim_file(
    profile_dir: str,
    upload_id: str,
    now: float | None = None,
    max_bytes: int | None = None,
) -> tuple[str, dict | None]:
    if not valid_id(upload_id):
        return "none", None
    pdir = _profile_dir(profile_dir, create=False)
    if pdir is None:
        return "none", None
    ts = time.time() if now is None else now
    limit = max_file_bytes() if max_bytes is None else max_bytes
    prune(pdir, now=ts)

    pending = _find_pending_file(pdir, upload_id)
    if pending is None:
        return "none", None

    claimed_path = pdir / f"{upload_id}.claimed"
    try:
        os.replace(pending, claimed_path)
    except FileNotFoundError:
        return "none", None
    try:
        os.utime(claimed_path, (ts, ts))
    except OSError:
        pass

    rec = _read_json(claimed_path)
    if not rec or not isinstance(rec.get("path"), str):
        _unlink_quiet(claimed_path)
        return "error", {"reason": "corrupt_entry", "rec": None}
    try:
        st = os.lstat(rec["path"])
    except OSError:
        _unlink_quiet(claimed_path)
        return "error", {"reason": "unreadable", "rec": rec}
    if not stat.S_ISREG(st.st_mode):
        _unlink_quiet(claimed_path)
        return "error", {"reason": "not_regular", "rec": rec}
    if st.st_size > limit:
        _unlink_quiet(claimed_path)
        return "error", {"reason": "too_large", "rec": rec}

    rec["size"] = st.st_size
    return "ok", rec


def complete(profile_dir: str, upload_id: str) -> bool:
    if not valid_id(upload_id):
        return False
    pdir = _profile_dir(profile_dir, create=False)
    if pdir is None:
        return False
    claimed_path = pdir / f"{upload_id}.claimed"
    try:
        claimed_path.unlink()
        return True
    except OSError:
        return False


def take_claimed(profile_dir: str, upload_id: str, now: float | None = None) -> dict | None:
    if not valid_id(upload_id):
        return None
    pdir = _profile_dir(profile_dir, create=False)
    if pdir is None:
        return None
    ts = time.time() if now is None else now
    prune(pdir, now=ts)

    claimed_path = pdir / f"{upload_id}.claimed"
    if not claimed_path.exists():
        pending = _find_pending_file(pdir, upload_id)
        if pending is None:
            return None
        try:
            os.replace(pending, claimed_path)
        except FileNotFoundError:
            return None

    take_path = pdir / f".take-{upload_id}-{secrets.token_hex(4)}"
    try:
        os.replace(claimed_path, take_path)
    except FileNotFoundError:
        return None
    rec = _read_json(take_path)
    _unlink_quiet(take_path)
    return rec


def _profile_has_live_lock(profile_dir: Path) -> bool:
    lock = profile_dir / "SingletonLock"
    try:
        target = os.readlink(lock)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    host, sep, pid_str = target.rpartition("-")
    if not sep or not pid_str.isdecimal() or host != socket.gethostname():
        return True
    try:
        os.kill(int(pid_str), 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def refresh_stale_service_worker(profile_dir: str, ext_dir: Path) -> bool:
    """Clear only Default/Service Worker when Chromium cached an older unpacked SW version.

    Chromium's --load-extension loader updates manifest permissions on existing profiles
    but keeps serving the old cached Service Worker script when the extension path is
    unchanged. Removing Default/Service Worker once when the profile is idle forces a
    clean re-registration without touching cookies, login tokens, or Preferences.
    """
    manifest = _read_json(ext_dir / "manifest.json")
    expected_ver = manifest.get("version") if manifest else None
    if not isinstance(expected_ver, str) or not expected_ver:
        return False

    pdir = Path(profile_dir)
    if _profile_has_live_lock(pdir):
        return False

    prefs = _read_json(pdir / "Default/Preferences")
    if not prefs:
        return False
    ext_cfg = prefs.get("extensions", {}).get("settings", {}).get(_EXT_ID)
    if not isinstance(ext_cfg, dict):
        return False
    sw_info = ext_cfg.get("service_worker_registration_info")
    cached_ver = sw_info.get("version") if isinstance(sw_info, dict) else None
    if not isinstance(cached_ver, str) or cached_ver == expected_ver:
        return False

    sw_dir = pdir / "Default/Service Worker"
    try:
        st = os.lstat(sw_dir)
    except OSError:
        return False
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        return False
    shutil.rmtree(sw_dir, ignore_errors=True)
    return not sw_dir.exists()


def copy_and_notify(path: str | None, title: str, message: str) -> None:
    if path:
        try:
            subprocess.run(
                ["wl-copy", "--", path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        subprocess.run(
            ["notify-send", "--", _safe_utf8_name(title), _safe_utf8_name(message)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
