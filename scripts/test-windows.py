#!/usr/bin/env python3
"""Mode fenêtres du lanceur (Alt+Tab) sur banc isolé : copie du dépôt, Sway headless (3 écrans du bureau de référence) ou
Hyprland imbriqué (2 écrans ; une fenêtre s'ouvre le temps du test, rangée dans un espace spécial caché).
Fenêtres GTK factices, clavier et pointeur virtuels ; contrôle du focus, de l'espace affiché et du pointeur au centre.
Usage : scripts/test-windows.py [sway|hyprland]
Dépendances : sway ou hyprland, quickshell, dbus, python-pywayland, python-gobject + gtk3, xkbcommon (`xkbcli`)."""
import importlib, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "scripts/tests"
kind = sys.argv[1] if len(sys.argv) > 1 else "sway"
work = Path(tempfile.mkdtemp(prefix="qs-windows-"))
copy = work / "shell"
shutil.copytree(REPO, copy, ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__"))
# Dossier d'exécution court : Hyprland refuse un chemin de socket de plus de 108 caractères.
runtime = Path(tempfile.mkdtemp(prefix="q", dir=os.environ["XDG_RUNTIME_DIR"]))


def run(*a, **k):
    return subprocess.run(a, check=True, capture_output=True, text=True, **k).stdout.strip()


def until(check, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            value = check()
            if value:
                return value
        except Exception:
            pass
        time.sleep(.1)
    raise TimeoutError(getattr(check, "__name__", "attente"))


results = []
def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" — {detail}"), flush=True)


env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), QS_TEST="1", GIO_USE_VFS="local", GVFS_DISABLE_FUSE="1",
           XDG_STATE_HOME=str(work / "state"), XDG_CACHE_HOME=str(work / "cache"), GDK_BACKEND="wayland")
for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "QS_IDLE_SOCKET", "QS_LOCK_STATE"):
    env.pop(k, None)
session = shell = display = None
try:
    if kind == "sway":
        (work / "sway.conf").write_text("xwayland disable\nswaybg_command -\n")
        session = subprocess.Popen(["sway", "-c", str(work / "sway.conf")], stdout=(work / "session.log").open("w"),
                                   env=dict(env, WLR_BACKENDS="headless", WLR_HEADLESS_OUTPUTS="3", WLR_RENDERER="pixman",
                                            WLR_LIBINPUT_NO_DEVICES="1"), stderr=subprocess.STDOUT, start_new_session=True)
        sock = runtime / f"sway-ipc.{os.getuid()}.{session.pid}.sock"
        until(sock.exists)
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))   # les deux : Quickshell.I3 lit I3SOCK d'abord
        c = lambda *a: run("swaymsg", *a, env=env)
        c("exec", f"echo $WAYLAND_DISPLAY > {work}/wayland")
        env["WAYLAND_DISPLAY"] = until(lambda: (work / "wayland").read_text().strip())
        outs = sorted(o["name"] for o in json.loads(c("-r", "-t", "get_outputs")))
        for name, mode, scale, pos in zip(outs, ["3840x2160", "3440x1440", "3840x2160"], [1.5, 1, 1.5], ["0 0", "2560 0", "6000 0"]):
            c(f"output {name} mode {mode} scale {scale} pos {pos}")
        workspaces = (1, 4, 7)
    else:
        (work / "hyprland.lua").write_text("hl.config({misc={disable_hyprland_logo=true,disable_splash_rendering=true,"
            "disable_autoreload=true},ecosystem={no_update_news=true,no_donation_nag=true},animations={enabled=false},"
            "cursor={no_warps=true}})\n")   # no_warps : comme la vraie config
        parent = dict(os.environ)
        session = subprocess.Popen(["Hyprland", "-c", str(work / "hyprland.lua")], stdout=(work / "session.log").open("w"),
                                   env=dict(env, AQ_BACKEND="wayland", WAYLAND_DISPLAY=str(Path(parent["XDG_RUNTIME_DIR"]) / parent["WAYLAND_DISPLAY"])),
                                   stderr=subprocess.STDOUT, start_new_session=True)
        signature = until(lambda: list((runtime / "hypr").glob("*/.socket.sock")))[0].parent.name
        env.update(HYPRLAND_INSTANCE_SIGNATURE=signature, WAYLAND_DISPLAY=until(lambda: [p for p in runtime.glob("wayland-*") if p.is_socket()])[0].name)
        time.sleep(1)
        for w in json.loads(run("hyprctl", "clients", "-j", env=parent)):
            if w["pid"] == session.pid:
                run("hyprctl", "dispatch", f'hl.dsp.window.move({{window="address:{w["address"]}",workspace="special:qs-windows-test",follow=false}})', env=parent)
        c = lambda *a: run("hyprctl", *a, env=env)
        c("output", "create", "headless"); c("output", "create", "headless"); time.sleep(.5)
        outs = sorted(m["name"] for m in json.loads(c("monitors", "-j")) if m["name"].startswith("HEADLESS"))
        c("eval", "; ".join(f'hl.monitor({{output="{n}",mode="1920x1080@60",position="{1920 * i}x0",scale=1}})' for i, n in enumerate(outs))
          + '; hl.monitor({output="WAYLAND-1",disabled=true})')
        time.sleep(.5)
        workspaces = (1, 4, 6)
    env["QT_QPA_PLATFORM"] = "wayland"

    # Clavier et pointeur virtuels (focus clavier réel de la surface Overlay ; mouvements du pointeur).
    from pywayland.client import Display
    protocols = work / "protocols"
    protocols.mkdir()
    run(sys.executable, "-m", "pywayland.scanner", "-i", "/usr/share/wayland/wayland.xml",
        str(TESTS / "charging/virtual-keyboard-unstable-v1.xml"), str(TESTS / "windows/wlr-virtual-pointer-unstable-v1.xml"),
        "-o", str(protocols))
    sys.path.insert(0, str(work))
    WlSeat = importlib.import_module("protocols.wayland").WlSeat
    KeyboardManager = importlib.import_module("protocols.virtual_keyboard_unstable_v1").ZwpVirtualKeyboardManagerV1
    PointerManager = importlib.import_module("protocols.wlr_virtual_pointer_unstable_v1").ZwlrVirtualPointerManagerV1
    display = Display(str(runtime / env["WAYLAND_DISPLAY"]))
    display.connect()
    found = {}
    def added(registry, name, interface, version):
        for wanted, v in ((WlSeat, 7), (KeyboardManager, 1), (PointerManager, 1)):
            if interface == wanted.name:
                found[wanted] = registry.bind(name, wanted, min(version, v))
    registry = display.get_registry()
    registry.dispatcher["global"] = added
    display.roundtrip()
    keyboard = found[KeyboardManager].create_virtual_keyboard(found[WlSeat])
    pointer = found[PointerManager].create_virtual_pointer(found[WlSeat])
    keymap = run("xkbcli", "compile-keymap").encode() + b"\0"
    with tempfile.TemporaryFile() as f:
        f.write(keymap); f.flush()
        keyboard.keymap(1, f.fileno(), len(keymap))
        display.roundtrip()
    codes = {"esc": 1, "tab": 15, "enter": 28, " ": 57}
    for i, ch in enumerate("1234567890"):
        codes[ch] = 2 + i
    for row, start in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)):
        for i, ch in enumerate(row):
            codes[ch] = start + i
    t0 = time.time()
    ms = lambda: int((time.time() - t0) * 1000)
    def key(name):
        keyboard.key(ms(), codes[name], 1); keyboard.key(ms(), codes[name], 0)
        display.roundtrip(); time.sleep(.05)
    def move(dx):
        pointer.motion(ms(), dx, 0); pointer.frame(); display.roundtrip(); time.sleep(.3)

    shell = subprocess.Popen(["dbus-run-session", "--", "qs", "-p", str(copy)], env=env, stdout=(work / "qs.log").open("w"),
                             stderr=subprocess.STDOUT, start_new_session=True)
    pid = until(lambda: run("pgrep", "-P", str(shell.pid), "-x", "qs"))
    ipc = lambda *a: run("qs", "ipc", "--pid", pid, "call", *a, env=env)
    until(lambda: set(json.loads(ipc("outputs", "blocks"))) == set(outs), 20)   # garde-fou : l'instance voit le banc
    time.sleep(1.5)

    # Fenêtres GTK factices : deux sur le premier espace, une sur le deuxième, deux côte à côte sur le troisième.
    def focus_workspace(n):
        c(f"workspace number {n}") if kind == "sway" else c("dispatch", f"hl.dsp.focus({{ workspace = {n} }})")
        time.sleep(.3)
    def windows():
        if kind != "sway":
            return [{"title": w["title"], "rect": (*w["at"], *w["size"]), "focused": w["focusHistoryID"] == 0}
                    for w in json.loads(c("clients", "-j"))]
        found, stack = [], [json.loads(c("-r", "-t", "get_tree"))]
        while stack:
            node = stack.pop()
            if node.get("shell"):
                r = node["rect"]
                found.append({"title": node["name"], "rect": (r["x"], r["y"], r["width"], r["height"]), "focused": node["focused"]})
            stack += node.get("nodes", []) + node.get("floating_nodes", [])
        return found
    def active():
        return next((w["title"] for w in windows() if w["focused"]), None)
    def active_workspace():
        if kind == "sway":
            return next(w["num"] for w in json.loads(c("-r", "-t", "get_workspaces")) if w["focused"])
        return json.loads(c("activeworkspace", "-j"))["id"]
    def rect(title):
        return next(w["rect"] for w in windows() if w["title"] == title)
    first, second, third = workspaces
    for n, title in [(first, "Terminal alpha"), (first, "Notes beta"), (second, "Outlook Inbox"),
                     (third, "Left pane"), (third, "Windows 11 on QEMU")]:
        focus_workspace(n)
        subprocess.Popen([sys.executable, "-I", str(TESTS / "windows/win.py"), title, title.split()[0].lower()], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        until(lambda: any(w["title"] == title for w in windows()))
    focus_workspace(first)

    # Recherche, Entrée : focus, espace affiché, pointeur au centre.
    ipc("launcher", "windows"); time.sleep(.8)
    for ch in "windows 11":
        key(ch)
    time.sleep(.3)
    key("enter"); time.sleep(.8)
    check("Entrée : focus sur la fenêtre cherchée", active() == "Windows 11 on QEMU", active())
    check(f"Entrée : espace {third} affiché", active_workspace() == third, active_workspace())
    x, y, w, h = rect("Windows 11 on QEMU")
    if kind == "sway":
        # Pas de position du pointeur dans l'IPC de Sway : un recul de (largeur/2 - 8) px reste dans la fenêtre, 16 px de plus
        # passent sur la voisine de gauche (focus_follows_mouse) → pointeur au centre à 8 px près.
        def centred():
            move(-(w // 2 - 8))
            inside = active() == "Windows 11 on QEMU"
            move(-16)
            return inside and active() == "Left pane"
        check("pointeur au centre de la fenêtre", centred())
        move(-2000)
        c('mouse_warping none; [title="^Windows 11"] focus; mouse_warping output'); time.sleep(.3)
        check("(contre-épreuve) focus sans warp : mesure négative", not centred())
    else:
        pos = json.loads(c("cursorpos", "-j"))
        check("pointeur au centre de la fenêtre", abs(pos["x"] - (x + w / 2)) <= 1 and abs(pos["y"] - (y + h / 2)) <= 1,
              f"{pos} au lieu de {(x + w / 2, y + h / 2)}")

    # Raccourci repris liste ouverte : fenêtre suivante.
    focus_workspace(first)
    ipc("launcher", "windows"); time.sleep(.6)
    ipc("launcher", "windows"); time.sleep(.3)
    key("enter"); time.sleep(.6)
    check("raccourci répété : fenêtre suivante", active() == "Notes beta", active())
    # Tab depuis la dernière fenêtre d'un espace : en-tête sauté.
    ipc("launcher", "windows"); time.sleep(.6)
    key("tab"); key("tab"); key("enter"); time.sleep(.6)
    check("en-tête sauté au clavier", active() == "Outlook Inbox", active())
    check(f"espace {second} affiché", active_workspace() == second, active_workspace())
    # Échap : rien ne change.
    ipc("launcher", "windows"); time.sleep(.6)
    key("esc"); time.sleep(.3)
    check("Échap : focus inchangé", active() == "Outlook Inbox", active())

    print("--- WARN / ERROR de Quickshell ---")
    print("\n".join(l for l in (work / "qs.log").read_text().splitlines() if " WARN" in l or "ERROR" in l) or "(aucun)")
finally:
    if display:
        display.disconnect()
    for process in (shell, session):
        if process:
            try:
                os.killpg(process.pid, 15)
            except ProcessLookupError:
                pass
    time.sleep(.5)
    shutil.rmtree(runtime, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
print(f"{results.count(True)}/{len(results)} PASS")
sys.exit(0 if results and all(results) else 1)
