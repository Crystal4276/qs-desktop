"""Small internal helper library for isolated Quickshell / Wayland test benches.

Covers only the shared lifecycle operations: isolated repo copy and environment
(including explicit icon theme configuration), sensitive-command stubs, isolated
Sway/Hyprland launch, Quickshell launch on a private D-Bus with verified PID,
explicit-PID IPC, teardown, and log diagnostics (separating known Qt version
mismatch banners from QML/runtime errors).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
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
DEFAULT_IGNORE = (".git", ".shots", ".agents", ".codex", ".aws", ".superpowers", "__pycache__", "*.zip")
DEFAULT_ICON_THEME = "Papirus-Dark"
SENSITIVE_STUBS = ("nordvpn", "systemctl", "brightnessctl", "notify-send", "agy", "codex", "claude", "grok")
HOST_SESSION_VARS = (
    "SWAYSOCK",
    "I3SOCK",
    "HYPRLAND_INSTANCE_SIGNATURE",
    "WAYLAND_DISPLAY",
    "WAYLAND_SOCKET",
    "DISPLAY",
    "DBUS_SESSION_BUS_ADDRESS",
    "DBUS_SESSION_BUS_PID",
    "DBUS_SESSION_BUS_WINDOWID",
    "DBUS_SYSTEM_BUS_ADDRESS",
    "QS_IDLE_SOCKET",
    "QS_LOCK_STATE",
    "QS_REMINDERS_SOCKET",
    "QS_DESKTOP_HOME",
    "QS_GREETER_DIR",
    "QS_HANDOFF_TEST",
    "QS_AGENT_USAGE_SCRIPT",
    "QS_SLEEP_ROOT",
    "QS_SYSFS_ROOT",
    "PIPEWIRE_REMOTE",
    "PIPEWIRE_RUNTIME_DIR",
    "PULSE_SERVER",
    "PULSE_PROP",
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
QT_MISMATCH_BANNER = "Quickshell was built against Qt "
QT_MISMATCH_RE = re.compile(
    r"^\s*(?:\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?\s+)?WARN:\s+"
    + re.escape(QT_MISMATCH_BANNER)
)


def parse_output_mode(mode: str) -> tuple[str, int, int]:
    """Normalize a WxH[@Hz] output mode into (hyprland_mode, width, height)."""
    raw = str(mode).strip()
    dims, sep, hz = raw.partition("@")
    match = re.fullmatch(r"(\d+)x(\d+)", dims)
    hz_match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:[Hh][Zz])?", hz) if sep else None
    if not match or (sep and not hz_match):
        raise ValueError(f"Invalid output mode: {mode!r}")
    w, h = int(match.group(1)), int(match.group(2))
    if w <= 0 or h <= 0:
        raise ValueError(f"Output mode dimensions must be positive: {mode!r}")
    if hz_match and float(hz_match.group(1)) <= 0:
        raise ValueError(f"Output mode refresh rate must be positive: {mode!r}")
    hypr_mode = f"{w}x{h}@{hz_match.group(1)}" if hz_match else f"{w}x{h}@60"
    return hypr_mode, w, h


def hyprland_scale_matches(actual: float, requested: float, width: int, height: int) -> bool:
    """Check whether a reported Hyprland monitor scale matches the requested scale.

    Hyprland snaps fractional scales that do not divide mode dimensions into integer
    logical pixels (e.g. 2560x1440 with requested 1.5 snaps to 1.6).
    """
    if not (math.isfinite(requested) and math.isfinite(actual) and requested > 0 and actual > 0):
        return False
    exact_div = (
        abs(width / requested - round(width / requested)) < 1e-6
        and abs(height / requested - round(height / requested)) < 1e-6
    )
    if exact_div:
        return abs(actual - requested) < 0.02
    return abs(actual - requested) < 0.25 and (requested <= 1.01 or actual > 1.01)


@dataclass(frozen=True)
class LogAnalysis:
    issues: tuple[str, ...]
    qt_mismatches: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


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


def configure_icon_theme(config_dir: Path, theme: str = DEFAULT_ICON_THEME) -> Path:
    """Write isolated qt6ct and GTK3 configs selecting an explicit icon theme for the bench."""
    qt6ct_dir = config_dir / "qt6ct"
    qt6ct_dir.mkdir(parents=True, exist_ok=True)
    conf = qt6ct_dir / "qt6ct.conf"
    conf.write_text(f"[Appearance]\nicon_theme={theme}\n")
    gtk3_dir = config_dir / "gtk-3.0"
    gtk3_dir.mkdir(parents=True, exist_ok=True)
    (gtk3_dir / "settings.ini").write_text(f"[Settings]\ngtk-icon-theme-name={theme}\n")
    return conf


def isolated_env(
    work: Path,
    runtime: Path | None = None,
    bindir: Path | None = None,
    extra: dict[str, str] | None = None,
    *,
    isolate_home: bool = False,
    icon_theme: str | None = DEFAULT_ICON_THEME,
) -> tuple[dict[str, str], Path]:
    """Build a scrubbed isolated XDG/test environment with an explicit icon theme."""
    rt = runtime if runtime is not None else work / "r"
    rt.mkdir(parents=True, exist_ok=True)
    rt.chmod(0o700)
    config_dir = work / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        XDG_RUNTIME_DIR=str(rt),
        XDG_CONFIG_HOME=str(config_dir),
        XDG_DATA_HOME=str(work / "data"),
        XDG_STATE_HOME=str(work / "state"),
        XDG_CACHE_HOME=str(work / "cache"),
        QS_TEST="1",
        NO_COLOR="1",
        NO_AT_BRIDGE="1",
        GIO_USE_VFS="local",
        GVFS_DISABLE_FUSE="1",
    )
    if isolate_home:
        home = work / "home"
        home.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(home)
    if icon_theme:
        configure_icon_theme(config_dir, icon_theme)
        env["QT_QPA_PLATFORMTHEME"] = "qt6ct"
    else:
        env.pop("QT_QPA_PLATFORMTHEME", None)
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
    swaybg_command: str | None = "-",
    extra_hypr_misc: str = "",
    outputs: Sequence[dict[str, object]] | None = None,
    log_name: str = "sway.log",
) -> tuple[subprocess.Popen, Path]:
    """Start an isolated headless Sway or nested Hyprland compositor and populate env in place."""
    if compositor not in ("sway", "hyprland"):
        raise ValueError(f"Unsupported compositor: {compositor!r}")
    if outputs is not None and len(outputs) == 0:
        raise ValueError("outputs must not be empty")
    log_path = work / log_name
    phys_w = round(width * scale)
    phys_h = round(height * scale)

    if compositor == "hyprland":
        misc_fields = "disable_hyprland_logo=true,disable_splash_rendering=true,disable_autoreload=true"
        if extra_hypr_misc:
            misc_fields += f",{extra_hypr_misc.strip().strip(',')}"
        config = work / "hyprland.lua"
        config.write_text(
            f"hl.config({{misc={{{misc_fields}}},"
            "ecosystem={no_update_news=true,no_donation_nag=true},animations={enabled=false},cursor={no_warps=true}})\n"
        )
        parent = dict(os.environ)
        parent_rt = parent.get("XDG_RUNTIME_DIR")
        parent_wl = parent.get("WAYLAND_DISPLAY")
        if not parent_rt or not parent_wl:
            raise RuntimeError("Nested Hyprland requires a parent Wayland session")
        parent_sock = Path(parent_wl) if Path(parent_wl).is_absolute() else Path(parent_rt) / parent_wl
        if not parent_sock.is_socket():
            raise RuntimeError(f"Parent Wayland socket not found for nested Hyprland: {parent_sock}")
        nested = dict(
            env,
            AQ_BACKEND="wayland",
            WAYLAND_DISPLAY=str(parent_sock),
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
            parent_sig = parent.get("HYPRLAND_INSTANCE_SIGNATURE")
            if parent_sig and sig == parent_sig:
                raise RuntimeError("Refusing to target parent Hyprland instance")
            env.update(
                HYPRLAND_INSTANCE_SIGNATURE=sig,
                WAYLAND_DISPLAY=wl_name,
                QT_QPA_PLATFORM="wayland",
            )
            if parent_sig:
                for _ in range(10):
                    moved = False
                    for window in json.loads(run_cmd("hyprctl", "clients", "-j", env=parent)):
                        if window.get("pid") == proc.pid:
                            run_cmd(
                                "hyprctl",
                                "dispatch",
                                f'hl.dsp.window.move({{window="address:{window["address"]}",workspace="special:{workspace_tag}",follow=false}})',
                                env=parent,
                            )
                            moved = True
                    if moved:
                        break
                    time.sleep(0.08)

            initial_monitors = json.loads(run_cmd("hyprctl", "monitors", "-j", env=env))
            if any(not m["name"].startswith(("HEADLESS-", "WAYLAND-")) for m in initial_monitors):
                raise RuntimeError(f"Refusing to mutate physical monitors: {initial_monitors}")

            out_specs = (
                list(outputs)
                if outputs is not None
                else [{"mode": f"{phys_w}x{phys_h}", "scale": scale, "x": 0, "y": 0}]
            )
            for _ in out_specs:
                run_cmd("hyprctl", "output", "create", "headless", env=env)

            def _headless_outputs():
                names = sorted(
                    m["name"]
                    for m in json.loads(run_cmd("hyprctl", "monitors", "-j", env=env))
                    if m["name"].startswith("HEADLESS")
                )
                return names if len(names) >= len(out_specs) else None

            outs = wait_for(
                _headless_outputs,
                f"nested Hyprland {len(out_specs)} HEADLESS output(s)",
                timeout=10,
                interval=0.1,
                proc=proc,
            )
            expected: dict[str, tuple[int, int, float, int, int]] = {}
            rules: list[str] = []
            for name, spec in zip(outs, out_specs):
                hypr_mode, exp_w, exp_h = parse_output_mode(str(spec["mode"]))
                exp_scale = float(spec.get("scale", 1))
                exp_x = int(spec.get("x", 0))
                exp_y = int(spec.get("y", 0))
                expected[name] = (exp_w, exp_h, exp_scale, exp_x, exp_y)
                rules.append(
                    f'hl.monitor({{output="{name}",mode="{hypr_mode}",'
                    f'position="{exp_x}x{exp_y}",scale={spec.get("scale", 1)}}})'
                )
            rules.append('hl.monitor({output="WAYLAND-1",disabled=true})')
            run_cmd("hyprctl", "eval", "; ".join(rules), env=env)

            def _monitors_configured():
                active = [
                    m for m in json.loads(run_cmd("hyprctl", "monitors", "-j", env=env)) if not m.get("disabled")
                ]
                if len(active) != len(expected):
                    return None
                by_name = {m["name"]: m for m in active}
                if set(by_name) != set(expected):
                    return None
                for name, (exp_w, exp_h, exp_scale, exp_x, exp_y) in expected.items():
                    mon = by_name[name]
                    if (
                        int(mon["width"]) != exp_w
                        or int(mon["height"]) != exp_h
                        or not hyprland_scale_matches(float(mon["scale"]), exp_scale, exp_w, exp_h)
                        or int(mon["x"]) != exp_x
                        or int(mon["y"]) != exp_y
                    ):
                        return None
                return active

            wait_for(_monitors_configured, "nested Hyprland configured HEADLESS outputs", timeout=10, interval=0.1, proc=proc)
        except BaseException:
            stop_proc_group(proc)
            raise
        return proc, log_path

    config = work / "sway.conf"
    sway_lines = ["xwayland disable"]
    if swaybg_command is not None:
        sway_lines.append(f"swaybg_command {swaybg_command}")
    if outputs is None:
        sway_lines.append(f"output HEADLESS-1 mode {phys_w}x{phys_h} scale {scale}")
    if extra_sway_conf:
        sway_lines.append(extra_sway_conf.strip())
    config.write_text("\n".join(sway_lines) + "\n")
    sway_env = dict(env, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1")
    if outputs is not None:
        sway_env["WLR_HEADLESS_OUTPUTS"] = str(len(outputs))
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
        if outputs is not None:
            def _sway_outputs():
                names = sorted(o["name"] for o in json.loads(run_cmd("swaymsg", "-r", "-t", "get_outputs", env=env)))
                return names if len(names) == len(outputs) else None

            out_names = wait_for(_sway_outputs, f"{len(outputs)} Sway headless outputs", timeout=10, interval=0.1, proc=proc)
            if any(not n.startswith("HEADLESS-") for n in out_names):
                raise RuntimeError(f"Refusing to mutate non-headless Sway outputs: {out_names}")
            for out_name, spec in zip(out_names, outputs):
                _, exp_w, exp_h = parse_output_mode(str(spec["mode"]))
                run_cmd(
                    "swaymsg",
                    f"output {out_name} mode {exp_w}x{exp_h} scale {spec.get('scale', 1)} pos {spec.get('x', 0)} {spec.get('y', 0)}",
                    env=env,
                )
    except BaseException:
        stop_proc_group(proc)
        raise
    return proc, log_path


def start_quickshell(
    root: Path,
    env: dict[str, str],
    log_path: Path,
    ipc_target: str | Sequence[str] | None = None,
    bus_file: Path | None = None,
    append_log: bool = False,
    timeout: float = 15,
) -> tuple[subprocess.Popen, str]:
    """Launch Quickshell under a private D-Bus session and return (wrapper_proc, qs_pid).

    Updates `env["DBUS_SESSION_BUS_ADDRESS"]` in place when `bus_file` is supplied
    (and removes any stale `DBUS_SESSION_BUS_ADDRESS` when `bus_file` is None).
    """
    launch_env = dict(env)
    launch_env.pop("DBUS_SESSION_BUS_ADDRESS", None)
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
            env=launch_env,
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
        targets = (ipc_target,) if isinstance(ipc_target, str) else tuple(ipc_target or ())
        if targets:
            wait_for(
                lambda: (
                    lambda out: all(f"target {t}" in out for t in targets)
                )(run_cmd("qs", "ipc", "--pid", str(pid), "show", env=env)),
                f"IPC target(s) {', '.join(targets)}",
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


def analyze_log(
    log_text: str,
    ignore_patterns: Sequence[str] = (),
    allow_pipewire: bool = False,
    strict_warnings: bool = False,
) -> LogAnalysis:
    """Separate known Qt version mismatch banners from unexpected QML/runtime diagnostics."""
    clean = strip_ansi(log_text)
    issues: list[str] = []
    qt_mismatches: list[str] = []
    for line in clean.splitlines():
        if QT_MISMATCH_RE.match(line):
            stripped = line.strip()
            if stripped not in qt_mismatches:
                qt_mismatches.append(stripped)
            continue
        if any(pat in line for pat in ignore_patterns):
            continue
        if allow_pipewire and "quickshell.service.pipewire" in line:
            continue
        is_pipewire = not allow_pipewire and "quickshell.service.pipewire" in line
        is_strict = strict_warnings and bool(re.search(r"\b(?:WARN|ERROR|CRITICAL|FATAL)\b", line))
        is_qml_or_error = (
            "WARN scene:" in line
            or "TypeError" in line
            or "ReferenceError" in line
            or "Failed to load" in line
            or "Unable to assign" in line
            or bool(re.search(r"\b[Bb]inding loop\b", line))
            or bool(re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line))
        )
        if is_pipewire or is_strict or is_qml_or_error:
            issues.append(line)
    return LogAnalysis(issues=tuple(issues), qt_mismatches=tuple(qt_mismatches))


def find_log_issues(
    log_text: str,
    ignore_patterns: Sequence[str] = (),
    allow_pipewire: bool = False,
    strict_warnings: bool = False,
) -> list[str]:
    """Return unexpected QML warnings or runtime errors from a Quickshell log."""
    return list(
        analyze_log(
            log_text,
            ignore_patterns=ignore_patterns,
            allow_pipewire=allow_pipewire,
            strict_warnings=strict_warnings,
        ).issues
    )


def format_qt_mismatch_note(analysis: LogAnalysis, source: str = "qs.log") -> str | None:
    """Format a separate notice for the known Qt version mismatch banner, or None if absent."""
    if not analysis.qt_mismatches:
        return None
    return f"NOTE ({source}): known Qt version mismatch (separated) — {analysis.qt_mismatches[0]}"


def assert_clean_log(
    log_path: Path,
    ignore_patterns: Sequence[str] = (),
    allow_pipewire: bool = False,
    strict_warnings: bool = False,
    report_qt_mismatch: bool = True,
) -> LogAnalysis:
    analysis = analyze_log(
        log_path.read_text(errors="replace"),
        ignore_patterns=ignore_patterns,
        allow_pipewire=allow_pipewire,
        strict_warnings=strict_warnings,
    )
    if report_qt_mismatch:
        note = format_qt_mismatch_note(analysis, source=log_path.name)
        if note:
            print(note)
    assert analysis.ok, f"Unexpected diagnostics in {log_path.name}:\n" + "\n".join(analysis.issues)
    return analysis
