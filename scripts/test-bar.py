#!/usr/bin/env python3
"""Exercise real bar geometry in an isolated Sway or Hyprland with fully simulated services.

Two explicit test categories (REV-07):
1. Deterministic sizing: controlled tray icon count, fixed clock/locale/GPU/RAM/updates/media,
   reproducible component deltas cross-checked against rendered pill widths, and exact 1-pixel
   compactLevel threshold verification (0 <-> 1 <-> 2) with tight boundary gap bounds.
2. Variable-environment resilience: no overlap, essential controls preserved, media text contained
   and elided cleanly across all regimes, spacing invariants, tray & metadata adaptation across
   1250..3440 px.

Zero real PipeWire, D-Bus system services, battery discharge, notifications, or VPN actions.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.wayland_input import stop_proc_group, unmount_portal_doc

ESSENTIAL_SLOTS = ("menu", "workspaces", "volume", "slider", "clockDate", "tray", "settings")
TRAY_ICON_STEP = 37  # Theme.bar.trayIconSize (32) + Theme.bar.traySpacing (5)
BAR_MARGIN_BOTH = 20  # 2 * Theme.bar.marginSide (10)
PILL_OVERHEAD = 12  # 2 * Theme.bar.pillBorder (1) + Theme.bar.spacing (10)
MEDIA_CASES = [
    ("Run The Jewels", "ooh la la (feat. long title)"),
    ("W" * 100, "long title " * 20),
    ("", "Title only"),
    ("Artist only", ""),
    ("日本語 🎵 café" * 10, "Été 👩🏽‍💻" * 30),
    ("Ren", "Hi Ren"),
    ("Deftones", "Around the Fur"),
]


def run(*args, **kwargs):
    return subprocess.check_output(
        args, text=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15, **kwargs
    ).strip()


def wait_for(predicate, description: str, timeout: float = 15, proc=None):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Process exited early (code {proc.returncode}) while waiting for {description}")
        try:
            value = predicate()
            if value:
                return value
        except (subprocess.SubprocessError, ValueError, AssertionError, KeyError, IndexError) as exc:
            last_err = exc
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}" + (f": {last_err}" if last_err else ""))


def slot_by_name(value: dict, name: str) -> dict:
    return next(s for s in value["slots"] if s["name"] == name)


def expected_level(value: dict) -> int:
    avail = value["availableWidth"]
    fixed = value["fixed"]
    if fixed[0] <= avail:
        return 0
    if fixed[1] <= avail:
        return 1
    return 2


def assert_bar_invariants(value: dict) -> dict:
    assert value["width"] > 0, value
    assert abs(value["availableWidth"] - max(0, value["width"] - BAR_MARGIN_BOTH)) <= 0.5, value
    gap = value["rightStart"] - value["leftEnd"]
    assert gap >= 9.99, value
    assert value["leftEnd"] > 0 and value["rightStart"] < value["width"], value

    # Essential controls must remain present and visible at every width.
    for name in ESSENTIAL_SLOTS:
        slot = slot_by_name(value, name)
        assert slot["wanted"] and slot["width"] > 0, (name, value)

    # Media pill snaps to the usual pill spacing when it would leave less than mediaSnapGap (50 px).
    mpris = slot_by_name(value, "mpris")
    if mpris["wanted"]:
        assert abs(gap - 10) < 1 or gap >= 50, value
        # Rendered media label inside its module (padding 10 px on each side): never over its neighbours.
        assert mpris["label"] + 20 <= mpris["width"] + 0.5, value

    # Bar.qml level selection must match its own fixed-width budget formula.
    want_level = expected_level(value)
    assert value["level"] == want_level, (want_level, value)

    clock = slot_by_name(value, "clockDate")
    if value["level"] == 0:
        assert clock["segments"] == 4, value
        for stat in ("cpu", "memory"):
            assert slot_by_name(value, stat)["wanted"], (stat, value)
    elif value["level"] == 1:
        assert clock["segments"] == 2, value
        for stat in ("cpu", "memory"):
            assert slot_by_name(value, stat)["wanted"], (stat, value)
    else:
        assert clock["segments"] == 2, value
        for stat in ("gpu", "cpu", "memory"):
            assert not slot_by_name(value, stat)["wanted"], (stat, value)

    return value


def check_media_text(value: dict, artist: str, title: str):
    media = slot_by_name(value, "mpris")
    # Whole text; else the whole artist and the title elided; else the artist alone (the title when there is no
    # artist), elided if needed: never an elided artist next to the title. Elided alone, at least
    # Theme.bar.mediaMinLetters (3) letters, else icons only (no bare « D… »).
    full = " - ".join(s for s in (artist, title) if s)
    main = artist or title
    text = media["text"]
    rest = text[len(artist) + 3:] if artist and title and text.startswith(artist + " - ") else None
    assert (
        text in ("", full, main)
        or (rest and rest.endswith("…") and title.startswith(rest[:-1]))
        or (text.endswith("…") and main.startswith(text[:-1]) and len(text[:-1].strip()) >= 3)
    ), value
    assert media["textWidth"] <= 600.5, value
    return media, full, rest


def check_mock_isolation() -> None:
    fixtures = REPO / "scripts/tests/bar"
    required = {
        "Audio.qml",
        "Battery.qml",
        "Bluez.qml",
        "Brightness.qml",
        "Charging.qml",
        "Disks.qml",
        "Gpu.qml",
        "Idle.qml",
        "Media.qml",
        "MultiroomHandoff.qml",
        "Network.qml",
        "NmVpn.qml",
        "OpenConnect.qml",
        "SystemStats.qml",
        "Tailscale.qml",
        "Updates.qml",
        "Vpn.qml",
        "ZeroTier.qml",
    }
    present = {p.name for p in fixtures.glob("*.qml")}
    missing = sorted(required - present)
    assert not missing, f"Missing isolated bar service mocks in {fixtures}: {missing}"
    for qml in sorted(fixtures.glob("*.qml")):
        text = qml.read_text()
        match = re.search(
            r"^\s*import\s+(Quickshell\.(?:Services\.(?:Pipewire|UPower|Mpris)|Bluetooth|Networking))\b",
            text,
            re.M,
        )
        assert not match, f"{qml.name} must not import live {match.group(1)}"


def prepare_shell(work: Path) -> Path:
    check_mock_isolation()
    root = work / "shell"
    shutil.copytree(
        REPO,
        root,
        ignore=shutil.ignore_patterns(".git", ".shots", ".agents", ".codex", ".aws", "__pycache__"),
    )
    fixtures = REPO / "scripts/tests/bar"
    for source in fixtures.glob("*.qml"):
        shutil.copy2(source, root / "services" / source.name)

    # Always exercise the portable default, independent of host overrides, wallpapers, idle inhibitors, and schedules.
    host_file = root / "hosts" / f"{Path('/proc/sys/kernel/hostname').read_text().strip()}.json"
    host_file.write_text(
        json.dumps(
            {
                "wallpaper": None,
                "idle": {"timeout": 0, "lockOnIdle": False, "lockBeforeSleep": False},
                "nightLight": {"schedule": False},
                "doNotDisturb": {"schedule": False},
            }
        )
        + "\n"
    )

    bar = root / "modules/bar/Bar.qml"
    bar_text = bar.read_text()
    bar_step1 = bar_text.replace("import Quickshell.Wayland", "import Quickshell.Wayland\nimport Quickshell.Io", 1)
    assert bar_step1 != bar_text, "Failed to inject Quickshell.Io import into Bar.qml"
    bar_step2 = bar_step1.replace("        // « Garder", (fixtures / "probe.qml.inc").read_text() + "        // « Garder", 1)
    assert bar_step2 != bar_step1, "Failed to inject geometry probe into Bar.qml"
    bar.write_text(bar_step2)

    tray = root / "modules/bar/Tray.qml"
    tray_text = tray.read_text()
    tray_updated = tray_text.replace(
        "        // Modules natifs,",
        """        Repeater {
            model: Media.extraIcons
            Item { width: Theme.bar.trayIconSize; height: width }
        }
        // Modules natifs,""",
        1,
    )
    assert tray_updated != tray_text, "Failed to inject extraIcons repeater into Tray.qml"
    tray.write_text(tray_updated)

    # Fix the clock date in the test copy so clockDate widths never drift across days or locales.
    clock = root / "modules/bar/Clock.qml"
    clock_text = clock.read_text()
    clock_updated = clock_text.replace(
        "    SystemClock {\n        id: clock\n        precision: SystemClock.Minutes\n    }",
        "    QtObject {\n        id: clock\n        property var date: new Date(2026, 0, 14, 14, 35, 0)\n    }",
        1,
    )
    assert clock_updated != clock_text, "Failed to inject deterministic clock into Clock.qml"
    clock.write_text(clock_updated)
    return root


def start_compositor(work: Path, runtime: Path, env: dict, kind: str):
    if kind == "hyprland":
        parent = dict(os.environ)
        parent_rt = parent.get("XDG_RUNTIME_DIR")
        parent_wl = parent.get("WAYLAND_DISPLAY")
        if not parent_rt or not parent_wl:
            raise RuntimeError("Hyprland nested bench requires parent XDG_RUNTIME_DIR and WAYLAND_DISPLAY")
        parent_sock = Path(parent_wl) if Path(parent_wl).is_absolute() else Path(parent_rt) / parent_wl
        if not parent_sock.is_socket():
            raise RuntimeError(f"Parent Wayland socket not found for nested Hyprland: {parent_sock}")

        config = work / "hyprland.lua"
        config.write_text(
            "hl.config({misc={disable_hyprland_logo=true,disable_splash_rendering=true,disable_autoreload=true},"
            "ecosystem={no_update_news=true,no_donation_nag=true},animations={enabled=false},cursor={no_warps=true}})\n"
        )
        parent_sig = parent.get("HYPRLAND_INSTANCE_SIGNATURE")
        nested = dict(env, AQ_BACKEND="wayland", WAYLAND_DISPLAY=str(parent_sock))
        with (work / "compositor.log").open("w") as comp_log:
            proc = subprocess.Popen(
                ["Hyprland", "-c", str(config)],
                env=nested,
                stdin=subprocess.DEVNULL,
                stdout=comp_log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            ipc_sock = wait_for(
                lambda: next((runtime / "hypr").glob("*/.socket.sock"), None),
                "Hyprland IPC socket",
                proc=proc,
            )
            wait_for(lambda: (ipc_sock.parent / ".socket2.sock").is_socket(), "Hyprland event socket2", proc=proc)
            wl_sock = wait_for(
                lambda: next((p for p in runtime.glob("wayland-*") if p.is_socket()), None),
                "Hyprland Wayland socket",
                proc=proc,
            )
            sig = ipc_sock.parent.name
            if parent_sig and sig == parent_sig:
                raise RuntimeError("Refusing to target parent Hyprland instance")
            env.update(HYPRLAND_INSTANCE_SIGNATURE=sig, WAYLAND_DISPLAY=wl_sock.name, QT_QPA_PLATFORM="wayland")
            if parent_sig:
                for _ in range(10):
                    wins = json.loads(run("hyprctl", "clients", "-j", env=parent))
                    moved = False
                    for win in wins:
                        if win["pid"] == proc.pid:
                            run(
                                "hyprctl",
                                "dispatch",
                                f'hl.dsp.window.move({{window="address:{win["address"]}",workspace="special:qs-bar-test",follow=false}})',
                                env=parent,
                            )
                            moved = True
                    if moved:
                        break
                    time.sleep(0.08)
            monitors = json.loads(run("hyprctl", "monitors", "-j", env=env))
            if any(not m["name"].startswith(("HEADLESS-", "WAYLAND-")) for m in monitors):
                raise RuntimeError(f"Refusing to mutate physical monitors: {monitors}")
            run("hyprctl", "output", "create", "headless", env=env)
            wait_for(
                lambda: any(m["name"] == "HEADLESS-1" for m in json.loads(run("hyprctl", "monitors", "-j", env=env))),
                "Hyprland HEADLESS-1 output",
                proc=proc,
            )
            run(
                "hyprctl",
                "eval",
                'hl.monitor({output="HEADLESS-1",mode="1920x1200@60",position="0x0",scale=1}); hl.monitor({output="WAYLAND-1",disabled=true})',
                env=env,
            )
            wait_for(
                lambda: (
                    lambda ms: len(ms) == 1
                    and ms[0]["name"] == "HEADLESS-1"
                    and ms[0]["width"] == 1920
                    and ms[0]["height"] == 1200
                )([m for m in json.loads(run("hyprctl", "monitors", "-j", env=env)) if not m.get("disabled")]),
                "Hyprland single active HEADLESS-1 1920x1200",
                proc=proc,
            )
        except BaseException:
            stop_proc_group(proc)
            raise

        def resize(width: int) -> None:
            run(
                "hyprctl",
                "eval",
                f'hl.monitor({{output="HEADLESS-1",mode="{width}x1200@60",position="0x0",scale=1}})',
                env=env,
            )

        return proc, resize

    config = work / "sway.conf"
    config.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode 1920x1200\n")
    with (work / "compositor.log").open("w") as comp_log:
        proc = subprocess.Popen(
            ["sway", "-c", str(config)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=comp_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        sock = runtime / f"sway-ipc.{os.getuid()}.{proc.pid}.sock"
        wait_for(sock.exists, "Sway IPC socket", proc=proc)
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
        run("swaymsg", "exec", f"echo $WAYLAND_DISPLAY > {shlex.quote(str(work / 'wayland'))}", env=env)
        wl_name = wait_for(
            lambda: (work / "wayland").exists() and (work / "wayland").read_text().strip(),
            "Sway Wayland display",
            proc=proc,
        )
        env.update(WAYLAND_DISPLAY=wl_name, QT_QPA_PLATFORM="wayland")
    except BaseException:
        stop_proc_group(proc)
        raise

    def resize(width: int) -> None:
        run("swaymsg", "output", "HEADLESS-1", "mode", f"{width}x1200", env=env)

    return proc, resize


def run_deterministic_tests(ipc, state, set_width) -> None:
    """Category 1: controlled tray, controlled data/labels, reproducible deltas, exact level thresholds."""
    # Startup regression check (2026-11-11): player already present at startup, room changed without track change.
    for updates in (999, 0, 999):
        ipc("updates", updates)
        assert_bar_invariants(state())

    # Establish deterministic baseline: 1 tray icon (notifications bell), GPU on, 999 updates, default media.
    ipc("hardware", "true", "true", "true")
    ipc("environment", "true", "false", "false", "false", "false")
    ipc("extras", 0)
    ipc("configure", "Run The Jewels", "ooh la la (feat. long title)", "true", 999)
    base = set_width(1920)
    assert base["level"] == 0, base
    f0, f1, f2 = base["fixed"]
    assert f0 > f1 > f2 > 0, base["fixed"]

    # Cross-check fixedWidth() deltas against actual rendered component widths (prevents circularity).
    gpu_w = slot_by_name(base, "gpu")["width"]
    cpu_w = slot_by_name(base, "cpu")["width"]
    mem_w = slot_by_name(base, "memory")["width"]
    upd_w = slot_by_name(base, "updates")["width"]
    clock_full_w = slot_by_name(base, "clockDate")["width"]
    assert gpu_w > 0 and cpu_w > 0 and mem_w > 0 and upd_w > 0, base
    assert abs((f1 - f2) - (gpu_w + cpu_w + mem_w + PILL_OVERHEAD)) <= 1.5, (f1 - f2, gpu_w, cpu_w, mem_w)

    # Controlled tray icon count: base (1 icon = 44 px), +extraIcons and +native tray buttons each add exact 37 px.
    base_tray_w = slot_by_name(base, "tray")["width"]
    assert base_tray_w == 44, f"Expected 1-icon tray width 44 px, got {base_tray_w}"
    for n in (1, 2, 3):
        ipc("extras", n)
        cur = state()
        assert slot_by_name(cur, "tray")["width"] == base_tray_w + n * TRAY_ICON_STEP, (n, cur)
        for i in range(3):
            assert abs((cur["fixed"][i] - base["fixed"][i]) - n * TRAY_ICON_STEP) <= 0.5, (n, i, cur["fixed"], base["fixed"])
    ipc("extras", 0)
    assert slot_by_name(state(), "tray")["width"] == base_tray_w

    # Native tray buttons (Bluetooth, Network, VPN, Disks): each toggles exactly +37 px deterministically.
    native_steps = [
        ("true", "false", "false", "false"),
        ("true", "true", "false", "false"),
        ("true", "true", "true", "false"),
        ("true", "true", "true", "true"),
    ]
    for count, flags in enumerate(native_steps, start=1):
        ipc("environment", "true", *flags)
        cur = state()
        assert slot_by_name(cur, "tray")["width"] == base_tray_w + count * TRAY_ICON_STEP, (count, flags, cur)
        for i in range(3):
            assert abs((cur["fixed"][i] - base["fixed"][i]) - count * TRAY_ICON_STEP) <= 0.5, (count, i, cur["fixed"], base["fixed"])
    ipc("environment", "true", "false", "false", "false", "false")

    # Controlled GPU & Updates deltas cross-checked against actual rendered widths.
    ipc("environment", "false", "false", "false", "false", "false")
    no_gpu = state()
    assert not slot_by_name(no_gpu, "gpu")["wanted"], no_gpu
    assert abs((base["fixed"][0] - no_gpu["fixed"][0]) - gpu_w) <= 1.0, (base["fixed"], no_gpu["fixed"], gpu_w)
    assert abs((base["fixed"][1] - no_gpu["fixed"][1]) - gpu_w) <= 1.0, (base["fixed"], no_gpu["fixed"], gpu_w)
    assert abs(base["fixed"][2] - no_gpu["fixed"][2]) <= 0.5, (base["fixed"], no_gpu["fixed"])
    ipc("environment", "true", "false", "false", "false", "false")

    ipc("updates", 0)
    no_upd = state()
    assert not slot_by_name(no_upd, "updates")["wanted"], no_upd
    upd_delta = base["fixed"][0] - no_upd["fixed"][0]
    assert abs(upd_delta - (upd_w + PILL_OVERHEAD)) <= 1.5, (upd_delta, upd_w)
    assert abs((base["fixed"][1] - no_upd["fixed"][1]) - upd_delta) <= 0.5, (base["fixed"], no_upd["fixed"])
    assert abs((base["fixed"][2] - no_upd["fixed"][2]) - upd_delta) <= 0.5, (base["fixed"], no_upd["fixed"])
    ipc("updates", 999)

    # Explicit 1-pixel compactLevel threshold verification across two deterministic tray profiles (1 icon vs 4 icons),
    # cross-checking rendered inter-side gap at t0/t1 to prove fixedWidth() neither under- nor over-budgets.
    profile_thresholds = {}
    for label, flags in [
        ("1-icon-tray", ("false", "false", "false", "false")),
        ("4-icon-tray", ("true", "true", "true", "false")),
    ]:
        ipc("environment", "true", *flags)
        ipc("extras", 0)
        ref = set_width(2200)
        assert ref["level"] == 0, (label, ref)
        t0 = math.ceil(ref["fixed"][0] + BAR_MARGIN_BOTH)
        t1 = math.ceil(ref["fixed"][1] + BAR_MARGIN_BOTH)
        t2_floor = math.ceil(ref["fixed"][2] + BAR_MARGIN_BOTH)
        profile_thresholds[label] = (t0, t1)
        assert t0 > t1 + 20, (label, t0, t1)

        # Downward crossings: 0 -> 1 at t0 - 1, 1 -> 2 at t1 - 1
        assert set_width(t0 + 20)["level"] == 0
        at_t0 = set_width(t0)
        assert at_t0["level"] == 0 and 9.99 <= at_t0["rightStart"] - at_t0["leftEnd"] <= 14.0, (label, at_t0)
        at_t0_minus = set_width(t0 - 1)
        assert at_t0_minus["level"] == 1, (label, at_t0_minus)
        if label == "1-icon-tray":
            clock_compact_w = slot_by_name(at_t0_minus, "clockDate")["width"]
            assert abs((f0 - f1) - (clock_full_w - clock_compact_w)) <= 1.0, (f0 - f1, clock_full_w, clock_compact_w)
        at_t1 = set_width(t1)
        assert at_t1["level"] == 1 and 9.99 <= at_t1["rightStart"] - at_t1["leftEnd"] <= 14.0, (label, at_t1)
        assert set_width(t1 - 1)["level"] == 2
        lvl2_w = min(t1 - 1, max(t2_floor, t1 - 40))
        assert set_width(lvl2_w)["level"] == 2

        # Upward crossings: symmetric recovery with zero hysteresis
        assert set_width(t1)["level"] == 1
        assert set_width(t0)["level"] == 0

    t0_1, t1_1 = profile_thresholds["1-icon-tray"]
    t0_4, t1_4 = profile_thresholds["4-icon-tray"]
    assert abs((t0_4 - t0_1) - 3 * TRAY_ICON_STEP) <= 1, profile_thresholds
    assert abs((t1_4 - t1_1) - 3 * TRAY_ICON_STEP) <= 1, profile_thresholds

    # Tray growth at fixed width drives level transitions cleanly (0 -> 1 -> 2) without overlap.
    ipc("environment", "true", "false", "false", "false", "false")
    ipc("extras", 0)
    fixed_w = t0_1 + 10
    assert set_width(fixed_w)["level"] == 0
    seen_levels = {0}
    for n in range(1, 9):
        ipc("extras", n)
        seen_levels.add(state()["level"])
        if seen_levels == {0, 1, 2}:
            break
    assert seen_levels == {0, 1, 2}, f"Tray growth at width {fixed_w} did not traverse levels 0->1->2: {seen_levels}"
    ipc("extras", 0)
    assert state()["level"] == 0

    print(
        f"PASS deterministic sizing: controlled tray (+{TRAY_ICON_STEP} px/icon), fixed clock/GPU/RAM/updates deltas "
        f"cross-checked vs rendered widths, exact 1 px compactLevel thresholds 1-icon=({t0_1},{t1_1}) 4-icon=({t0_4},{t1_4}) "
        "with tight boundary gaps, tray-driven 0->1->2 transitions"
    )


def run_resilience_tests(ipc, state, set_width, env, shots: Path | None, kind: str) -> None:
    """Category 2: variable-environment resilience across 1250..3440 px, media metadata, and tray changes."""
    # Vary environment across two distinct realistic profiles:
    # - laptop (1 tray icon, no GPU): physically fits down to 1250 px on both Sway and Hyprland.
    # - desktop (4 tray icons, GPU): tested from its minimum feasible width up to 3440 px.
    profiles = [
        ("laptop-1tray-nogpu", ("false", "false", "false", "false", "false")),
        ("desktop-4tray-gpu", ("true", "true", "true", "true", "false")),
    ]
    captured_widths = set()
    saw_ren_full = False

    for profile_name, flags in profiles:
        ipc("hardware", "true", "true", flags[0])
        ipc("environment", *flags)
        ipc("extras", 0)
        ipc("configure", "Run The Jewels", "ooh la la (feat. long title)", "true", 999)
        ref = set_width(1920)
        min_fit = math.ceil(ref["fixed"][2] + BAR_MARGIN_BOTH)
        if profile_name == "desktop-4tray-gpu":
            narrow = max(1280, min_fit)
            widths = (narrow, 1480, 1600, 1920, 3440, narrow, 1920)
        else:
            assert min_fit <= 1250, f"Laptop profile must fit at 1250 px, got min_fit={min_fit}"
            widths = (1250, 1280, 1480, 1920)
        for width in widths:
            set_width(width)
            for artist, title in MEDIA_CASES:
                for paused, updates in [("true", 999), ("false", 0)]:
                    ipc("configure", artist, title, paused, updates)
                    value = state()
                    media, full, rest = check_media_text(value, artist, title)
                    # The title fills the room left by the artist when room comfortably exceeds artist + separator + ellipsis.
                    if value["extra"] >= 220 and artist == "Deftones" and media["text"] != full:
                        assert rest, value
                    # No room for text: player icon only, plus the pause icon when paused.
                    if not media["text"]:
                        assert media["segments"] == (2 if paused == "true" else 1), value
                    # A short artist and title that fit comfortably in the remaining room are never elided.
                    if value["extra"] >= 200 and artist == "Ren":
                        assert media["text"] == "Ren - Hi Ren", value
                        saw_ren_full = True
                    # Near the cap: the elided artist may lose up to one glyph ('W' ≈ 26 px).
                    if width == 3440 and artist.startswith("W"):
                        assert media["text"] and media["textWidth"] > 550, value
            if shots is not None and profile_name == "desktop-4tray-gpu" and width not in captured_widths:
                shots.mkdir(parents=True, exist_ok=True)
                run("grim", "-g", f"0,0 {width}x65", str(shots / f"bar-{kind}-{width}.png"), env=env)
                captured_widths.add(width)

    assert saw_ren_full, "Ren unelided short-title check never fired"

    # Tight room sweep: cover literal 1250..1350 px (laptop 1-tray) AND an anchored sweep from the physical
    # level-2 floor to guarantee all 4 elision regimes (icons-only, elided artist, whole artist + elided title, full text).
    ipc("hardware", "true", "true", "true")
    ipc("environment", "true", "false", "false", "false", "false")
    ipc("extras", 0)
    ipc("configure", "Deftones", "Around the Fur", "false", 999)
    for width in range(1250, 1351, 5):
        value = set_width(width)
        check_media_text(value, "Deftones", "Around the Fur")

    sweep_ref = set_width(1920)
    sweep_floor = math.ceil(sweep_ref["fixed"][2] + BAR_MARGIN_BOTH)
    sweep_widths = (
        list(range(sweep_floor, sweep_floor + 146, 5))
        + list(range(sweep_floor + 160, sweep_floor + 321, 20))
        + [2200]
    )
    saw_icons_only = False
    saw_elided_artist = False
    saw_elided_title = False
    saw_full_text = False
    for width in sweep_widths:
        value = set_width(width)
        media, full, rest = check_media_text(value, "Deftones", "Around the Fur")
        text = media["text"]
        if text == "":
            saw_icons_only = True
        elif text.endswith("…") and " - " not in text:
            saw_elided_artist = True
        elif rest and rest.endswith("…"):
            saw_elided_title = True
        elif text == full:
            saw_full_text = True
    assert saw_icons_only and saw_elided_artist and saw_elided_title and saw_full_text, (
        f"Tight-room sweep from {sweep_floor} px did not exercise all 4 regimes: "
        f"icons_only={saw_icons_only}, elided_artist={saw_elided_artist}, "
        f"elided_title={saw_elided_title}, full_text={saw_full_text}"
    )

    # Dynamic tray growth and native tray mutations at narrow (within physical budget) and wide widths.
    ipc("environment", "true", "false", "false", "false", "false")
    ipc("extras", 0)
    ref_narrow = set_width(1920)
    narrow_fit = max(1280, math.ceil(ref_narrow["fixed"][2] + BAR_MARGIN_BOTH + 3 * TRAY_ICON_STEP))
    set_width(narrow_fit)
    for extra in (1, 2, 3, 0):
        ipc("extras", extra)
        state()
    for flags in [
        ("true", "true", "true", "true", "false"),
        ("false", "false", "false", "false", "false"),
    ]:
        ipc("environment", *flags)
        state()

    set_width(1920)
    for flags in [
        ("true", "true", "true", "true", "true"),
        ("true", "true", "false", "true", "false"),
    ]:
        ipc("environment", *flags)
        for extra in (1, 3, 5, 0):
            ipc("extras", extra)
            state()

    # Hardware & media absence: optional modules hide while essential controls remain intact.
    ipc("absent")
    value = state()
    assert all(not slot_by_name(value, name)["wanted"] for name in ("mpris", "battery", "backlight", "gpu", "updates")), value
    print(
        f"PASS variable resilience ({kind}): 1250..3440 px, 2 env profiles, 150+ metadata/pause/update/resize cases, "
        f"tight-room 5 px sweep (all 4 elision regimes from {sweep_floor} px), tray/native mutations, hardware & media absence"
    )


def assert_clean_log(log_path: Path) -> None:
    log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text(errors="replace"))
    bad = [
        line
        for line in log.splitlines()
        if (
            "WARN scene:" in line
            or "Unable to assign" in line
            or "TypeError" in line
            or "ReferenceError" in line
            or "Failed to load" in line
            or "quickshell.service.pipewire" in line
            or re.search(r"\b[Bb]inding loop\b", line)
            or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
        )
    ]
    assert not bad, "Unexpected QML/PipeWire diagnostics in qs.log:\n" + "\n".join(bad)


def test(work: Path, compositor: str = "sway", mode: str = "all", shots: Path | None = None) -> None:
    root = prepare_shell(work)
    runtime = work / "r"
    runtime.mkdir(mode=0o700)
    (work / "home").mkdir()
    bindir = work / "bin"
    bindir.mkdir()
    for name in (
        "nordvpn",
        "tailscale",
        "zerotier-cli",
        "openconnect",
        "nmcli",
        "systemctl",
        "systemd-inhibit",
        "gdbus",
        "brightnessctl",
        "notify-send",
        "nvidia-smi",
        "udisksctl",
        "gammastep",
        "hyprsunset",
    ):
        target = bindir / name
        target.write_text("#!/bin/sh\nexit 1\n")
        target.chmod(0o755)

    env = dict(
        os.environ,
        HOME=str(work / "home"),
        XDG_RUNTIME_DIR=str(runtime),
        XDG_CONFIG_HOME=str(work / "config"),
        XDG_DATA_HOME=str(work / "data"),
        XDG_STATE_HOME=str(work / "state"),
        XDG_CACHE_HOME=str(work / "cache"),
        WLR_BACKENDS="headless",
        WLR_RENDERER="pixman",
        WLR_LIBINPUT_NO_DEVICES="1",
        QS_TEST="1",
        NO_COLOR="1",
        NO_AT_BRIDGE="1",
        LC_ALL="C.UTF-8",
        LANG="C.UTF-8",
        TZ="UTC",
        GIO_USE_VFS="local",
        GVFS_DISABLE_FUSE="1",
        PATH=str(bindir) + ":" + os.environ["PATH"],
    )
    for key in (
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
        "PIPEWIRE_REMOTE",
        "PIPEWIRE_RUNTIME_DIR",
        "PULSE_SERVER",
        "LANGUAGE",
        "QS_IDLE_SOCKET",
        "QS_LOCK_STATE",
        "QS_REMINDERS_SOCKET",
        "QS_DESKTOP_HOME",
        "QS_GREETER_DIR",
        "QS_HANDOFF_TEST",
        "QS_AGENT_USAGE_SCRIPT",
        "QS_SLEEP_ROOT",
        "QS_SYSFS_ROOT",
    ):
        env.pop(key, None)

    comp_proc = None
    shell = None
    try:
        comp_proc, resize = start_compositor(work, runtime, env, compositor)
        with (work / "qs.log").open("w") as qs_log:
            shell = subprocess.Popen(
                ["dbus-run-session", "--", "qs", "-p", str(root)],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=qs_log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        pid = wait_for(lambda: run("pgrep", "-P", str(shell.pid), "-x", "qs"), "qs child pid", proc=shell)
        assert pid.isdigit(), f"Unexpected qs pid: {pid!r}"
        wait_for(lambda: "target geometry" in run("qs", "ipc", "--pid", pid, "show", env=env), "geometry IPC", proc=shell)

        def ipc(method, *args):
            return run("qs", "ipc", "--pid", pid, "call", "geometry", method, *map(str, args), env=env)

        def raw_state() -> dict:
            return json.loads(ipc("state"))

        # Wait until bar layout and initial slots are materialized at 1920 px.
        wait_for(
            lambda: (
                lambda v: v
                if v["width"] == 1920
                and len(v["slots"]) >= 14
                and all(s["width"] > 0 for s in v["slots"] if s["name"] in ESSENTIAL_SLOTS)
                else None
            )(raw_state()),
            "initial bar layout at 1920 px",
            proc=shell,
        )

        def state() -> dict:
            time.sleep(0.08)
            return assert_bar_invariants(raw_state())

        def set_width(width: int) -> dict:
            resize(width)
            wait_for(lambda: raw_state()["width"] == width, f"bar width {width}", proc=shell)
            return state()

        if mode in ("all", "deterministic"):
            run_deterministic_tests(ipc, state, set_width)
        if mode in ("all", "resilience"):
            run_resilience_tests(ipc, state, set_width, env, shots, compositor)

        assert_clean_log(work / "qs.log")
        print(f"PASS bar ({compositor}, mode={mode}): zero PipeWire errors, zero QML warnings")
    finally:
        for step in (
            lambda: stop_proc_group(shell),
            lambda: stop_proc_group(comp_proc),
            lambda: unmount_portal_doc(runtime),
        ):
            try:
                step()
            except BaseException:
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compositor", choices=["sway", "hyprland"], default="sway")
    parser.add_argument("--mode", choices=["all", "deterministic", "resilience"], default="all")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="qsb-", dir="/tmp") as temporary:
        try:
            test(Path(temporary), compositor=args.compositor, mode=args.mode, shots=args.shots)
        except Exception:
            for name in ("compositor.log", "qs.log"):
                path = Path(temporary) / name
                if path.exists():
                    print(f"=== {name} ===")
                    print(path.read_text(errors="replace")[-15000:])
            raise
