"""Shared helpers for isolated Wayland virtual keyboard/pointer test benches."""
import importlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[2]
WAYLAND_XML = "/usr/share/wayland/wayland.xml"
VIRTUAL_KEYBOARD_XML = REPO / "scripts/tests/charging/virtual-keyboard-unstable-v1.xml"
VIRTUAL_POINTER_XML = REPO / "scripts/tests/overview/wlr-virtual-pointer-unstable-v1.xml"


def compile_keymap(timeout: float = 15) -> bytes:
    """Compile the default XKB keymap with explicit /dev/null stdin.

    xkbcli compile-keymap interprets an inherited empty pipe as an XKB file and exits 1;
    redirecting stdin to DEVNULL makes it compile the default RMLVO consistently in both
    interactive terminals and non-interactive automated runners.
    """
    result = subprocess.run(
        ["xkbcli", "compile-keymap"],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    keymap = result.stdout.strip()
    if not keymap:
        raise RuntimeError("xkbcli compile-keymap returned an empty keymap")
    return keymap + b"\0"


def disconnect_display(display) -> None:
    """Safely disconnect a pywayland Display, releasing child proxies before wl_display."""
    if display is None:
        return
    try:
        display.disconnect()
    except Exception:
        try:
            for obj in list(getattr(display, "_children", ())):
                if not getattr(obj, "destroyed", True):
                    try:
                        obj._destroy()
                    except Exception:
                        pass
            if getattr(display, "_ptr", None):
                from pywayland import ffi

                ffi.release(display._ptr)
                display._ptr = None
        except Exception:
            pass


def unmount_portal_doc(runtime: Path | None) -> None:
    """Unmount a stale xdg-document-portal FUSE mount ($XDG_RUNTIME_DIR/doc) if present."""
    if runtime is None:
        return
    try:
        entries = os.listdir(runtime)
    except OSError:
        return
    if "doc" not in entries:
        return
    doc = str(runtime / "doc")
    try:
        res = subprocess.run(
            ["fusermount3", "-u", doc],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        if res.returncode != 0:
            subprocess.run(
                ["fusermount3", "-uz", doc],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
    except (OSError, subprocess.SubprocessError):
        pass


def stop_proc_group(proc, timeout: float = 5) -> None:
    """Terminate a process group cleanly, escalating to SIGKILL if needed."""
    if proc is None:
        return
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass


def _load_protocol_classes(work: Path, with_pointer: bool):
    wanted = ["protocols.wayland", "protocols.virtual_keyboard_unstable_v1"]
    if with_pointer:
        wanted.append("protocols.wlr_virtual_pointer_unstable_v1")

    try:
        mods = [importlib.import_module(name) for name in wanted]
    except ModuleNotFoundError:
        protocols = work / "protocols"
        protocols.mkdir(parents=True, exist_ok=True)
        xml_files = [str(VIRTUAL_KEYBOARD_XML), str(VIRTUAL_POINTER_XML)]
        subprocess.run(
            [sys.executable, "-m", "pywayland.scanner", "-i", WAYLAND_XML, *xml_files, "-o", str(protocols)],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
        )
        for name in list(sys.modules):
            if name == "protocols" or name.startswith("protocols."):
                del sys.modules[name]
        work_str = str(work)
        if work_str in sys.path:
            sys.path.remove(work_str)
        sys.path.insert(0, work_str)
        importlib.invalidate_caches()
        mods = [importlib.import_module(name) for name in wanted]

    wl_seat_cls = mods[0].WlSeat
    kbd_mgr_cls = mods[1].ZwpVirtualKeyboardManagerV1
    ptr_mgr_cls = mods[2].ZwlrVirtualPointerManagerV1 if with_pointer else None
    return wl_seat_cls, kbd_mgr_cls, ptr_mgr_cls


def attach_virtual_devices(
    work: Path,
    socket_path: Path,
    *,
    with_pointer: bool = False,
    keymap: bytes | None = None,
):
    """Attach a virtual Wayland keyboard (and optional pointer) with cleanup on all error paths.

    Always compiles the XKB keymap before opening any Wayland Display connection.
    """
    if keymap is None:
        keymap = compile_keymap()

    wl_seat_cls, kbd_mgr_cls, ptr_mgr_cls = _load_protocol_classes(work, with_pointer)

    from pywayland.client import Display

    display = Display(str(socket_path))
    try:
        display.connect()
        objects = {}

        def global_added(reg, name, interface, version):
            if interface == wl_seat_cls.name:
                objects["seat"] = reg.bind(name, wl_seat_cls, min(version, 7))
            elif interface == kbd_mgr_cls.name:
                objects["kbd_mgr"] = reg.bind(name, kbd_mgr_cls, 1)
            elif ptr_mgr_cls is not None and interface == ptr_mgr_cls.name:
                objects["ptr_mgr"] = reg.bind(name, ptr_mgr_cls, 1)

        registry = display.get_registry()
        registry.dispatcher["global"] = global_added
        if display.roundtrip() < 0:
            raise RuntimeError("Wayland roundtrip failed while reading globals")

        required = ("seat", "kbd_mgr") + (("ptr_mgr",) if with_pointer else ())
        missing = [name for name in required if name not in objects]
        if missing:
            raise RuntimeError(f"Missing Wayland globals for virtual input: {', '.join(missing)}")

        keyboard = objects["kbd_mgr"].create_virtual_keyboard(objects["seat"])
        pointer = objects["ptr_mgr"].create_virtual_pointer(objects["seat"]) if with_pointer else None

        with tempfile.TemporaryFile() as mapping:
            mapping.write(keymap)
            mapping.flush()
            keyboard.keymap(1, mapping.fileno(), len(keymap))
            if display.roundtrip() < 0:
                raise RuntimeError("Wayland roundtrip failed after uploading keymap")
    except BaseException:
        disconnect_display(display)
        raise

    return (display, keyboard, pointer) if with_pointer else (display, keyboard)
