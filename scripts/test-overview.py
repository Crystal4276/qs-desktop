#!/usr/bin/env python3
"""Vue d'ensemble des fenêtres (Super) sur banc isolé : copie du dépôt, Sway headless (3 écrans du bureau de référence) ou
Hyprland imbriqué (2 écrans ; une fenêtre s'ouvre le temps du test, rangée dans un espace spécial caché).
Fenêtres GTK factices, clavier et pointeur virtuels : Super seul / Super+W, recherche + Entrée (focus, espace, pointeur au
centre), clic sur une fenêtre, clic sur le vide d'un espace, Tab, Échap ; captures dans le dossier donné.
Usage : scripts/test-overview.py [sway|hyprland] [dossier des captures]
Dépendances : sway ou hyprland, quickshell, dbus, grim, python-pywayland, python-gobject + gtk3, xkbcommon (`xkbcli`)."""
import importlib, json, os, shlex, shutil, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "scripts/tests"
kind = sys.argv[1] if len(sys.argv) > 1 else "sway"
shots = Path(sys.argv[2]) if len(sys.argv) > 2 else None
work = Path(tempfile.mkdtemp(prefix="qs-overview-"))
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
        c("exec", f"echo $WAYLAND_DISPLAY > {shlex.quote(str(work / 'wayland'))}")
        env["WAYLAND_DISPLAY"] = until(lambda: (work / "wayland").read_text().strip())
        outs = sorted(o["name"] for o in json.loads(c("-r", "-t", "get_outputs")))
        for name, mode, scale, pos in zip(outs, ["3840x2160", "3440x1440", "3840x2160"], [1.5, 1, 1.5], ["500 0", "3060 0", "6500 0"]):
            c(f"output {name} mode {mode} scale {scale} pos {pos}")
        workspaces = (1, 4, 7, 3)   # premier, deuxième, troisième (2 fenêtres), vide
    else:
        (work / "hyprland.lua").write_text("hl.config({misc={disable_hyprland_logo=true,disable_splash_rendering=true,"
            "disable_autoreload=true,on_focus_under_fullscreen=0},ecosystem={no_update_news=true,no_donation_nag=true},animations={enabled=false},"
            "cursor={no_warps=true}})\n")   # on_focus_under_fullscreen=0 et no_warps : comme la vraie config
        parent = dict(os.environ)
        session = subprocess.Popen(["Hyprland", "-c", str(work / "hyprland.lua")], stdout=(work / "session.log").open("w"),
                                   env=dict(env, AQ_BACKEND="wayland", WAYLAND_DISPLAY=str(Path(parent["XDG_RUNTIME_DIR"]) / parent["WAYLAND_DISPLAY"])),
                                   stderr=subprocess.STDOUT, start_new_session=True)
        signature = until(lambda: list((runtime / "hypr").glob("*/.socket.sock")))[0].parent.name
        env.update(HYPRLAND_INSTANCE_SIGNATURE=signature, WAYLAND_DISPLAY=until(lambda: [p for p in runtime.glob("wayland-*") if p.is_socket()])[0].name)
        time.sleep(1)
        for w in json.loads(run("hyprctl", "clients", "-j", env=parent)) if parent.get("HYPRLAND_INSTANCE_SIGNATURE") else []:
            if w["pid"] == session.pid:
                run("hyprctl", "dispatch", f'hl.dsp.window.move({{window="address:{w["address"]}",workspace="special:qs-overview-test",follow=false}})', env=parent)
        c = lambda *a: run("hyprctl", *a, env=env)
        c("output", "create", "headless"); c("output", "create", "headless"); time.sleep(.5)
        outs = sorted(m["name"] for m in json.loads(c("monitors", "-j")) if m["name"].startswith("HEADLESS"))
        modes = [("3440x1440@60", "0x0", 1), ("2560x1440@60", "3440x0", 1.5)]
        c("eval", "; ".join(f'hl.monitor({{output="{n}",mode="{m}",position="{p}",scale={s}}})' for n, (m, p, s) in zip(outs, modes))
          + '; hl.monitor({output="WAYLAND-1",disabled=true})')
        time.sleep(.5)
        workspaces = (1, 4, 6, 2)
    env["QT_QPA_PLATFORM"] = "wayland"

    # Clavier et pointeur virtuels (focus clavier réel de la surface Overlay ; mouvements et clics du pointeur).
    from pywayland.client import Display
    protocols = work / "protocols"
    protocols.mkdir()
    run(sys.executable, "-m", "pywayland.scanner", "-i", "/usr/share/wayland/wayland.xml",
        str(TESTS / "charging/virtual-keyboard-unstable-v1.xml"), str(TESTS / "overview/wlr-virtual-pointer-unstable-v1.xml"),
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
    codes = {"esc": 1, "tab": 15, "enter": 28, "shift": 42, " ": 57, "super": 125}
    for i, ch in enumerate("1234567890"):
        codes[ch] = 2 + i
    for row, start in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)):
        for i, ch in enumerate(row):
            codes[ch] = start + i
    MOD4 = 64
    t0 = time.time()
    ms = lambda: int((time.time() - t0) * 1000)
    def press(name, down):
        keyboard.key(ms(), codes[name], 1 if down else 0)
        display.roundtrip(); time.sleep(.05)
    def key(name):
        press(name, True); press(name, False)
    def super_combo(*names, hold=0):
        press("super", True); keyboard.modifiers(MOD4, 0, 0, 0); display.roundtrip()
        if hold:
            time.sleep(hold)
        for n in names:
            key(n)
        press("super", False); keyboard.modifiers(0, 0, 0, 0); display.roundtrip(); time.sleep(.8)
    def fast_super_tap(hold=0.01, wait=0.6):
        keyboard.key(ms(), codes["super"], 1); keyboard.modifiers(MOD4, 0, 0, 0); display.roundtrip()
        time.sleep(hold)
        keyboard.key(ms(), codes["super"], 0); keyboard.modifiers(0, 0, 0, 0); display.roundtrip()
        if wait:
            time.sleep(wait)
    def move(dx):
        pointer.motion(ms(), dx, 0); pointer.frame(); display.roundtrip(); time.sleep(.3)

    shell = subprocess.Popen(["dbus-run-session", "--", "qs", "-p", str(copy)], env=env, stdout=(work / "qs.log").open("w"),
                             stderr=subprocess.STDOUT, start_new_session=True)
    pid = until(lambda: run("pgrep", "-P", str(shell.pid), "-x", "qs"))
    ipc = lambda *a: run("qs", "ipc", "--pid", pid, "call", *a, env=env)
    until(lambda: set(json.loads(ipc("outputs", "blocks"))) == set(outs), 20)   # garde-fou : l'instance voit le banc
    time.sleep(1.5)
    # Liaisons réelles chargées directement depuis les dotfiles du dépôt, visant l'instance du banc.
    assert pid.isdigit(), f"pid inattendu: {pid!r}"
    if kind == "sway":
        super_lines = [line.strip() for line in (copy / "dotfiles/sway/config").read_text().splitlines()
                       if line.strip().startswith("bindsym ") and "Super_L" in line]
        assert len(super_lines) == 2, f"liaisons Super_L inattendues dans dotfiles/sway/config : {super_lines}"
        for line in super_lines:
            c(line)
        c("bindsym Mod4+w exec true")
        layout = {o["name"]: o["rect"] for o in json.loads(c("-r", "-t", "get_outputs"))}
    else:
        bench_ipc = work / "bench-ipc.sh"
        bench_ipc.write_text(f'#!/bin/sh\n[ "${{1:-}}" = "overview" ] || exit 0\nexec qs ipc --pid {pid} call "$@"\n')
        bench_ipc.chmod(0o700)
        c("eval", (
            f'package.loaded["lua/programs"] = {{ ipc = {json.dumps(shlex.quote(str(bench_ipc)), ensure_ascii=False)}, '
            'desktop = "true", chromium = "true", terminal = "true", fileManager = "true" }; '
            f'dofile({json.dumps(str(copy / "dotfiles/hypr/lua/binds.lua"), ensure_ascii=False)})'
        ))
        layout = {m["name"]: {"x": m["x"], "y": m["y"], "width": round(m["width"] / m["scale"]), "height": round(m["height"] / m["scale"])}
                  for m in json.loads(c("monitors", "-j"))}
    # Disposition qui ne commence pas forcément en 0 (Sway : écran de gauche décalé, comme un écran éteint à gauche).
    box = (min(r["x"] for r in layout.values()), min(r["y"] for r in layout.values()))
    extent = (max(r["x"] + r["width"] for r in layout.values()) - box[0], max(r["y"] + r["height"] for r in layout.values()) - box[1])

    def click(x, y):
        pointer.motion_absolute(ms(), int(x) - box[0], int(y) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.2)
        pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
        pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.6)

    def middle_click(x, y):
        pointer.motion_absolute(ms(), int(x) - box[0], int(y) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.2)
        pointer.button(ms(), 274, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
        pointer.button(ms(), 274, 0); pointer.frame(); display.roundtrip(); time.sleep(.6)

    def hover_at(x, y):
        for dx in (0, 4):
            pointer.motion_absolute(ms(), int(x) + dx - box[0], int(y) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)

    def drag(x0, y0, x1, y1, mid_shot=None, cancel_esc=False):
        pointer.motion_absolute(ms(), int(x0) - box[0], int(y0) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
        pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
        steps = 6
        for i in range(1, steps + 1):
            xi = x0 + (x1 - x0) * i / steps
            yi = y0 + (y1 - y0) * i / steps
            pointer.motion_absolute(ms(), int(xi) - box[0], int(yi) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.05)
        time.sleep(.25)
        if mid_shot:
            shoot(mid_shot)
        if cancel_esc:
            key("esc"); time.sleep(.15)
            pointer.motion_absolute(ms(), int(x1) + 10 - box[0], int(y1) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.05)
        pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.6)

    # Fenêtres GTK factices : deux sur le premier espace, une sur le deuxième, deux côte à côte sur le troisième.
    def focus_workspace(n):
        c(f"workspace number {n}") if kind == "sway" else c("dispatch", f"hl.dsp.focus({{ workspace = {n} }})")
        time.sleep(.3)
    def windows():
        if kind != "sway":
            return [{"id": w["address"].removeprefix("0x"), "title": w["title"], "workspace": w["workspace"]["id"],
                     "rect": (*w["at"], *w["size"]), "focused": w["focusHistoryID"] == 0, "fullscreen": w["fullscreen"]}
                    for w in json.loads(c("clients", "-j"))]
        found, stack = [], [(json.loads(c("-r", "-t", "get_tree")), None)]
        while stack:
            node, ws = stack.pop()
            if node.get("type") == "workspace":
                ws = node.get("num")
            if node.get("shell"):
                r = node["rect"]
                found.append({"id": str(node["id"]), "title": node["name"], "workspace": ws,
                              "rect": (r["x"], r["y"], r["width"], r["height"]), "focused": node["focused"],
                              "fullscreen": node.get("fullscreen_mode", 0)})
            for ch in node.get("nodes", []) + node.get("floating_nodes", []):
                stack.append((ch, ws))
        return found
    def fullscreen_mode(title):
        return next((w["fullscreen"] for w in windows() if w["title"] == title), None)
    def window_workspace(title):
        return next((w["workspace"] for w in windows() if w["title"] == title), None)
    def workspace_output(n):
        if kind == "sway":
            return next((w["output"] for w in json.loads(c("-r", "-t", "get_workspaces")) if w["num"] == n), None)
        return next((w["monitor"] for w in json.loads(c("workspaces", "-j")) if w["id"] == n), None)
    def visible_workspaces():
        if kind == "sway":
            return {w["output"]: w["num"] for w in json.loads(c("-r", "-t", "get_workspaces")) if w["visible"]}
        return {m["name"]: m["activeWorkspace"]["id"] for m in json.loads(c("monitors", "-j")) if not m.get("disabled")}
    def active():
        return next((w["title"] for w in windows() if w["focused"]), None)
    def active_workspace():
        if kind == "sway":
            return next(w["num"] for w in json.loads(c("-r", "-t", "get_workspaces")) if w["focused"])
        return json.loads(c("activeworkspace", "-j"))["id"]
    def rect(title):
        return next(w["rect"] for w in windows() if w["title"] == title)
    def is_open():
        return ipc("overview", "isOpen") == "true"
    def view():
        data = json.loads(ipc("overview", "rects"))
        origin = layout[data["screen"]]
        for item in data["workspaces"] + data["windows"] + data.get("closeButtons", []):
            item["cx"] = origin["x"] + item["x"] + item["width"] / 2
            item["cy"] = origin["y"] + item["y"] + item["height"] / 2
        return data
    def shoot(name):
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            screen = json.loads(ipc("overview", "rects")).get("screen") or outs[0]
            run("grim", "-o", screen, str(shots / f"overview-{kind}-{name}.png"), env=env)
    first, second, third, empty = workspaces
    for n, title in [(first, "Terminal alpha"), (first, "Notes beta"), (second, "Outlook Inbox"),
                     (third, "Left pane"), (third, "Windows 11 on QEMU")]:
        focus_workspace(n)
        subprocess.Popen([sys.executable, "-I", str(TESTS / "overview/win.py"), title, title.split()[0].lower()], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        until(lambda: any(w["title"] == title for w in windows()))
    focus_workspace(first)

    # Super relâché seul : ouverte ; Super à nouveau : fermée ; Super+W : rien.
    super_combo()
    check("Super seul : vue ouverte", is_open())
    time.sleep(.8)
    shoot("open")
    open_data = view()
    check("pastilles d'espaces : rayon carré arrondi (8 px Hyprland, 0 px Sway)",
          open_data["badgeRadius"] == (0 if kind == "sway" else 8), open_data["badgeRadius"])
    check("bouton croix : visible uniquement sur la fenêtre sélectionnée",
          len(open_data["closeButtons"]) == 1 and open_data["closeButtons"][0]["title"] == open_data["selected"],
          open_data["closeButtons"])
    by_ws = {w["number"]: w for w in open_data["workspaces"]}
    if kind == "sway":
        # 3 écrans (3/3/3) : 1 colonne par écran (inchangé), écarts 40 px inter-écrans et 24 px intra-écran.
        cols_ok = (len(open_data["columns"]) == 3
                   and [col["label"] for col in open_data["columns"]] == ["Left", "Center", "Right"]
                   and all(by_ws[a]["x"] == by_ws[b]["x"] for a, b in ((4, 5), (5, 6), (1, 2), (2, 3), (7, 8), (8, 9)))
                   and by_ws[1]["x"] - (by_ws[4]["x"] + by_ws[4]["width"]) == 40
                   and by_ws[7]["x"] - (by_ws[1]["x"] + by_ws[1]["width"]) == 40
                   and all(by_ws[b]["y"] - (by_ws[a]["y"] + by_ws[a]["height"]) == 24 for a, b in ((4, 5), (1, 2), (7, 8))))
        check("3 écrans (3/3/3) : 1 colonne par écran inchangée", cols_ok,
              f"cols={open_data['columns']} x={{n: by_ws[n]['x'] for n in range(1, 10)}}")
    else:
        # Hyprland 2 écrans (3440x1440@1 + 2560x1440@1.5, 5/4) : écran 1 en 2×3 par colonnes, écran 2 en 1×4 (départage totalCols).
        w1, h1 = by_ws[1]["width"], by_ws[1]["height"]
        h2_ok = (len(open_data["columns"]) == 2
                 and [col["label"] for col in open_data["columns"]] == ["Left", "Right"]
                 and by_ws[1]["x"] == by_ws[2]["x"] == by_ws[3]["x"]
                 and by_ws[4]["x"] == by_ws[5]["x"] == by_ws[1]["x"] + w1 + 24
                 and by_ws[1]["y"] == by_ws[4]["y"] and by_ws[2]["y"] == by_ws[5]["y"]
                 and by_ws[2]["y"] - (by_ws[1]["y"] + h1) == 24
                 and by_ws[6]["x"] == by_ws[7]["x"] == by_ws[8]["x"] == by_ws[9]["x"]
                 and by_ws[6]["x"] - (by_ws[4]["x"] + w1) == 40
                 and open_data["columns"][0]["x"] == by_ws[1]["x"]
                 and abs(open_data["columns"][0]["width"] - (2 * w1 + 24)) <= 1
                 and 0 < by_ws[1]["y"] - open_data["headerY"] < 60)
        check("2 écrans Hyprland (5/4) : 2×3 par colonnes + 1×4 et en-tête centré", h2_ok,
              f"cols={open_data['columns']} headerY={open_data['headerY']} ws={[(n, by_ws[n]['x'], by_ws[n]['y'], by_ws[n]['width'], by_ws[n]['height']) for n in range(1, 10)]}")
    super_combo()
    check("Super à nouveau : vue fermée", not is_open())
    super_combo(hold=.45)
    check("Super maintenu > 300 ms puis relâché seul : vue pas ouverte", not is_open())
    super_combo()
    check("Super court après appui long : vue ouverte", is_open())
    super_combo(hold=.45)
    check("Super maintenu vue ouverte : reste ouverte", is_open())
    super_combo()
    check("Super court à nouveau : vue fermée", not is_open())
    fast_super_tap(hold=0.01, wait=0.6)
    check("Super appui très court (10 ms) : vue ouverte", is_open())
    fast_super_tap(hold=0.01, wait=0.6)
    check("Super appui très court (10 ms) : vue fermée", not is_open())
    fast_super_tap(hold=0.01, wait=0.04)
    fast_super_tap(hold=0.01, wait=0.6)
    check("double appui rapide Super (10 ms + 40 ms + 10 ms) : ouverte puis refermée sans perte", not is_open())
    super_combo("w")
    check("Super+W : vue pas ouverte", not is_open())
    super_combo("z")
    check("Super+Z (touche non liée) : vue pas ouverte", not is_open())
    # Super+W puis aussitôt Shift+Super_L (Shift relâché avant Super_L) : ne doit pas ouvrir.
    keyboard.key(ms(), codes["super"], 1); keyboard.modifiers(MOD4, 0, 0, 0); display.roundtrip()
    time.sleep(0.01); keyboard.key(ms(), codes["w"], 1); display.roundtrip()
    time.sleep(0.01); keyboard.key(ms(), codes["w"], 0); display.roundtrip()
    time.sleep(0.01); keyboard.key(ms(), codes["super"], 0); keyboard.modifiers(0, 0, 0, 0); display.roundtrip()
    time.sleep(0.03)
    keyboard.key(ms(), codes["shift"], 1); keyboard.modifiers(1, 0, 0, 0); display.roundtrip()
    time.sleep(0.01); keyboard.key(ms(), codes["super"], 1); keyboard.modifiers(MOD4 | 1, 0, 0, 0); display.roundtrip()
    time.sleep(0.02); keyboard.key(ms(), codes["shift"], 0); keyboard.modifiers(MOD4, 0, 0, 0); display.roundtrip()
    time.sleep(0.02); keyboard.key(ms(), codes["super"], 0); keyboard.modifiers(0, 0, 0, 0); display.roundtrip()
    time.sleep(0.6)
    check("Super+W puis Shift+Super_L (Shift relâché avant Super) : vue pas ouverte", not is_open())

    # Recherche, survol d'un espace vide (ne doit pas effacer le résultat), puis Entrée : focus, espace affiché, pointeur au centre.
    ipc("overview", "open"); time.sleep(.8)
    for ch in "windows 11":
        key(ch)
    time.sleep(.4)
    empty_slot = next(item for item in view()["workspaces"] if item["number"] == empty)
    for dx in (0, 6):
        pointer.motion_absolute(ms(), int(empty_slot["cx"]) + dx - box[0], int(empty_slot["cy"]) - box[1], extent[0], extent[1]); pointer.frame()
        display.roundtrip(); time.sleep(.15)
    check("recherche + survol espace vide : résultat gardé", view()["highlights"] == ["win:Windows 11 on QEMU"], view()["highlights"])
    shoot("search")
    key("enter"); time.sleep(.8)
    check("Entrée : focus sur la fenêtre cherchée", active() == "Windows 11 on QEMU", active())
    check(f"Entrée : espace {third} affiché", active_workspace() == third, active_workspace())
    check("Entrée : vue fermée", not is_open())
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

    # Clic sur une fenêtre ; survol fenêtre → espace vide (un seul highlight) ; fenêtre seule sans bande vide au-dessus.
    focus_workspace(first)
    ipc("overview", "open"); time.sleep(.8)
    data = view()
    target = next(item for item in data["windows"] if item["title"] == "Outlook Inbox")
    second_ws = next(item for item in data["workspaces"] if item["number"] == second)
    check("fenêtre seule : remplit la miniature sans bande vide",
          all(abs(target[k] - second_ws[k]) <= 1 for k in ("x", "y", "width", "height")),
          f"{[round(target[k]) for k in ('x', 'y', 'width', 'height')]} vs {[round(second_ws[k]) for k in ('x', 'y', 'width', 'height')]}")
    third_ws = next(item for item in data["workspaces"] if item["number"] == third)
    third_wins = [item for item in data["windows"] if item["workspace"] == third]
    check("deux fenêtres : collées au haut et au bas sans bande vide",
          all(abs(w["y"] - third_ws["y"]) <= 1 and abs((w["y"] + w["height"]) - (third_ws["y"] + third_ws["height"])) <= 1 for w in third_wins),
          f"{[(round(w['y']), round(w['y'] + w['height'])) for w in third_wins]} vs {(round(third_ws['y']), round(third_ws['y'] + third_ws['height']))}")
    for dx in (0, 6):   # survol : sélection après un vrai mouvement
        pointer.motion_absolute(ms(), int(target["cx"]) + dx - box[0], int(target["cy"]) - box[1], extent[0], extent[1]); pointer.frame()
        display.roundtrip(); time.sleep(.3)
    shoot("hover-single")
    check("survol fenêtre seule : un seul highlight", view()["highlights"] == ["win:Outlook Inbox"], view()["highlights"])
    slot = next(item for item in view()["workspaces"] if item["number"] == empty)
    for dx in (0, 6):
        pointer.motion_absolute(ms(), int(slot["cx"]) + dx - box[0], int(slot["cy"]) - box[1], extent[0], extent[1]); pointer.frame()
        display.roundtrip(); time.sleep(.25)
    shoot("hover-empty")
    empty_data = view()
    check("survol fenêtre → espace vide : un seul highlight (l'espace vide)",
          empty_data["highlights"] == [f"ws:{empty}"] and empty_data["selected"] == "",
          f"highlights={empty_data['highlights']} selected={empty_data['selected']!r}")
    origin = layout[empty_data["screen"]]
    pointer.motion_absolute(ms(), int(origin["x"] + 8) - box[0], int(origin["y"] + 8) - box[1], extent[0], extent[1]); pointer.frame()
    display.roundtrip(); time.sleep(.25)
    check("sortie espace vide vers marge : aucun highlight", view()["highlights"] == [], view()["highlights"])
    click(target["cx"], target["cy"])
    check("clic sur une fenêtre : focus", active() == "Outlook Inbox", active())
    check(f"clic sur une fenêtre : espace {second}", active_workspace() == second, active_workspace())
    # Pointeur immobile déjà sur l'espace vide à l'ouverture : la fenêtre focalisée garde seule le highlight.
    pointer.motion_absolute(ms(), int(slot["cx"]) - box[0], int(slot["cy"]) - box[1], extent[0], extent[1]); pointer.frame()
    display.roundtrip(); time.sleep(.2)
    focused_before = active()
    ipc("overview", "open"); time.sleep(.8)
    immobile_data = view()
    check("ouverture pointeur immobile sur espace vide : un seul highlight (fenêtre focalisée)",
          immobile_data["highlights"] == [f"win:{focused_before}"], f"{immobile_data['highlights']} au lieu de ['win:{focused_before}']")
    click(slot["cx"], slot["cy"])
    check(f"clic sur le vide : espace {empty} affiché", active_workspace() == empty, active_workspace())

    # Tab : fenêtre suivante dans l'ordre de la vue (depuis la fenêtre focalisée).
    focus_workspace(first)
    c('[title="^Terminal alpha"] focus') if kind == "sway" else c("dispatch", 'hl.dsp.focus({ window = "title:Terminal alpha" })')
    time.sleep(.3)
    ipc("overview", "open"); time.sleep(.8)
    data = view()
    order = [item["title"] for item in data["windows"]]
    check("ouverture : fenêtre focalisée sélectionnée", data["selected"] == "Terminal alpha", data["selected"])
    key("tab"); time.sleep(.3)
    shoot("tab")
    key("enter"); time.sleep(.8)
    expected = order[(order.index("Terminal alpha") + 1) % len(order)]
    check("Tab puis Entrée : fenêtre suivante", active() == expected, f"{active()} au lieu de {expected}")
    # Échap : rien ne change.
    before = active()
    ipc("overview", "open"); time.sleep(.8)
    key("esc"); time.sleep(.4)
    check("Échap : vue fermée", not is_open())
    check("Échap : focus inchangé", active() == before, active())

    # Fenêtre ouverte pendant que la vue l'est : ajoutée à la vue.
    ipc("overview", "open"); time.sleep(.8)
    late_proc = subprocess.Popen([sys.executable, "-I", str(TESTS / "overview/win.py"), "Late window", "late"], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        until(lambda: any(w["title"] == "Late window" for w in view()["windows"]), 8)
        check("vue ouverte : fenêtre nouvelle ajoutée", True)
    except TimeoutError:
        check("vue ouverte : fenêtre nouvelle ajoutée", False, "absente")
    ipc("overview", "close"); time.sleep(.3)

    # Fenêtre maximisée à côté d'une autre : montrée à sa place de tuile, pas sur tout l'espace.
    focus_workspace(third)
    ipc("overview", "open"); time.sleep(.8)
    tiled = next(w for w in view()["windows"] if w["title"] == "Left pane")
    key("esc"); time.sleep(.3)
    if kind == "sway":
        c('[title="^Left pane"] fullscreen enable')
    else:
        c("dispatch", 'hl.dsp.focus({ window = "title:Left pane" })')
        c("dispatch", 'hl.dsp.window.fullscreen({ mode = "maximized" })')
    time.sleep(.5)
    ipc("overview", "open"); time.sleep(.8)
    pane = next(w for w in view()["windows"] if w["title"] == "Left pane")
    for dx in (0, 6):   # survol (capture : aperçu coupé, pas écrasé)
        pointer.motion_absolute(ms(), int(pane["cx"]) + dx - box[0], int(pane["cy"]) - box[1], extent[0], extent[1]); pointer.frame()
        display.roundtrip(); time.sleep(.3)
    shoot("maximized")
    if kind == "sway":
        # Sway, espace affiché : la capture montre la fenêtre plein écran sur tout l'espace ; gardée entière, voisines dessous.
        data = view()
        space = next(w for w in data["workspaces"] if w["number"] == third)
        qemu = next(w for w in data["windows"] if w["title"] == "Windows 11 on QEMU")
        check("plein écran, espace affiché : fenêtre entière", pane["width"] >= .95 * space["width"], f"{pane['width']:.0f} sur {space['width']:.0f}")
        check("plein écran, espace affiché : voisine cachée dessous", all(abs(qemu[k] - pane[k]) <= 1 for k in ("x", "y", "width", "height")),
              f"{[round(qemu[k]) for k in ('x', 'y', 'width', 'height')]}")
        click(qemu["cx"], qemu["cy"]); time.sleep(.5)
        check("plein écran, espace affiché : clic sur la fenêtre plein écran", active() == "Left pane", active())
    else:
        check("fenêtre maximisée : place de tuile", all(abs(pane[k] - tiled[k]) <= 3 for k in ("x", "y", "width", "height")),
              f"{[round(pane[k]) for k in ('x', 'y', 'width', 'height')]} au lieu de {[round(tiled[k]) for k in ('x', 'y', 'width', 'height')]}")
        # Clic sur l'autre fenêtre (non maximisée) : prend le focus ET devient celle qui est maximisée.
        qemu = next(w for w in view()["windows"] if w["title"] == "Windows 11 on QEMU")
        click(qemu["cx"], qemu["cy"]); time.sleep(.6)
        check("clic sur fenêtre non maximisée (même espace) : focus", active() == "Windows 11 on QEMU", active())
        check("clic sur fenêtre non maximisée (même espace) : devient maximisée",
              fullscreen_mode("Windows 11 on QEMU") == 1 and fullscreen_mode("Left pane") == 0,
              f"qemu={fullscreen_mode('Windows 11 on QEMU')} left={fullscreen_mode('Left pane')}")
        qx, qy, qw, qh = rect("Windows 11 on QEMU")
        pos = json.loads(c("cursorpos", "-j"))
        check("clic sur fenêtre non maximisée : pointeur au centre de la zone maximisée",
              abs(pos["x"] - (qx + qw / 2)) <= 2 and abs(pos["y"] - (qy + qh / 2)) <= 2,
              f"{pos} au lieu de {(qx + qw / 2, qy + qh / 2)}")
        # Depuis un autre espace, clic sur la fenêtre non maximisée (Left pane) : bascule l'agrandissement vers Left pane.
        focus_workspace(first)
        ipc("overview", "open"); time.sleep(.8)
        pane2 = next(w for w in view()["windows"] if w["title"] == "Left pane")
        click(pane2["cx"], pane2["cy"]); time.sleep(.6)
        check("clic sur fenêtre non maximisée (autre espace) : focus", active() == "Left pane", active())
        check("clic sur fenêtre non maximisée (autre espace) : devient maximisée",
              fullscreen_mode("Left pane") == 1 and fullscreen_mode("Windows 11 on QEMU") == 0,
              f"left={fullscreen_mode('Left pane')} qemu={fullscreen_mode('Windows 11 on QEMU')}")
        # Clic sur la fenêtre déjà maximisée : reste maximisée.
        ipc("overview", "open"); time.sleep(.8)
        pane3 = next(w for w in view()["windows"] if w["title"] == "Left pane")
        click(pane3["cx"], pane3["cy"]); time.sleep(.6)
        check("clic sur fenêtre déjà maximisée : reste maximisée",
              active() == "Left pane" and fullscreen_mode("Left pane") == 1,
              f"active={active()} fs={fullscreen_mode('Left pane')}")
        # Clic sur une fenêtre flottante au-dessus d'une fenêtre maximisée : focus sans maximiser la flottante.
        c("dispatch", 'hl.dsp.window.fullscreen({ mode = "maximized" })'); time.sleep(.2)
        c("dispatch", 'hl.dsp.focus({ window = "title:Windows 11 on QEMU" })')
        c("dispatch", 'hl.dsp.window.float({ action = "toggle" })')
        c("dispatch", 'hl.dsp.window.center()')
        c("dispatch", 'hl.dsp.focus({ window = "title:Left pane" })')
        c("dispatch", 'hl.dsp.window.fullscreen({ mode = "maximized" })'); time.sleep(.4)
        ipc("overview", "open"); time.sleep(.8)
        flt_over = next(w for w in view()["windows"] if w["title"] == "Windows 11 on QEMU")
        click(flt_over["cx"], flt_over["cy"]); time.sleep(.6)
        check("clic sur flottante avec maximisée dessous : focus sans maximiser la flottante",
              active() == "Windows 11 on QEMU" and fullscreen_mode("Windows 11 on QEMU") == 0 and fullscreen_mode("Left pane") == 1,
              f"active={active()} qemu={fullscreen_mode('Windows 11 on QEMU')} left={fullscreen_mode('Left pane')}")
        c("dispatch", 'hl.dsp.window.float({ action = "toggle" })')
        c("dispatch", 'hl.dsp.focus({ window = "title:Left pane" })'); time.sleep(.3)
    key("esc"); time.sleep(.3)
    c('[title="^Left pane"] fullscreen disable') if kind == "sway" else c("dispatch", 'hl.dsp.window.fullscreen({ mode = "maximized" })')
    time.sleep(.3)

    # Sway : onglets : un clic sur l'onglet affiché y va (les onglets cachés, à la même place, sont dessous).
    if kind == "sway":
        c('[title="^Left pane"] focus; layout tabbed'); time.sleep(.5)
        ipc("overview", "open"); time.sleep(.8)
        pane = next(w for w in view()["windows"] if w["title"] == "Left pane")
        click(pane["cx"], pane["cy"]); time.sleep(.8)
        check("onglets : clic sur l'onglet affiché", active() == "Left pane", active())
        c('[title="^Left pane"] focus; layout splith'); time.sleep(.3)

    # Glisser-déposer d'une fenêtre vers un autre espace (existant, vide sur un autre écran, marge, Échap en cours).
    # Hyprland : animations activées comme la vraie config (looknfeel.lua) pour vérifier que les aperçus survivent sans clignoter.
    screencopy_before = (work / "qs.log").read_text().count("Ending recording due to screencopy failure")
    if kind != "sway":
        c("eval", 'hl.config({ animations = { enabled = true } }); hl.curve("easeOutQuint", { type = "bezier", points = { { 0.23, 1 }, { 0.32, 1 } } }); hl.animation({ leaf = "windows", enabled = true, speed = 4.79, bezier = "easeOutQuint" })')
    focus_workspace(first)
    blocks = json.loads(ipc("outputs", "blocks"))
    first_out = workspace_output(first)
    other_out, empty_other = next((o, n) for o, nums in blocks.items() if o != first_out for n in nums
                                  if n not in (first, second, third, empty) and workspace_output(n) is None)
    ipc("overview", "open"); time.sleep(.8)
    vis_before = visible_workspaces()
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Notes beta")
    dst_existing = next(w for w in data["workspaces"] if w["number"] == second)
    drag(src["cx"], src["cy"], dst_existing["cx"], dst_existing["cy"], mid_shot="drag")
    if kind != "sway":
        try:
            until(lambda: len(view()["missingPreviews"]) == 0, 3)
            check("glisser-déposer (animations) : tous les aperçus affichés", True)
        except TimeoutError:
            check("glisser-déposer (animations) : tous les aperçus affichés", False, view()["missingPreviews"])
    shoot("after-drag")
    check("glisser-déposer (espace existant) : vue reste ouverte", is_open())
    check("glisser-déposer (espace existant) : fenêtre déplacée", window_workspace("Notes beta") == second, window_workspace("Notes beta"))
    check("glisser-déposer (espace existant) : vue à jour",
          next((w["workspace"] for w in view()["windows"] if w["title"] == "Notes beta"), None) == second)
    check("glisser-déposer (espace existant) : espaces affichés inchangés", visible_workspaces() == vis_before, visible_workspaces())

    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Notes beta")
    dst_empty = next(w for w in data["workspaces"] if w["number"] == empty_other)
    drag(src["cx"], src["cy"], dst_empty["cx"], dst_empty["cy"])
    time.sleep(.4)   # laisser le temps à Outputs.correctCreated s'il devait intervenir
    check("glisser-déposer (espace vide, autre écran) : vue reste ouverte", is_open())
    check("glisser-déposer (espace vide, autre écran) : fenêtre déplacée",
          window_workspace("Notes beta") == empty_other, window_workspace("Notes beta"))
    check("glisser-déposer (espace vide, autre écran) : espace sur son écran",
          workspace_output(empty_other) == other_out, f"{workspace_output(empty_other)} au lieu de {other_out}")
    check("glisser-déposer (espace vide, autre écran) : espaces affichés inchangés",
          visible_workspaces() == vis_before, f"{visible_workspaces()} au lieu de {vis_before}")
    check("glisser-déposer (espace vide, autre écran) : vue à jour",
          next((w["workspace"] for w in view()["windows"] if w["title"] == "Notes beta"), None) == empty_other)

    # Glisser-déposer vers un espace vide du même écran (focusedOutput) : espaces affichés inchangés.
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Terminal alpha")
    dst_same_empty = next(w for w in data["workspaces"] if w["number"] == empty)
    drag(src["cx"], src["cy"], dst_same_empty["cx"], dst_same_empty["cy"])
    if kind != "sway":
        try:
            until(lambda: len(view()["missingPreviews"]) == 0, 3)
            check("glisser-déposer (espace vide, même écran) : tous les aperçus affichés", True)
        except TimeoutError:
            check("glisser-déposer (espace vide, même écran) : tous les aperçus affichés", False, view()["missingPreviews"])
    check("glisser-déposer (espace vide, même écran) : vue reste ouverte", is_open())
    check("glisser-déposer (espace vide, même écran) : fenêtre déplacée",
          window_workspace("Terminal alpha") == empty, window_workspace("Terminal alpha"))
    check("glisser-déposer (espace vide, même écran) : espaces affichés inchangés",
          visible_workspaces() == vis_before, f"{visible_workspaces()} au lieu de {vis_before}")
    # Ramener Terminal alpha sur first.
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Terminal alpha")
    dst_first = next(w for w in data["workspaces"] if w["number"] == first)
    drag(src["cx"], src["cy"], dst_first["cx"], dst_first["cy"])

    # Relâcher dans la marge : annulation, vue ouverte, fenêtre pas déplacée.
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Notes beta")
    origin = layout[data["screen"]]
    drag(src["cx"], src["cy"], origin["x"] + 10, origin["y"] + 10)
    check("glisser-déposer (marge) : vue reste ouverte", is_open())
    check("glisser-déposer (marge) : fenêtre inchangée", window_workspace("Notes beta") == empty_other, window_workspace("Notes beta"))

    # Échap pendant le glisser (sans bouger la souris après Échap) : annule sans fermer la vue et sans voler le highlight.
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Notes beta")
    dst_empty_hover = next(w for w in data["workspaces"] if w["number"] == empty)
    pointer.motion_absolute(ms(), int(src["cx"]) - box[0], int(src["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    for i in range(1, 7):
        xi = src["cx"] + (dst_empty_hover["cx"] - src["cx"]) * i / 6
        yi = src["cy"] + (dst_empty_hover["cy"] - src["cy"]) * i / 6
        pointer.motion_absolute(ms(), int(xi) - box[0], int(yi) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.05)
    key("esc"); time.sleep(.15)
    pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.3)
    check("Échap pendant glisser : vue reste ouverte", is_open())
    check("Échap pendant glisser : fenêtre pas déplacée", window_workspace("Notes beta") == empty_other, window_workspace("Notes beta"))
    check("Échap pendant glisser sans mouvement : highlight gardé sur la fenêtre",
          view()["highlights"] == ["win:Notes beta"], view()["highlights"])

    # Relâcher sur soi-même dans le même espace : sans effet, vue ouverte.
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Notes beta")
    drag(src["cx"], src["cy"], src["cx"] + 25, src["cy"] + 10)
    check("glisser-déposer (même espace) : vue reste ouverte", is_open())
    check("glisser-déposer (même espace) : fenêtre inchangée", window_workspace("Notes beta") == empty_other, window_workspace("Notes beta"))

    # Échange de deux fenêtres au sein de la même miniature (espace affiché + autre espace + Échap en cours).
    data = view()
    w1 = next(w for w in data["windows"] if w["title"] == "Terminal alpha")
    w2 = next(w for w in data["windows"] if w["title"] == "Late window")
    r1_before, r2_before = rect("Terminal alpha"), rect("Late window")
    drag(w1["cx"], w1["cy"], w2["cx"], w2["cy"], mid_shot="swap-drag")
    if kind != "sway":
        try:
            until(lambda: len(view()["missingPreviews"]) == 0, 3)
            check("échange dans la miniature (animations) : tous les aperçus affichés", True)
        except TimeoutError:
            check("échange dans la miniature (animations) : tous les aperçus affichés", False, view()["missingPreviews"])
    shoot("after-swap")
    r1_after, r2_after = rect("Terminal alpha"), rect("Late window")
    data_after = view()
    v1_after = next(w for w in data_after["windows"] if w["title"] == "Terminal alpha")
    v2_after = next(w for w in data_after["windows"] if w["title"] == "Late window")
    check("échange dans la miniature : vue reste ouverte", is_open())
    check("échange dans la miniature : espaces affichés inchangés", visible_workspaces() == vis_before, visible_workspaces())
    check("échange dans la miniature : places échangées côté compositeur",
          r1_after[:2] == r2_before[:2] and r2_after[:2] == r1_before[:2],
          f"avant={(r1_before[:2], r2_before[:2])} après={(r1_after[:2], r2_after[:2])}")
    check("échange dans la miniature : vue à jour",
          abs(v1_after["x"] - w2["x"]) <= 2 and abs(v2_after["x"] - w1["x"]) <= 2,
          f"v1.x={v1_after['x']:.1f} (attendu {w2['x']:.1f}), v2.x={v2_after['x']:.1f} (attendu {w1['x']:.1f})")

    # Échange sur un autre espace + annulation Échap.
    p1 = next(w for w in data_after["windows"] if w["title"] == "Left pane")
    p2 = next(w for w in data_after["windows"] if w["title"] == "Windows 11 on QEMU")
    pr1_before, pr2_before = rect("Left pane"), rect("Windows 11 on QEMU")
    drag(p1["cx"], p1["cy"], p2["cx"], p2["cy"], cancel_esc=True)
    check("Échap pendant échange : vue reste ouverte et places inchangées",
          is_open() and rect("Left pane")[:2] == pr1_before[:2] and rect("Windows 11 on QEMU")[:2] == pr2_before[:2],
          f"{rect('Left pane')[:2]} / {rect('Windows 11 on QEMU')[:2]}")
    drag(p1["cx"], p1["cy"], p2["cx"], p2["cy"])
    check("échange sur un autre espace : places échangées côté compositeur",
          rect("Left pane")[:2] == pr2_before[:2] and rect("Windows 11 on QEMU")[:2] == pr1_before[:2],
          f"avant={(pr1_before[:2], pr2_before[:2])} après={(rect('Left pane')[:2], rect('Windows 11 on QEMU')[:2])}")

    # Hyprland : échange asymétrique (3 fenêtres : grande tuile ↔ petite tuile) avec animations, puis retour.
    if kind != "sway":
        data3 = view()
        nb = next(w for w in data3["windows"] if w["title"] == "Notes beta")
        ws_third = next(w for w in data3["workspaces"] if w["number"] == third)
        drag(nb["cx"], nb["cy"], ws_third["cx"], ws_third["cy"])
        data3 = view()
        third_ws_wins = sorted((w for w in data3["windows"] if w["workspace"] == third), key=lambda w: w["width"] * w["height"])
        small_w, big_w = third_ws_wins[0], third_ws_wins[-1]
        small_r0, big_r0 = rect(small_w["title"]), rect(big_w["title"])
        drag(big_w["cx"], big_w["cy"], small_w["cx"], small_w["cy"])
        try:
            until(lambda: len(view()["missingPreviews"]) == 0, 3)
            check("échange asymétrique 3 fenêtres (animations) : tous les aperçus affichés", True)
        except TimeoutError:
            check("échange asymétrique 3 fenêtres (animations) : tous les aperçus affichés", False, view()["missingPreviews"])
        check("échange asymétrique 3 fenêtres : tailles et places échangées",
              rect(big_w["title"]) == small_r0 and rect(small_w["title"]) == big_r0,
              f"avant={(big_r0, small_r0)} après={(rect(big_w['title']), rect(small_w['title']))}")
        # Ramener Notes beta sur empty_other pour la suite des tests.
        data3 = view()
        nb = next(w for w in data3["windows"] if w["title"] == "Notes beta")
        ws_eo = next(w for w in data3["workspaces"] if w["number"] == empty_other)
        drag(nb["cx"], nb["cy"], ws_eo["cx"], ws_eo["cy"])

    if kind != "sway":
        screencopy_after = (work / "qs.log").read_text().count("Ending recording due to screencopy failure")
        check("glisser-déposer et échange (animations) : aucune coupure screencopy (pas de clignotement)",
              screencopy_after == screencopy_before, f"{screencopy_after - screencopy_before} coupure(s)")

    # Fenêtre fermée pendant le glisser : annulation propre, pas d'état bloqué.
    data = view()
    src = next(w for w in data["windows"] if w["title"] == "Late window")
    dst_mid = next(w for w in data["workspaces"] if w["number"] == second)
    pointer.motion_absolute(ms(), int(src["cx"]) - box[0], int(src["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.motion_absolute(ms(), int((src["cx"] + dst_mid["cx"]) / 2) - box[0], int((src["cy"] + dst_mid["cy"]) / 2) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    late_proc.terminate(); late_proc.wait(timeout=5); time.sleep(.4)
    pointer.motion_absolute(ms(), int(dst_mid["cx"]) - box[0], int(dst_mid["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.1)
    pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.4)
    check("fermeture pendant glisser : vue reste ouverte", is_open())
    key("esc"); time.sleep(.4)
    check("Échap après annulation : vue fermée", not is_open())

    # Fermeture depuis la vue d'ensemble : bouton croix (survol + annulation + clic) et clic molette (fenêtre + icône).
    close_procs = []
    for n, title in [(first, "Close alpha"), (first, "Close beta"), (second, "Close gamma")]:
        focus_workspace(n)
        close_procs.append(subprocess.Popen([sys.executable, "-I", str(TESTS / "overview/win.py"), title, title.split()[0].lower()],
                                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        until(lambda t=title: any(w["title"] == t for w in windows()))
    focus_workspace(first)
    vis_before_close = visible_workspaces()
    ipc("overview", "open"); time.sleep(.8)
    sc_close_before = (work / "qs.log").read_text().count("Ending recording due to screencopy failure")
    dc = view()
    ca = next(w for w in dc["windows"] if w["title"] == "Close alpha")
    hover_at(ca["cx"], ca["cy"])
    dc = view()
    cb_list = dc["closeButtons"]
    check("survol fenêtre : un seul bouton croix visible (sur Close alpha)",
          len(cb_list) == 1 and cb_list[0]["title"] == "Close alpha", cb_list)
    cb = cb_list[0]
    pointer.motion_absolute(ms(), int(cb["cx"]) - box[0], int(cb["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.2)
    dc_hover = view()
    check("survol direct de la croix : état hovered actif et fenêtre reste sélectionnée",
          len(dc_hover["closeButtons"]) == 1 and dc_hover["closeButtons"][0]["hovered"] and dc_hover["selected"] == "Close alpha",
          dc_hover["closeButtons"])
    shoot("close-hover")
    # Appui sur la croix puis relâchement en dehors : annulation propre (ni fermeture ni drag).
    pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.motion_absolute(ms(), int(ca["cx"]) - box[0], int(ca["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.4)
    check("glisser hors de la croix avant relâchement : fenêtre non fermée et vue ouverte",
          is_open() and any(w["title"] == "Close alpha" for w in windows()), [w["title"] for w in windows()])
    # Clic gauche sur la croix : fenêtre fermée, vue ouverte, sélection vidée, 0 coupure screencopy.
    click(cb["cx"], cb["cy"])
    until(lambda: all(w["title"] != "Close alpha" for w in windows()), 5)
    time.sleep(.3)
    dc_after = view()
    check("clic sur la croix : fenêtre fermée, vue ouverte, espaces affichés inchangés",
          is_open() and all(w["title"] != "Close alpha" for w in windows()) and visible_workspaces() == vis_before_close,
          f"open={is_open()} vis={visible_workspaces()}")
    check("clic sur la croix : sélection et croix vidées après disparition",
          dc_after["selected"] == "" and dc_after["closeButtons"] == [],
          f"selected={dc_after['selected']} closeButtons={dc_after['closeButtons']}")
    if kind != "sway":
        try:
            until(lambda: len(view()["missingPreviews"]) == 0, 3)
            check("fermeture par croix (animations) : tous les aperçus voisins affichés", True)
        except TimeoutError:
            check("fermeture par croix (animations) : tous les aperçus voisins affichés", False, view()["missingPreviews"])
        sc_close_after = (work / "qs.log").read_text().count("Ending recording due to screencopy failure")
        check("fermeture par croix (animations) : aucune coupure screencopy",
              sc_close_after == sc_close_before, f"{sc_close_after - sc_close_before} coupure(s)")
    # Pendant un glisser-déposer : bouton croix masqué.
    cb2 = next(w for w in dc_after["windows"] if w["title"] == "Close beta")
    pointer.motion_absolute(ms(), int(cb2["cx"]) - box[0], int(cb2["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.motion_absolute(ms(), int(cb2["cx"]) + 30 - box[0], int(cb2["cy"]) + 30 - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.2)
    check("pendant un glisser-déposer : aucun bouton croix affiché", view()["closeButtons"] == [], view()["closeButtons"])
    key("esc"); time.sleep(.15)
    pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.3)
    # Appui molette puis relâchement hors fenêtre : annulation propre.
    dc_mid = view()
    cb2 = next(w for w in dc_mid["windows"] if w["title"] == "Close beta")
    ws_empty = next(w for w in dc_mid["workspaces"] if w["number"] == empty)
    pointer.motion_absolute(ms(), int(cb2["cx"]) - box[0], int(cb2["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 274, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.motion_absolute(ms(), int(ws_empty["cx"]) - box[0], int(ws_empty["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 274, 0); pointer.frame(); display.roundtrip(); time.sleep(.3)
    check("clic molette relâché dehors : fenêtre non fermée",
          is_open() and any(w["title"] == "Close beta" for w in windows()))
    # Clic molette sur Close beta : fenêtre fermée, vue reste ouverte.
    middle_click(cb2["cx"], cb2["cy"])
    until(lambda: all(w["title"] != "Close beta" for w in windows()), 5)
    time.sleep(.2)
    check("clic molette sur la fenêtre : fermée sans fermer la vue",
          is_open() and all(w["title"] != "Close beta" for w in windows()))
    # Clic molette sur la pastille d'icône de Close gamma (visible sous Hyprland et sur l'espace affiché `second` sous Sway).
    dc_g = view()
    origin_g = layout[dc_g["screen"]]
    cg = next(w for w in dc_g["windows"] if w["title"] == "Close gamma")
    # Appui molette + gauche imbriqué (chord) puis relâchement gauche en dernier : aucun état bloqué ensuite.
    pointer.motion_absolute(ms(), int(cg["cx"]) - box[0], int(cg["cy"]) - box[1], extent[0], extent[1]); pointer.frame(); display.roundtrip(); time.sleep(.15)
    pointer.button(ms(), 274, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.button(ms(), 272, 1); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.button(ms(), 274, 0); pointer.frame(); display.roundtrip(); time.sleep(.05)
    pointer.button(ms(), 272, 0); pointer.frame(); display.roundtrip(); time.sleep(.3)
    check("appui molette+gauche imbriqué : fenêtre non fermée et vue toujours ouverte",
          is_open() and any(w["title"] == "Close gamma" for w in windows()))
    middle_click(cg["cx"], origin_g["y"] + cg["y"] + cg["height"] + 8)
    until(lambda: all(w["title"] != "Close gamma" for w in windows()), 5)
    time.sleep(.2)
    check("clic molette sur l'icône d'application : fenêtre fermée sans fermer la vue",
          is_open() and all(w["title"] != "Close gamma" for w in windows()))
    # Fenêtre seule sur un espace (framed == false) : marge 12 px symétrique avec la pastille, puis fermeture par croix -> espace vide.
    key("esc"); time.sleep(.3)
    focus_workspace(empty)
    close_procs.append(subprocess.Popen([sys.executable, "-I", str(TESTS / "overview/win.py"), "Close solo", "close"],
                                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    until(lambda: any(w["title"] == "Close solo" for w in windows()))
    focus_workspace(first)
    ipc("overview", "open"); time.sleep(.8)
    ds = view()
    cs = next(w for w in ds["windows"] if w["title"] == "Close solo")
    hover_at(cs["cx"], cs["cy"])
    ds = view()
    solo_cb = ds["closeButtons"]
    solo_margin_ok = (len(solo_cb) == 1 and solo_cb[0]["title"] == "Close solo"
                      and abs((cs["x"] + cs["width"] - (solo_cb[0]["x"] + solo_cb[0]["width"])) - 12) <= 2
                      and abs((solo_cb[0]["y"] - cs["y"]) - 12) <= 2)
    check("fenêtre seule : croix positionnée à 12 px du coin haut-droit", solo_margin_ok,
          f"win={(cs['x'], cs['y'], cs['width'])} cb={solo_cb}")
    click(solo_cb[0]["cx"], solo_cb[0]["cy"])
    until(lambda: all(w["title"] != "Close solo" for w in windows()), 5)
    time.sleep(.2)
    check("fenêtre seule fermée par croix : espace redevenu vide, vue reste ouverte",
          is_open() and all(w["workspace"] != empty for w in view()["windows"]))
    # Sway : fenêtre cachée (onglet non affiché) sélectionnée par recherche -> aucun bouton croix fantôme.
    if kind == "sway":
        key("esc"); time.sleep(.3)
        focus_workspace(third)
        c("layout tabbed"); time.sleep(.2)
        hidden_win = next(w["title"] for w in windows() if w["workspace"] == third and not w["focused"])
        ipc("overview", "open"); time.sleep(.8)
        for ch in hidden_win.lower():
            key(ch)
        time.sleep(.4)
        dh = view()
        check("onglet caché sélectionné : aucun bouton croix fantôme affiché",
              dh["selected"] == hidden_win and dh["closeButtons"] == [],
              f"selected={dh['selected']} closeButtons={dh['closeButtons']}")
        key("esc"); time.sleep(.3)
        focus_workspace(third)
        c("layout splith"); time.sleep(.2)
    for p in close_procs:
        if p.poll() is None:
            p.terminate()
    if is_open():
        key("esc"); time.sleep(.4)

    # Fenêtre flottante au-dessus d'une tuile (même avec un id plus petit et même après survol de la tuile) : reste devant.
    # On ramène Notes beta sur first, on passe la fenêtre d'id le plus petit en flottante centrée.
    if kind == "sway":
        c(f'[title="^Notes beta"] move container to workspace number {first}')
    else:
        c("dispatch", f'hl.dsp.window.move({{ window = "title:Notes beta", workspace = {first}, follow = false }})')
    time.sleep(.4)
    pair = sorted((w for w in windows() if w["workspace"] == first and w["title"] in ("Terminal alpha", "Notes beta")), key=lambda w: w["id"])
    floater, under = pair[0]["title"], pair[1]["title"]
    if kind == "sway":
        c(f'[title="^{floater}"] floating enable, resize set 400 300, move position center')
    else:
        c("dispatch", f'hl.dsp.focus({{ window = "title:{floater}" }})')
        c("dispatch", 'hl.dsp.window.float({ action = "toggle" })')
        c("dispatch", 'hl.dsp.window.center()')
    focus_workspace(second)
    time.sleep(.4)
    ipc("overview", "open"); time.sleep(.8)
    data = view()
    flt = next(w for w in data["windows"] if w["title"] == floater)
    bg_win = next(w for w in data["windows"] if w["title"] == under)
    # Survoler d'abord la tuile derrière la flottante (coin haut-gauche) pour la sélectionner, puis glisser sur la flottante.
    origin = layout[data["screen"]]
    tx, ty = origin["x"] + bg_win["x"] + 15, origin["y"] + bg_win["y"] + 15
    for dx in (0, 6):
        pointer.motion_absolute(ms(), int(tx) + dx - box[0], int(ty) - box[1], extent[0], extent[1]); pointer.frame()
        display.roundtrip(); time.sleep(.2)
    click(flt["cx"], flt["cy"])
    check("fenêtre flottante (id inférieur, après survol de la tuile) : clic passe devant la tuile",
          active() == floater, f"{active()} au lieu de {floater}")
    if kind == "sway":
        c(f'[title="^{floater}"] floating disable')
    else:
        c("dispatch", f'hl.dsp.focus({{ window = "title:{floater}" }})')
        c("dispatch", 'hl.dsp.window.float({ action = "toggle" })')
    time.sleep(.3)

    # Sway : glisser-déposer en saisissant la pastille d'icône d'une fenêtre sur un espace affiché (underCapture → tile).
    if kind == "sway":
        focus_workspace(first)
        ipc("overview", "open"); time.sleep(.8)
        data = view()
        origin = layout[data["screen"]]
        src = next(w for w in data["windows"] if w["title"] == "Outlook Inbox")
        dst = next(w for w in data["workspaces"] if w["number"] == empty)
        # Pastille d'icône centrée sur le bord bas de la fenêtre (`y + height`, 8 px sous le bord bas = exclusivement sur l'icône).
        drag(src["cx"], origin["y"] + src["y"] + src["height"] + 8, dst["cx"], dst["cy"])
        check("glisser-déposer par la pastille d'icône (Sway, espace affiché) : fenêtre déplacée",
              window_workspace("Outlook Inbox") == empty, window_workspace("Outlook Inbox"))
        # Ramener Outlook Inbox sur second pour le test suivant.
        data = view()
        src = next(w for w in data["windows"] if w["title"] == "Outlook Inbox")
        dst_back = next(w for w in data["workspaces"] if w["number"] == second)
        drag(src["cx"], src["cy"], dst_back["cx"], dst_back["cy"])
        key("esc"); time.sleep(.3)

    # Hyprland : glisser-déposer d'une fenêtre maximisée (vue à sa place de tuile).
    if kind != "sway":
        focus_workspace(third)
        c("dispatch", 'hl.dsp.focus({ window = "title:Left pane" })')
        c("dispatch", 'hl.dsp.window.fullscreen({ mode = "maximized" })'); time.sleep(.4)
        ipc("overview", "open"); time.sleep(.8)
        sc_max_before = (work / "qs.log").read_text().count("Ending recording due to screencopy failure")
        data = view()
        src = next(w for w in data["windows"] if w["title"] == "Left pane")
        dst = next(w for w in data["workspaces"] if w["number"] == empty)
        drag(src["cx"], src["cy"], dst["cx"], dst["cy"])
        try:
            until(lambda: len(view()["missingPreviews"]) == 0, 3)
            check("glisser-déposer (fenêtre maximisée) : tous les aperçus affichés", True)
        except TimeoutError:
            check("glisser-déposer (fenêtre maximisée) : tous les aperçus affichés", False, view()["missingPreviews"])
        check("glisser-déposer (fenêtre maximisée) : fenêtre déplacée", window_workspace("Left pane") == empty, window_workspace("Left pane"))
        sc_max_after = (work / "qs.log").read_text().count("Ending recording due to screencopy failure")
        check("glisser-déposer (fenêtre maximisée, animations) : aucune coupure screencopy",
              sc_max_after == sc_max_before, f"{sc_max_after - sc_max_before} coupure(s)")
        key("esc"); time.sleep(.3)
        # Hyprland : fenêtre pseudo-tuilée (Super+P) seule sur son espace — pas étirée sur toute la miniature.
        c("dispatch", 'hl.dsp.focus({ window = "title:Left pane" })')
        if fullscreen_mode("Left pane") == 1:
            c("dispatch", 'hl.dsp.window.fullscreen({ mode = "maximized" })'); time.sleep(.2)
        c("dispatch", 'hl.dsp.window.pseudo()')
        c("dispatch", 'hl.dsp.window.resize({ exact = true, x = 400, y = 300 })'); time.sleep(.4)
        ipc("overview", "open"); time.sleep(.8)
        dp = view()
        p_win = next(w for w in dp["windows"] if w["title"] == "Left pane")
        p_ws = next(w for w in dp["workspaces"] if w["number"] == empty)
        check("fenêtre pseudo-tuilée : pas étirée sur toute la miniature",
              p_win["width"] < 0.7 * p_ws["width"] and p_win["height"] < 0.7 * p_ws["height"],
              f"win={round(p_win['width'])}x{round(p_win['height'])} ws={round(p_ws['width'])}x{round(p_ws['height'])}")
        key("esc"); time.sleep(.3)
        c("dispatch", 'hl.dsp.window.pseudo()'); time.sleep(.2)

    # Sway : espace déplacé à la main sur un autre écran (outs[1] passe de 3 à 4 espaces → 2×2 par colonnes).
    if kind == "sway":
        focus_workspace(second)
        c(f"move workspace to output {outs[1]}"); time.sleep(.3)
        ipc("overview", "open"); time.sleep(.8)
        data = view()
        ws = {w["number"]: w for w in data["workspaces"]}
        moved_ok = (ws[1]["x"] == ws[2]["x"]
                    and ws[3]["x"] == ws[4]["x"] == ws[1]["x"] + ws[1]["width"] + 24
                    and ws[1]["y"] == ws[3]["y"] and ws[2]["y"] == ws[4]["y"]
                    and ws[5]["x"] < ws[1]["x"] < ws[4]["x"] < ws[7]["x"]
                    and data["columns"][1]["x"] == ws[1]["x"]
                    and abs(data["columns"][1]["width"] - (2 * ws[1]["width"] + 24)) <= 1
                    and data["headerY"] > 120
                    and 0 < ws[1]["y"] - data["headerY"] < 60)
        check(f"espace {second} déplacé : groupe central en 2×2 par colonnes, centrage vertical et en-tête Center", moved_ok,
              f"headerY={data['headerY']} cols={data['columns']} ws={ {n: (ws[n]['x'], ws[n]['y'], ws[n]['width']) for n in (5, 1, 2, 3, 4, 7)} }")
        check(f"espace {second} déplacé : fenêtre présente", any(w["title"] == "Outlook Inbox" for w in data["windows"]))
        key("esc"); time.sleep(.3)

        # Mosaïque 2 écrans (6 / 3, comme le laptop branché à un écran externe) : 2×3 par colonnes + 1×3.
        c(f"output {outs[2]} disable")
        c(f"output {outs[0]} mode 2560x1440 scale 1 pos 0 0")
        c(f"output {outs[1]} mode 1920x1200 scale 1 pos 2560 0")
        until(lambda: len(json.loads(ipc("outputs", "blocks"))) == 2, 10)
        time.sleep(.8)
        layout = {o["name"]: o["rect"] for o in json.loads(c("-r", "-t", "get_outputs")) if o.get("active")}
        box = (min(r["x"] for r in layout.values()), min(r["y"] for r in layout.values()))
        extent = (max(r["x"] + r["width"] for r in layout.values()) - box[0], max(r["y"] + r["height"] for r in layout.values()) - box[1])
        c('[title="^Outlook Inbox"] move container to workspace number 6')
        time.sleep(.3)   # laisser Outputs.correctCreated placer le nouvel espace 6 avant le déplacement manuel
        c(f"workspace number 6; move workspace to output {outs[0]}; workspace number 1"); time.sleep(.5)
        ipc("overview", "open"); time.sleep(.8)
        shoot("two-6-3")
        d63 = view()
        ws63 = {w["number"]: w for w in d63["workspaces"]}
        w_l, h_l = ws63[1]["width"], ws63[1]["height"]
        ok63 = (len(d63["columns"]) == 2
                and [col["label"] for col in d63["columns"]] == ["Left", "Right"]
                and ws63[1]["x"] == ws63[2]["x"] == ws63[3]["x"]
                and ws63[4]["x"] == ws63[5]["x"] == ws63[6]["x"] == ws63[1]["x"] + w_l + 24
                and ws63[1]["y"] == ws63[4]["y"] and ws63[2]["y"] == ws63[5]["y"] and ws63[3]["y"] == ws63[6]["y"]
                and ws63[2]["y"] - (ws63[1]["y"] + h_l) == 24
                and ws63[7]["x"] == ws63[8]["x"] == ws63[9]["x"]
                and ws63[7]["x"] - (ws63[4]["x"] + w_l) == 40
                and ws63[7]["y"] == ws63[1]["y"]
                and d63["columns"][0]["x"] == ws63[1]["x"]
                and abs(d63["columns"][0]["width"] - (2 * w_l + 24)) <= 1
                and 0 < ws63[1]["y"] - d63["headerY"] < 60)
        check("2 écrans (6/3) : 2×3 par colonnes + 1×3 et en-tête LEFT centré", ok63,
              f"cols={d63['columns']} headerY={d63['headerY']} ws={[(n, ws63[n]['x'], ws63[n]['y'], ws63[n]['width'], ws63[n]['height']) for n in range(1, 10)]}")
        key("esc"); time.sleep(.3)

        # Écran secondaire sans aucun espace 1–9 placé (k = 0) : pas de NaN ni de miniature dégénérée.
        for n, title in ((7, "Notes beta"), (8, "Left pane"), (9, "Windows 11 on QEMU")):
            c(f'[title="^{title}"] move container to workspace number {n}')
        time.sleep(.3)   # laisser Outputs.correctCreated traiter les créations avant les déplacements manuels
        # Garder un espace non vide hors 1–9 (10) sur outs[1] pour que Sway ne crée pas de bouche-trou dans 1–9 en le vidant.
        c(f"focus output {outs[1]}; workspace number 10")
        c('[title="^Terminal alpha"] move container to workspace number 10')
        for n in (7, 8, 9):
            c(f"workspace number {n}; move workspace to output {outs[0]}")
        c("workspace number 1"); time.sleep(.5)
        ipc("overview", "open"); time.sleep(.8)
        d0 = view()
        ws0 = {w["number"]: w for w in d0["workspaces"]}
        w0, h0 = ws0[1]["width"], ws0[1]["height"]
        ok0 = (all(workspace_output(n) == outs[0] for n in (7, 8, 9))
               and len(d0["workspaces"]) == 9 and len(d0["columns"]) == 1
               and h0 > 360
               and ws0[1]["x"] == ws0[2]["x"] == ws0[3]["x"]
               and ws0[4]["x"] == ws0[5]["x"] == ws0[6]["x"] == ws0[1]["x"] + w0 + 24
               and ws0[7]["x"] == ws0[8]["x"] == ws0[9]["x"] == ws0[4]["x"] + w0 + 24
               and ws0[1]["y"] == ws0[4]["y"] == ws0[7]["y"]
               and ws0[2]["y"] == ws0[5]["y"] == ws0[8]["y"] == ws0[1]["y"] + h0 + 24
               and ws0[3]["y"] == ws0[6]["y"] == ws0[9]["y"] == ws0[2]["y"] + h0 + 24
               and d0["columns"][0]["x"] == ws0[1]["x"]
               and abs(d0["columns"][0]["width"] - (3 * w0 + 48)) <= 1)
        check("écran secondaire à 0 espace : aucune colonne fantôme, grille 3×3 pleine échelle", ok0,
              f"cols={d0['columns']} w0={w0} h0={h0} outs={ {n: workspace_output(n) for n in (7, 8, 9)} }")
        key("esc"); time.sleep(.3)
        c('[title="^Terminal alpha"] move container to workspace number 1'); time.sleep(.2)

        # Mosaïque 1 écran (1920×1200, 9 espaces) : grille 3×3 par colonnes, pas d'en-tête, centrage et glisser-déposer.
        c(f"output {outs[0]} disable")
        until(lambda: len(json.loads(ipc("outputs", "blocks"))) == 1, 10)
        time.sleep(.8)
        layout = {o["name"]: o["rect"] for o in json.loads(c("-r", "-t", "get_outputs")) if o.get("active")}
        box = (min(r["x"] for r in layout.values()), min(r["y"] for r in layout.values()))
        extent = (max(r["x"] + r["width"] for r in layout.values()) - box[0], max(r["y"] + r["height"] for r in layout.values()) - box[1])
        c("workspace number 1"); time.sleep(.3)
        ipc("overview", "open"); time.sleep(.8)
        shoot("single")
        d1 = view()
        ws1 = {w["number"]: w for w in d1["workspaces"]}
        w_s, h_s = ws1[1]["width"], ws1[1]["height"]
        ok1 = (len(d1["columns"]) == 1 and d1["columns"][0]["label"] == ""
               and h_s > 250
               and ws1[1]["x"] == ws1[2]["x"] == ws1[3]["x"]
               and ws1[4]["x"] == ws1[5]["x"] == ws1[6]["x"] == ws1[1]["x"] + w_s + 24
               and ws1[7]["x"] == ws1[8]["x"] == ws1[9]["x"] == ws1[4]["x"] + w_s + 24
               and ws1[1]["y"] == ws1[4]["y"] == ws1[7]["y"]
               and ws1[2]["y"] == ws1[5]["y"] == ws1[8]["y"] == ws1[1]["y"] + h_s + 24
               and ws1[3]["y"] == ws1[6]["y"] == ws1[9]["y"] == ws1[2]["y"] + h_s + 24
               and abs((ws1[1]["x"] + 3 * w_s + 48) + ws1[1]["x"] - 1920) <= 2
               and ws1[1]["y"] >= 120 and ws1[3]["y"] + h_s <= 1200 - 48)
        check("1 écran (9 espaces) : mosaïque 3×3 par colonnes, grandes miniatures et centrée", ok1,
              f"cols={d1['columns']} w={w_s} h={h_s} ws={[(n, ws1[n]['x'], ws1[n]['y']) for n in range(1, 10)]}")
        src1 = next(w for w in d1["windows"] if w["title"] == "Terminal alpha")
        dst1 = ws1[5]
        drag(src1["cx"], src1["cy"], dst1["cx"], dst1["cy"])
        check("1 écran (3×3) : glisser-déposer entre colonnes", window_workspace("Terminal alpha") == 5 and is_open(),
              f"ws={window_workspace('Terminal alpha')} open={is_open()}")
        key("esc"); time.sleep(.3)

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
