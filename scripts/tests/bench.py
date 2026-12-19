"""Small internal helper library for isolated Quickshell / Wayland test benches.

Covers only the shared lifecycle operations: isolated repo copy and environment,
sensitive-command stubs, isolated Sway/Hyprland launch, Quickshell launch on a
private D-Bus with verified PID, explicit-PID IPC, teardown, and log diagnostics.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time
from typing import Callable, Iterable, Sequence

from tests.wayland_input import stop_proc_group, unmount_portal_doc

REPO = Path(__file__).resolve().parents[2]
DEFAULT_IGNORE = (".git", ".shots", ".agents", ".codex", ".aws", "__pycache__")
SENSITIVE_STUBS = ("nordvpn", "systemctl", "brightnessctl", "notify-send")
HOST_SESSION_VARS = (
    "SWAYSOCK",
    "I3SOCK",
    "HYPRLAND_INSTANCE_SIGNATURE",
    "WAYLAND_DISPLAY",
    "WAYLAND_SOCKET",
    "DISPLAY",
    "DBUS_SESSION_BUS_ADDRESS",
    "QS_IDLE_SOCKET",
    "QS_LOCK_STATE",
    "PIPEWIRE_REMOTE",
    "PULSE_SERVER",
    "PULSE_PROP",
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
QT_MISMATCH_BANNER = "Quickshell was built against Qt "


def run_cmd(*args: str, timeout: float = 15, **kwargs) -> str:
    """Run a command with DEVNULL stdin and return stripped stdout."""
    return subprocess.check_output(
        args,
        text=True,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=timeout,
        **kwargs,
    ).strip()


def wait_for(
    predicate: Callable[[], object],
    description: str = "condition",
    timeout: float = 15,
    interval: float = 0.05,
    proc: subprocess.Popen | None = None,
):
    """Poll predicate until truthy, failing early if proc exits unexpectedly."""
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(
                f"Process exited early (code {proc.returncode}) while waiting for {description}"
            )
        try:
            value = predicate()
            if value:
                return value
        except (subprocess.SubprocessError, OSError, ValueError, KeyError, IndexError, AssertionError) as exc:
            last_err = exc
        time.sleep(interval)
    detail = f": {last_err}" if last_err else ""
    raise AssertionError(f"Timed out waiting for {description}{detail}")


def copy_repo(dest: Path, repo: Path = REPO, extra_ignore: Sequence[str] = ()) -> Path:
    """Copy repository into an isolated directory, excluding git/cache/private dirs."""
    patterns = tuple(DEFAULT_IGNORE) + tuple(extra_ignore)
    shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*patterns))
    return dest


def install_stubs(
    bindir: Path,
    names: Iterable[str] = SENSITIVE_STUBS,
    exit_code: int = 1,
) -> Path:
    """Install inert shell stubs for host-sensitive binaries (never real NordVPN/systemd)."""
    bindir.mkdir(parents=True, exist_ok=True)
    body = f"#!/bin/sh\nexit {int(exit_code)}\n"
    for name in names:
        target = bindir / name
        target.write_text(body)
        target.chmod(0o755)
    return bindir


def isolated_env(
    work: Path,
    runtime: Path | None = None,
    bindir: Path | None = None,
    extra: dict[str, str] | None = None,
) -> tuple[dict[str, str], Path]:
    """Build a scrubbed isolated XDG/test environment and ensure runtime dir exists (0700)."""
    rt = runtime if runtime is not None else work / "r"
    rt.mkdir(parents=True, exist_ok=True)
    rt.chmod(0o700)
    env = dict(
        os.environ,
        XDG_RUNTIME_DIR=str(rt),
        XDG_STATE_HOME=str(work / "state"),
        XDG_CACHE_HOME=str(work / "cache"),
        QS_TEST="1",
        NO_COLOR="1",
        NO_AT_BRIDGE="1",
        GIO_USE_VFS="local",
        GVFS_DISABLE_FUSE="1",
    )
    if bindir is not None:
        env["PATH"] = f"{bindir}:{os.environ.get('PATH', '')}"
    for key in HOST_SESSION_VARS:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env, rt


def start_compositor(
    work: Path,
    runtime: Path,
    env: dict[str, str],
    compositor: str = "sway",
    width: int = 1920,
    height: int = 1200,
    scale: float = 1,
    workspace_tag: str = "qs-bench-test",
    renderer: str | None = "pixman",
    extra_sway_conf: str = "",
    log_name: str = "sway.log",
) -> tuple[subprocess.Popen, Path]:
    """Start an isolated headless Sway or nested Hyprland compositor and populate env in place."""
    if compositor not in ("sway", "hyprland"):
        raise ValueError(f"Unsupported compositor: {compositor!r}")
    log_path = work / log_name
    phys_w = round(width * scale)
    phys_h = round(height * scale)

    if compositor == "hyprland":
        config = work / "hyprland.lua"
        config.write_text(
            "hl.config({misc={disable_hyprland_logo=true,disable_splash_rendering=true,disable_autoreload=true},"
            "ecosystem={no_update_news=true,no_donation_nag=true},animations={enabled=false},cursor={no_warps=true}})\n"
        )
        parent = dict(os.environ)
        if not parent.get("XDG_RUNTIME_DIR") or not parent.get("WAYLAND_DISPLAY"):
            raise RuntimeError("Nested Hyprland requires a parent Wayland session")
        nested = dict(
            env,
            AQ_BACKEND="wayland",
            WAYLAND_DISPLAY=str(Path(parent["XDG_RUNTIME_DIR"]) / parent["WAYLAND_DISPLAY"]),
        )
        with log_path.open("w") as comp_log:
            proc = subprocess.Popen(
                ["Hyprland", "-c", str(config)],
                env=nested,
                stdin=subprocess.DEVNULL,
                stdout=comp_log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            def _hypr_ready():
                ipcs = (
                    [
                        p
                        for p in (runtime / "hypr").glob("*/.socket.sock")
                        if p.is_socket() and (p.parent / ".socket2.sock").is_socket()
                    ]
                    if (runtime / "hypr").exists()
                    else []
                )
                socks = [p for p in runtime.glob("wayland-*") if p.is_socket()]
                return (ipcs[0].parent.name, socks[0].name) if ipcs and socks else None

            sig, wl_name = wait_for(_hypr_ready, "nested Hyprland sockets", timeout=15, interval=0.1, proc=proc)
            time.sleep(0.4)
            if parent.get("HYPRLAND_INSTANCE_SIGNATURE"):
                for window in json.loads(run_cmd("hyprctl", "clients", "-j", env=parent)):
                    if window.get("pid") == proc.pid:
                        run_cmd(
                            "hyprctl",
                            "dispatch",
                            f'hl.dsp.window.move({{window="address:{window["address"]}",workspace="special:{workspace_tag}",follow=false}})',
                            env=parent,
                        )
            env.update(
                HYPRLAND_INSTANCE_SIGNATURE=sig,
                WAYLAND_DISPLAY=wl_name,
                QT_QPA_PLATFORM="wayland",
            )
            run_cmd("hyprctl", "output", "create", "headless", env=env)

            def _headless_outputs():
                return sorted(
                    m["name"]
                    for m in json.loads(run_cmd("hyprctl", "monitors", "-j", env=env))
                    if m["name"].startswith("HEADLESS")
                )

            outs = wait_for(_headless_outputs, "nested Hyprland HEADLESS output", timeout=10, interval=0.1, proc=proc)
            run_cmd(
                "hyprctl",
                "eval",
                f'hl.monitor({{output="{outs[0]}",mode="{phys_w}x{phys_h}@60",position="0x0",scale={scale}}}); '
                f'hl.monitor({{output="WAYLAND-1",disabled=true}})',
                env=env,
            )
            time.sleep(0.5)
        except BaseException:
            stop_proc_group(proc)
            raise
        return proc, log_path

    config = work / "sway.conf"
    sway_lines = [
        "xwayland disable",
        "swaybg_command -",
        f"output HEADLESS-1 mode {phys_w}x{phys_h} scale {scale}",
    ]
    if extra_sway_conf:
        sway_lines.append(extra_sway_conf.strip())
    config.write_text("\n".join(sway_lines) + "\n")
    sway_env = dict(env, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1")
    if renderer:
        sway_env["WLR_RENDERER"] = renderer
    else:
        sway_env.pop("WLR_RENDERER", None)
    with log_path.open("w") as comp_log:
        proc = subprocess.Popen(
            ["sway", "-c", str(config)],
            env=sway_env,
            stdin=subprocess.DEVNULL,
            stdout=comp_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        sock = runtime / f"sway-ipc.{os.getuid()}.{proc.pid}.sock"
        wait_for(sock.exists, "Sway IPC socket", timeout=10, interval=0.1, proc=proc)
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
        wl_file = work / "wayland"
        wl_file.unlink(missing_ok=True)
        run_cmd("swaymsg", "exec", f"echo $WAYLAND_DISPLAY > {shlex.quote(str(wl_file))}", env=env)
        wl_name = wait_for(
            lambda: wl_file.read_text().strip() if wl_file.exists() else "",
            "Sway Wayland display",
            timeout=10,
            interval=0.1,
            proc=proc,
        )
        env.update(WAYLAND_DISPLAY=wl_name, QT_QPA_PLATFORM="wayland")
    except BaseException:
        stop_proc_group(proc)
        raise
    return proc, log_path


def start_quickshell(
    root: Path,
    env: dict[str, str],
    log_path: Path,
    ipc_target: str | None = None,
    bus_file: Path | None = None,
    append_log: bool = False,
    timeout: float = 15,
) -> tuple[subprocess.Popen, str]:
    """Launch Quickshell under a private D-Bus session and return (wrapper_proc, qs_pid).

    Updates `env["DBUS_SESSION_BUS_ADDRESS"]` in place when `bus_file` is supplied
    (and removes any stale `DBUS_SESSION_BUS_ADDRESS` when `bus_file` is None).
    """
    if bus_file is not None:
        bus_file.unlink(missing_ok=True)
        cmd = [
            "dbus-run-session",
            "--",
            "sh",
            "-c",
            'printf "%s" "$DBUS_SESSION_BUS_ADDRESS" > "$1"; exec qs -p "$2"',
            "sh",
            str(bus_file),
            str(root),
        ]
    else:
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        cmd = ["dbus-run-session", "--", "qs", "-p", str(root)]

    mode = "a" if append_log else "w"
    with log_path.open(mode) as qs_log:
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=qs_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        pid = wait_for(
            lambda: run_cmd("pgrep", "-P", str(proc.pid), "-x", "qs"),
            "Quickshell child PID",
            timeout=timeout,
            interval=0.05,
            proc=proc,
        )
        if not str(pid).isdigit():
            raise RuntimeError(f"Expected numeric qs PID, got {pid!r}")
        if bus_file is not None:
            addr = wait_for(
                lambda: bus_file.read_text().strip() if bus_file.exists() else "",
                "private D-Bus address",
                timeout=timeout,
                interval=0.05,
                proc=proc,
            )
            if addr == os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
                raise RuntimeError("Refusing to use the inherited session bus")
            env["DBUS_SESSION_BUS_ADDRESS"] = addr
        if ipc_target is not None:
            wait_for(
                lambda: f"target {ipc_target}" in run_cmd("qs", "ipc", "--pid", str(pid), "show", env=env),
                f"IPC target {ipc_target}",
                timeout=timeout,
                interval=0.1,
                proc=proc,
            )
    except BaseException:
        stop_proc_group(proc)
        raise
    return proc, str(pid)


def qs_ipc(
    pid: str | int,
    target: str,
    method: str,
    *args: object,
    env: dict[str, str] | None = None,
    timeout: float = 15,
) -> str:
    """Invoke a Quickshell IPC method targeting an explicit numeric PID (never -c desktop)."""
    pid_str = str(pid)
    if not pid_str.isdigit():
        raise ValueError(f"qs_ipc requires an explicit numeric PID, got {pid!r}")
    return run_cmd(
        "qs",
        "ipc",
        "--pid",
        pid_str,
        "call",
        target,
        method,
        *(str(a) for a in args),
        env=env,
        timeout=timeout,
    )


def cleanup_bench(runtime: Path | None, *procs: subprocess.Popen | None) -> None:
    """Stop every process group and unmount any portal FUSE doc directory under runtime."""
    interrupt: BaseException | None = None
    for proc in procs:
        try:
            stop_proc_group(proc)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)) and interrupt is None:
                interrupt = exc
    if runtime is not None:
        try:
            unmount_portal_doc(runtime)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)) and interrupt is None:
                interrupt = exc
    if interrupt is not None:
        raise interrupt


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def find_log_issues(
    log_text: str,
    ignore_patterns: Sequence[str] = (),
    allow_pipewire: bool = False,
) -> list[str]:
    """Return unexpected QML warnings or runtime errors from a Quickshell log."""
    clean = strip_ansi(log_text)
    issues: list[str] = []
    for line in clean.splitlines():
        if QT_MISMATCH_BANNER in line:
            continue
        if any(pat in line for pat in ignore_patterns):
            continue
        if allow_pipewire and "quickshell.service.pipewire.loop:" in line:
            continue
        if (
            "WARN scene:" in line
            or "TypeError" in line
            or "ReferenceError" in line
            or "Failed to load" in line
            or "Unable to assign" in line
            or re.search(r"\b[Bb]inding loop\b", line)
            or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
        ):
            issues.append(line)
    return issues


def assert_clean_log(
    log_path: Path,
    ignore_patterns: Sequence[str] = (),
    allow_pipewire: bool = False,
) -> None:
    issues = find_log_issues(
        log_path.read_text(errors="replace"),
        ignore_patterns=ignore_patterns,
        allow_pipewire=allow_pipewire,
    )
    assert not issues, f"Unexpected diagnostics in {log_path.name}:\n" + "\n".join(issues)
