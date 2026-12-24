#!/usr/bin/env python3
"""Déploiement idempotent et réversible du serveur Multiroom (Snapcast + AirPlay 2) sur Arch Linux.

Lit ses paramètres machine dans `hosts/multiroom-host.local.json` (hors Git) et génère les fichiers
PipeWire, WirePlumber, Snapcast, Shairport-Sync, systemd utilisateur et `/etc` depuis `dotfiles/multiroom/`.

Usage :
  multiroom-setup.py [--config FICHIER] [--dry-run] [--user-only|--system-only]
                     [--no-start|--activate-only] [--root DIR] [--home DIR]
                     [--runtime-dir DIR] {install|uninstall|status}
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Callable, Mapping

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO / "hosts/multiroom-host.local.json"
DEFAULT_CONFLICT = REPO / "hosts/multiroom-server.local"
DEFAULT_TEMPLATES = REPO / "dotfiles/multiroom"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_MISSING_PREREQS = 3

SINK_RE = re.compile(r"^[A-Za-z0-9._:@+-]{1,128}$")
HOST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
IFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
SERVICE_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,128}\.service$")
NAME_BAD_RE = re.compile(r'[\x00-\x1f\x7f"\\;]')
PLACEHOLDER_RE = re.compile(r"@@[A-Z0-9_]+@@")

TOP_KEYS = frozenset({"localSink", "hostId", "remoteIp", "waitService", "airplay"})
AIRPLAY_KEYS = frozenset({
    "enabled",
    "name",
    "interface",
    "port",
    "allowSessionInterruption",
    "sessionTimeout",
    "logVerbosity",
    "tcpRetries2",
})

KEEP_EMPTY_USER_DIRS = frozenset({
    ".config",
    ".config/pipewire",
    ".config/pipewire/pipewire.conf.d",
    ".config/pipewire/client.conf.d",
    ".config/pipewire/pipewire-pulse.conf.d",
    ".config/wireplumber",
    ".config/wireplumber/wireplumber.conf.d",
    ".config/systemd",
    ".config/systemd/user",
    ".local",
    ".local/state",
    ".local/state/qs-desktop",
})

KEEP_EMPTY_SYSTEM_DIRS = frozenset({
    "etc",
    "etc/avahi",
    "etc/sysctl.d",
    "etc/systemd",
    "etc/systemd/system",
    "etc/systemd/resolved.conf.d",
    "var",
    "var/lib",
    "var/lib/qs-desktop",
})

SYSTEM_UNITS = ("avahi-daemon.service", "nqptp.service")


class ConfigError(ValueError):
    """Erreur de lecture ou de validation du fichier de configuration multiroom."""


class SetupError(RuntimeError):
    """Erreur d'exécution ou de sécurité lors du déploiement multiroom."""


@dataclass(frozen=True)
class AirplayConfig:
    enabled: bool = False
    name: str = "Multiroom"
    interface: str | None = None
    port: int = 7002
    allow_session_interruption: bool = False
    session_timeout: int = 60
    log_verbosity: int = 1
    tcp_retries2: int = 7


@dataclass(frozen=True)
class HostConfig:
    local_sink: str | None = None
    host_id: str | None = None
    remote_ip: str | None = None
    wait_service: str | None = None
    airplay: AirplayConfig = AirplayConfig()


def _require_bool(val: object, field: str) -> bool:
    if type(val) is not bool:
        raise ConfigError(f"{field} doit être un booléen")
    return val


def _require_int(val: object, field: str, lo: int, hi: int) -> int:
    if type(val) is not int or not (lo <= val <= hi):
        raise ConfigError(f"{field} doit être un entier entre {lo} et {hi}")
    return val


def _require_str(val: object, field: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(val, str) or not pattern.fullmatch(val):
        raise ConfigError(f"{field} invalide")
    return val


def _validate_ipv4(val: object, field: str) -> str:
    if not isinstance(val, str):
        raise ConfigError(f"{field} doit être une adresse IPv4")
    try:
        addr = ipaddress.IPv4Address(val)
    except ValueError as exc:
        raise ConfigError(f"{field} n'est pas une adresse IPv4 valide") from exc
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
        raise ConfigError(f"{field} doit être une adresse IPv4 unicast non loopback")
    return str(addr)


def load_config(path: Path) -> HostConfig:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Impossible de lire {path} : {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("La configuration multiroom doit être un objet JSON")
    unknown = set(raw) - TOP_KEYS
    if unknown:
        raise ConfigError(f"Clé(s) inconnue(s) : {', '.join(sorted(unknown))}")

    local_sink_raw = raw.get("localSink")
    host_id_raw = raw.get("hostId")
    if local_sink_raw is None or local_sink_raw == "":
        local_sink = None
        if host_id_raw is not None and host_id_raw != "":
            host_id = _require_str(host_id_raw, "hostId", HOST_ID_RE)
        else:
            host_id = None
    else:
        local_sink = _require_str(local_sink_raw, "localSink", SINK_RE)
        if host_id_raw is None or host_id_raw == "":
            raise ConfigError("hostId est obligatoire lorsque localSink est défini")
        host_id = _require_str(host_id_raw, "hostId", HOST_ID_RE)

    remote_ip_raw = raw.get("remoteIp")
    wait_service_raw = raw.get("waitService")
    if remote_ip_raw is None or remote_ip_raw == "":
        remote_ip = None
        wait_service = None
    else:
        remote_ip = _validate_ipv4(remote_ip_raw, "remoteIp")
        if "waitService" not in raw:
            wait_service = "zerotier-one.service"
        elif wait_service_raw is None or wait_service_raw == "":
            wait_service = None
        else:
            wait_service = _require_str(wait_service_raw, "waitService", SERVICE_RE)

    ap_raw = raw.get("airplay")
    if ap_raw is None:
        airplay = AirplayConfig(enabled=False)
    else:
        if not isinstance(ap_raw, dict):
            raise ConfigError("airplay doit être un objet JSON")
        unknown_ap = set(ap_raw) - AIRPLAY_KEYS
        if unknown_ap:
            raise ConfigError(f"Clé(s) airplay inconnue(s) : {', '.join(sorted(unknown_ap))}")
        enabled = _require_bool(ap_raw.get("enabled", False), "airplay.enabled")
        name_raw = ap_raw.get("name", "Multiroom")
        if not isinstance(name_raw, str) or not (1 <= len(name_raw.strip()) <= 50) or NAME_BAD_RE.search(name_raw):
            raise ConfigError("airplay.name invalide (1–50 caractères imprimables sans guillemet ni point-virgule)")
        name = name_raw.strip()
        iface_raw = ap_raw.get("interface")
        if enabled:
            if iface_raw is None or iface_raw == "":
                raise ConfigError("airplay.interface est obligatoire lorsque airplay.enabled est vrai")
            iface = _require_str(iface_raw, "airplay.interface", IFACE_RE)
        elif iface_raw is None or iface_raw == "":
            iface = None
        else:
            iface = _require_str(iface_raw, "airplay.interface", IFACE_RE)
        port = _require_int(ap_raw.get("port", 7002), "airplay.port", 1024, 65535)
        allow_int = _require_bool(ap_raw.get("allowSessionInterruption", False), "airplay.allowSessionInterruption")
        timeout_raw = ap_raw.get("sessionTimeout", 60)
        if type(timeout_raw) is not int or (timeout_raw != 0 and not (60 <= timeout_raw <= 3600)):
            raise ConfigError("airplay.sessionTimeout doit valoir 0 ou un entier entre 60 et 3600")
        verbosity = _require_int(ap_raw.get("logVerbosity", 1), "airplay.logVerbosity", 0, 3)
        tcp_retries2 = _require_int(ap_raw.get("tcpRetries2", 7), "airplay.tcpRetries2", 5, 15)
        airplay = AirplayConfig(
            enabled=enabled,
            name=name,
            interface=iface,
            port=port,
            allow_session_interruption=allow_int,
            session_timeout=timeout_raw,
            log_verbosity=verbosity,
            tcp_retries2=tcp_retries2,
        )

    return HostConfig(
        local_sink=local_sink,
        host_id=host_id,
        remote_ip=remote_ip,
        wait_service=wait_service,
        airplay=airplay,
    )


def _render_template(text: str, replacements: Mapping[str, str], flags: Mapping[str, bool]) -> str:
    out_lines: list[str] = []
    stack: list[tuple[str, bool]] = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("@@IF_") and stripped.endswith("@@"):
            name = stripped[5:-2]
            if name not in flags:
                raise ConfigError(f"Condition de gabarit inconnue : {name}")
            stack.append((name, bool(flags[name])))
            continue
        if stripped.startswith("@@ENDIF_") and stripped.endswith("@@"):
            name = stripped[8:-2]
            if not stack or stack[-1][0] != name:
                raise ConfigError(f"Balise @@ENDIF_{name}@@ inattendue")
            stack.pop()
            continue
        if all(active for _, active in stack):
            out_lines.append(line)
    if stack:
        raise ConfigError(f"Balise @@IF_{stack[-1][0]}@@ non fermée")
    rendered = "".join(out_lines)
    for key, value in replacements.items():
        rendered = rendered.replace(f"@@{key}@@", value)
    leftover = PLACEHOLDER_RE.findall(rendered)
    if leftover:
        raise ConfigError(f"Marqueur(s) non remplacé(s) : {', '.join(sorted(set(leftover)))}")
    return rendered


def _read_tpl(templates_dir: Path, rel: str) -> str:
    return (templates_dir / rel).read_text(encoding="utf-8")


def desired_user_units(cfg: HostConfig) -> list[str]:
    units = ["snapserver.service"]
    if cfg.local_sink:
        units.append("snapclient.service")
    if cfg.airplay.enabled:
        units.append("shairport-sync.service")
    if cfg.remote_ip:
        units.append("pipewire-pulse-multiroom.socket")
    return units


def render_user_files(
    cfg: HostConfig,
    home: Path,
    runtime_dir: Path,
    templates_dir: Path = DEFAULT_TEMPLATES,
) -> dict[str, str]:
    fifo_path = str(runtime_dir / "snapfifo")
    data_dir = str(home / ".local/share/snapserver")
    coverart_dir = str(home / ".cache/shairport-sync/coverart")
    wants_list = desired_user_units(cfg)[1:]
    wants_extra = (" " + " ".join(wants_list)) if wants_list else ""
    wait_guard = (
        f"systemctl --system is-enabled --quiet {cfg.wait_service} || exit 0; "
        if cfg.wait_service
        else ""
    )

    flags = {
        "LOCAL_SINK": cfg.local_sink is not None,
        "AIRPLAY": cfg.airplay.enabled,
        "REMOTE_IP": cfg.remote_ip is not None,
    }
    repl = {
        "FIFO_PATH": fifo_path,
        "DATA_DIR": data_dir,
        "COVERART_CACHE_DIR": coverart_dir,
        "LOCAL_SINK": cfg.local_sink or "",
        "HOST_ID": cfg.host_id or "",
        "REMOTE_IP": cfg.remote_ip or "",
        "WANTS_EXTRA": wants_extra,
        "WAIT_SERVICE_GUARD": wait_guard,
        "AIRPLAY_NAME": cfg.airplay.name,
        "AIRPLAY_INTERFACE": cfg.airplay.interface or "",
        "AIRPLAY_PORT": str(cfg.airplay.port),
        "ALLOW_INTERRUPTION": "yes" if cfg.airplay.allow_session_interruption else "no",
        "SESSION_TIMEOUT": str(cfg.airplay.session_timeout),
        "LOG_VERBOSITY": str(cfg.airplay.log_verbosity),
        "TCP_RETRIES2": str(cfg.airplay.tcp_retries2),
    }

    files: dict[str, str] = {
        ".config/pipewire/pipewire.conf.d/60-snapcast-fifo.conf": _render_template(
            _read_tpl(templates_dir, "pipewire/60-snapcast-fifo.conf.in"), repl, flags
        ),
        ".config/snapcast/snapserver.conf": _render_template(
            _read_tpl(templates_dir, "snapcast/snapserver.conf.in"), repl, flags
        ),
        ".config/systemd/user/snapserver.service": _render_template(
            _read_tpl(templates_dir, "systemd-user/snapserver.service.in"), repl, flags
        ),
    }

    if cfg.local_sink or cfg.airplay.enabled:
        files[".config/pipewire/client.conf.d/60-multiroom.conf"] = _render_template(
            _read_tpl(templates_dir, "pipewire/60-multiroom.conf.in"), repl, flags
        )

    if cfg.local_sink:
        files[".config/systemd/user/snapclient.service"] = _render_template(
            _read_tpl(templates_dir, "systemd-user/snapclient.service.in"), repl, flags
        )

    if cfg.remote_ip:
        files[".config/pipewire/pipewire-pulse.conf.d/65-tcp-hardening.conf"] = _read_tpl(
            templates_dir, "pipewire-pulse/65-tcp-hardening.conf"
        )
        files[".config/wireplumber/wireplumber.conf.d/65-tcp-multiroom-access.conf"] = _read_tpl(
            templates_dir, "wireplumber/65-tcp-multiroom-access.conf"
        )
        files[".config/systemd/user/pipewire-pulse-multiroom.socket"] = _render_template(
            _read_tpl(templates_dir, "systemd-user/pipewire-pulse-multiroom.socket.in"), repl, flags
        )
        files[".config/systemd/user/pipewire-pulse-multiroom.service"] = _read_tpl(
            templates_dir, "systemd-user/pipewire-pulse-multiroom.service"
        )

    if cfg.airplay.enabled:
        files[".config/shairport-sync/shairport-sync.conf"] = _render_template(
            _read_tpl(templates_dir, "shairport-sync/shairport-sync.conf.in"), repl, flags
        )
        files[".config/systemd/user/shairport-sync.service.d/10-multiroom.conf"] = _read_tpl(
            templates_dir, "systemd-user/shairport-sync.service.d/10-multiroom.conf"
        )

    return files


def render_system_files(
    cfg: HostConfig,
    templates_dir: Path = DEFAULT_TEMPLATES,
) -> dict[str, str]:
    if not cfg.airplay.enabled:
        return {}
    repl = {"TCP_RETRIES2": str(cfg.airplay.tcp_retries2)}
    return {
        "etc/systemd/system/nqptp.service.d/10-restart.conf": _read_tpl(
            templates_dir, "system/nqptp.service.d/10-restart.conf"
        ),
        "etc/sysctl.d/99-airplay-tcp.conf": _render_template(
            _read_tpl(templates_dir, "system/99-airplay-tcp.conf.in"), repl, {}
        ),
        "etc/systemd/resolved.conf.d/10-no-mdns.conf": _read_tpl(
            templates_dir, "system/10-no-mdns.conf"
        ),
    }


def _set_ini_key(text: str, section: str, key: str, value: str) -> str:
    lines = text.splitlines(keepends=True)
    sec_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    active_re = re.compile(rf"^\s*{re.escape(key)}\s*=")
    commented_re = re.compile(rf"^\s*#\s*{re.escape(key)}\s*=")
    target_line = f"{key}={value}\n"

    sec_start = None
    sec_end = len(lines)
    for idx, line in enumerate(lines):
        m = sec_re.match(line)
        if m:
            if sec_start is not None:
                sec_end = idx
                break
            if m.group(1).strip() == section:
                sec_start = idx

    if sec_start is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        if lines and lines[-1].strip():
            lines.append("\n")
        lines.append(f"[{section}]\n")
        lines.append(target_line)
        return "".join(lines)

    for idx in range(sec_start + 1, sec_end):
        if active_re.match(lines[idx]):
            lines[idx] = target_line
            return "".join(lines)

    for idx in range(sec_start + 1, sec_end):
        if commented_re.match(lines[idx]):
            lines[idx] = target_line
            return "".join(lines)

    insert_at = sec_end
    while insert_at > sec_start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
        lines[insert_at - 1] += "\n"
    lines.insert(insert_at, target_line)
    return "".join(lines)


def patch_avahi_conf(text: str) -> str:
    out = _set_ini_key(text, "server", "use-ipv6", "no")
    out = _set_ini_key(out, "publish", "publish-aaaa-on-ipv4", "no")
    return out


# --- Prérequis, sécurité fichiers et registre d'état ------------------------------------------------------------------


def check_prereqs(
    cfg: HostConfig,
    root: Path = Path("/"),
    scope: str = "all",
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    missing: list[str] = []

    def need_bin(binary: str, hint: str) -> None:
        if not which(binary):
            missing.append(f"{binary} ({hint})")

    def need_file(rel: str, hint: str) -> None:
        if not (root / rel).is_file():
            missing.append(f"/{rel} ({hint})")

    if scope in ("all", "user"):
        need_bin("snapserver", "AUR : paru -S snapcast")
        need_bin("pipewire", "pacman -S pipewire")
        need_file("usr/lib/pipewire-0.3/libpipewire-module-pipe-tunnel.so", "pacman -S pipewire")
        need_bin("wireplumber", "pacman -S wireplumber")
        if cfg.local_sink:
            need_bin("snapclient", "AUR : paru -S snapcast")
        if cfg.remote_ip:
            need_bin("pipewire-pulse", "pacman -S pipewire-pulse")
            need_file("usr/lib/systemd/systemd-socket-proxyd", "systemd")
        if cfg.airplay.enabled:
            need_bin("shairport-sync", "pacman -S shairport-sync")
            need_file("usr/lib/systemd/user/shairport-sync.service", "pacman -S shairport-sync")
            need_bin("nqptp", "pacman -S nqptp")
            need_bin("avahi-daemon", "pacman -S avahi")

    if scope in ("all", "system") and cfg.airplay.enabled:
        need_bin("avahi-daemon", "pacman -S avahi")
        need_file("etc/avahi/avahi-daemon.conf", "pacman -S avahi")
        need_bin("nqptp", "pacman -S nqptp")
        need_bin("shairport-sync", "pacman -S shairport-sync")

    return list(dict.fromkeys(missing))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _assert_no_symlink(path: Path, boundary: Path) -> None:
    try:
        rel = path.relative_to(boundary)
    except ValueError as exc:
        raise SetupError(f"Chemin hors périmètre {boundary} : {path}") from exc
    cur = boundary
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise SetupError(f"Lien symbolique refusé : {cur}")


def _atomic_write(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _load_state(path: Path, boundary: Path, default: dict) -> dict:
    _assert_no_symlink(path, boundary)
    if not path.exists():
        return json.loads(json.dumps(default))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SetupError(f"Registre d'état corrompu ({path}) : {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise SetupError(f"Format de registre d'état invalide ({path})")
    return data


def _save_state(path: Path, boundary: Path, state: dict, mode: int = 0o600) -> None:
    _assert_no_symlink(path, boundary)
    _atomic_write(path, (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8"), mode)


def _remove_empty_dirs(start: Path, boundary: Path, keep: frozenset[str]) -> None:
    cur = start
    while cur != boundary:
        try:
            rel = cur.relative_to(boundary).as_posix()
        except ValueError:
            break
        if rel in keep:
            break
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def _side_copy(target: Path, suffix: str, boundary: Path) -> Path:
    dest = target.with_name(f"{target.name}.{suffix}")
    _assert_no_symlink(dest, boundary)
    _atomic_write(dest, target.read_bytes(), target.stat().st_mode & 0o777)
    return dest


def _sync_managed_files(
    base: Path,
    desired: Mapping[str, str],
    prev_files: Mapping[str, str],
    keep_dirs: frozenset[str],
    dry_run: bool,
    stamp: str,
) -> tuple[dict[str, str], set[str], set[str]]:
    # Contrôle préalable de tous les chemins avant toute écriture ou suppression.
    for rel in set(desired) | set(prev_files):
        _assert_no_symlink(base / rel, base)

    new_files: dict[str, str] = {}
    changed: set[str] = set()
    removed: set[str] = set()

    for rel in sorted(desired):
        target = base / rel
        raw = desired[rel].encode("utf-8")
        digest = _sha256_bytes(raw)
        if target.exists() and not target.is_file():
            raise SetupError(f"Cible non régulière refusée : {target}")
        if target.is_file() and target.read_bytes() == raw:
            print(f"= {target}")
            new_files[rel] = digest
            continue
        changed.add(rel)
        print(f"+ {target}")
        if not dry_run:
            if target.is_file():
                cur_hash = _sha256_bytes(target.read_bytes())
                if rel not in prev_files or prev_files[rel] != cur_hash:
                    bak = _side_copy(target, f"bak-{stamp}", base)
                    print(f"  sauvegarde : {bak}")
            _atomic_write(target, raw, 0o644)
        new_files[rel] = digest

    for rel in sorted(set(prev_files) - set(desired)):
        target = base / rel
        removed.add(rel)
        print(f"- {target}")
        if not dry_run and target.exists():
            if not target.is_file():
                raise SetupError(f"Cible non régulière refusée : {target}")
            cur_hash = _sha256_bytes(target.read_bytes())
            if cur_hash != prev_files[rel]:
                saved = _side_copy(target, f"uninstall-{stamp}", base)
                print(f"  modifications gardées : {saved}")
            target.unlink()
            _remove_empty_dirs(target.parent, base, keep_dirs)

    return new_files, changed, removed


def _default_runner(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def _user_state_dir(home: Path, explicit_home: bool) -> Path:
    if explicit_home:
        return home / ".local/state/qs-desktop/multiroom"
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state) / "qs-desktop/multiroom"
    return home / ".local/state/qs-desktop/multiroom"


def _system_state_dir(root: Path) -> Path:
    return root / "var/lib/qs-desktop/multiroom"


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# --- Phase système (/etc + avahi-daemon / nqptp / sysctl / systemd-resolved) -----------------------------------------


def apply_system(
    cfg: HostConfig,
    root: Path = Path("/"),
    templates_dir: Path = DEFAULT_TEMPLATES,
    dry_run: bool = False,
    apply_runtime: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] = _default_runner,
) -> bool:
    state_dir = _system_state_dir(root)
    state_path = state_dir / "state.json"
    _assert_no_symlink(state_dir, root)
    state = _load_state(state_path, root, {"version": 1, "files": {}, "avahi": None, "units": {}})

    if not cfg.airplay.enabled:
        if state_path.exists():
            return uninstall_system(root=root, dry_run=dry_run, apply_runtime=apply_runtime, runner=runner)
        print("= système : AirPlay désactivé, rien à configurer")
        return False

    stamp = _stamp()
    avahi_conf = root / "etc/avahi/avahi-daemon.conf"
    backup_dir = state_dir / "backups"
    backup_file = backup_dir / "avahi-daemon.conf.orig"
    _assert_no_symlink(avahi_conf, root)
    _assert_no_symlink(backup_dir, root)
    _assert_no_symlink(backup_file, root)
    if not avahi_conf.is_file():
        raise SetupError(f"{avahi_conf} introuvable (paquet avahi requis)")

    desired = render_system_files(cfg, templates_dir)
    prev_files: dict[str, str] = dict(state.get("files") or {})
    new_files, changed, removed = _sync_managed_files(
        root, desired, prev_files, KEEP_EMPTY_SYSTEM_DIRS, dry_run, stamp
    )

    cur_avahi = avahi_conf.read_text(encoding="utf-8")
    patched_avahi = patch_avahi_conf(cur_avahi)
    avahi_changed = patched_avahi != cur_avahi
    if avahi_changed:
        print(f"+ {avahi_conf} (use-ipv6=no, publish-aaaa-on-ipv4=no)")
    else:
        print(f"= {avahi_conf}")

    avahi_state = dict(state.get("avahi") or {})
    units_state: dict[str, dict[str, bool]] = {k: dict(v) for k, v in (state.get("units") or {}).items()}
    newly_managed_units: list[str] = []

    if not dry_run:
        if not avahi_state.get("backup"):
            backup_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write(backup_file, cur_avahi.encode("utf-8"), 0o644)
            avahi_state["backup"] = backup_file.name
        if avahi_changed:
            _atomic_write(avahi_conf, patched_avahi.encode("utf-8"), 0o644)
        avahi_state["patched"] = True
        avahi_state["patched_sha256"] = _sha256_bytes(patched_avahi.encode("utf-8"))

        if apply_runtime:
            for unit in SYSTEM_UNITS:
                if unit not in units_state:
                    was_enabled = runner(["systemctl", "is-enabled", "--quiet", unit], check=False).returncode == 0
                    was_active = runner(["systemctl", "is-active", "--quiet", unit], check=False).returncode == 0
                    units_state[unit] = {"was_enabled": was_enabled, "was_active": was_active}
                    newly_managed_units.append(unit)

        new_state = {
            "version": 1,
            "files": new_files,
            "avahi": avahi_state,
            "units": units_state,
        }
        _save_state(state_path, root, new_state, mode=0o644)

        if apply_runtime:
            if "etc/sysctl.d/99-airplay-tcp.conf" in changed:
                runner(["sysctl", "-p", str(root / "etc/sysctl.d/99-airplay-tcp.conf")], check=True)
            if "etc/systemd/system/nqptp.service.d/10-restart.conf" in changed:
                runner(["systemctl", "daemon-reload"], check=True)
            if "etc/systemd/resolved.conf.d/10-no-mdns.conf" in changed:
                runner(["systemctl", "restart", "systemd-resolved.service"], check=True)
            for unit in SYSTEM_UNITS:
                needs_enable = unit in newly_managed_units or (
                    runner(["systemctl", "is-enabled", "--quiet", unit], check=False).returncode != 0
                    or runner(["systemctl", "is-active", "--quiet", unit], check=False).returncode != 0
                )
                if needs_enable:
                    runner(["systemctl", "enable", "--now", unit], check=True)
            if avahi_changed or "etc/systemd/resolved.conf.d/10-no-mdns.conf" in changed:
                runner(["systemctl", "restart", "avahi-daemon.service"], check=True)
            if "etc/systemd/system/nqptp.service.d/10-restart.conf" in changed:
                runner(["systemctl", "restart", "nqptp.service"], check=True)

    return bool(changed or removed or avahi_changed)


def uninstall_system(
    root: Path = Path("/"),
    dry_run: bool = False,
    apply_runtime: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] = _default_runner,
) -> bool:
    state_dir = _system_state_dir(root)
    state_path = state_dir / "state.json"
    _assert_no_symlink(state_dir, root)
    if not state_path.exists():
        print("= système : aucune installation multiroom à retirer")
        return False

    stamp = _stamp()
    state = _load_state(state_path, root, {"version": 1, "files": {}, "avahi": None, "units": {}})
    prev_files: dict[str, str] = dict(state.get("files") or {})
    avahi_state = state.get("avahi") or {}
    units_state: dict[str, dict[str, bool]] = state.get("units") or {}
    avahi_conf = root / "etc/avahi/avahi-daemon.conf"
    backup_file = state_dir / "backups" / str(avahi_state.get("backup") or "avahi-daemon.conf.orig")
    _assert_no_symlink(avahi_conf, root)
    _assert_no_symlink(backup_file, root)

    _, _, removed = _sync_managed_files(root, {}, prev_files, KEEP_EMPTY_SYSTEM_DIRS, dry_run, stamp)

    avahi_restored = False
    if avahi_state.get("patched") and backup_file.is_file():
        orig_bytes = backup_file.read_bytes()
        if not avahi_conf.is_file() or avahi_conf.read_bytes() != orig_bytes:
            avahi_restored = True
            print(f"- {avahi_conf} (restauration d'origine)")
            if not dry_run:
                if avahi_conf.is_file():
                    cur_hash = _sha256_bytes(avahi_conf.read_bytes())
                    expected_hash = avahi_state.get("patched_sha256")
                    if expected_hash and cur_hash != expected_hash:
                        saved = _side_copy(avahi_conf, f"uninstall-{stamp}", root)
                        print(f"  modifications gardées : {saved}")
                _atomic_write(avahi_conf, orig_bytes, 0o644)

    if not dry_run:
        if apply_runtime:
            if "etc/systemd/system/nqptp.service.d/10-restart.conf" in removed:
                runner(["systemctl", "daemon-reload"], check=True)
            if "etc/sysctl.d/99-airplay-tcp.conf" in removed:
                runner(["sysctl", "--system"], check=False)
            if "etc/systemd/resolved.conf.d/10-no-mdns.conf" in removed:
                runner(["systemctl", "restart", "systemd-resolved.service"], check=False)
            for unit in reversed(SYSTEM_UNITS):
                meta = units_state.get(unit)
                if not meta:
                    continue
                if not meta.get("was_enabled", True):
                    runner(["systemctl", "disable", "--now", unit], check=False)
                elif not meta.get("was_active", True):
                    runner(["systemctl", "stop", unit], check=False)
                elif unit == "avahi-daemon.service" and (
                    avahi_restored or "etc/systemd/resolved.conf.d/10-no-mdns.conf" in removed
                ):
                    runner(["systemctl", "restart", unit], check=False)
                elif unit == "nqptp.service" and "etc/systemd/system/nqptp.service.d/10-restart.conf" in removed:
                    runner(["systemctl", "restart", unit], check=False)
        shutil.rmtree(state_dir, ignore_errors=False)

    return bool(removed or avahi_restored)


# --- Phase utilisateur (~/.config + systemd --user) ------------------------------------------------------------------


def _activate_user_units(
    desired_units: list[str],
    obsolete_units: list[str],
    changed: set[str],
    removed: set[str],
    activate_only: bool,
    runner: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    pw_prefixes = (
        ".config/pipewire/",
        ".config/wireplumber/",
    )
    pw_changed = any(r.startswith(pw_prefixes) for r in changed | removed)
    unit_changed = any(r.startswith(".config/systemd/user/") for r in changed | removed)

    if pw_changed:
        runner(["systemctl", "--user", "restart", "pipewire.service", "pipewire-pulse.service", "wireplumber.service"], check=True)

    if unit_changed or obsolete_units or activate_only:
        runner(["systemctl", "--user", "daemon-reload"], check=True)

    for unit in obsolete_units:
        runner(["systemctl", "--user", "disable", "--now", unit], check=False)
        if unit == "pipewire-pulse-multiroom.socket":
            runner(["systemctl", "--user", "stop", "pipewire-pulse-multiroom.service"], check=False)

    unit_triggers = {
        "snapserver.service": {".config/snapcast/snapserver.conf", ".config/systemd/user/snapserver.service"},
        "snapclient.service": {".config/systemd/user/snapclient.service", ".config/pipewire/client.conf.d/60-multiroom.conf"},
        "shairport-sync.service": {
            ".config/shairport-sync/shairport-sync.conf",
            ".config/systemd/user/shairport-sync.service.d/10-multiroom.conf",
            ".config/pipewire/client.conf.d/60-multiroom.conf",
        },
        "pipewire-pulse-multiroom.socket": {
            ".config/systemd/user/pipewire-pulse-multiroom.socket",
            ".config/systemd/user/pipewire-pulse-multiroom.service",
        },
    }

    for unit in desired_units:
        if runner(["systemctl", "--user", "is-enabled", "--quiet", unit], check=False).returncode != 0:
            runner(["systemctl", "--user", "enable", unit], check=True)
        needs_restart = pw_changed or bool(unit_triggers.get(unit, set()) & (changed | removed))
        if needs_restart:
            runner(["systemctl", "--user", "restart", unit], check=True)
        elif runner(["systemctl", "--user", "is-active", "--quiet", unit], check=False).returncode != 0:
            runner(["systemctl", "--user", "start", unit], check=True)


def apply_user(
    cfg: HostConfig,
    home: Path,
    runtime_dir: Path,
    explicit_home: bool = False,
    templates_dir: Path = DEFAULT_TEMPLATES,
    dry_run: bool = False,
    no_start: bool = False,
    activate_only: bool = False,
    apply_runtime: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] = _default_runner,
) -> bool:
    state_dir = _user_state_dir(home, explicit_home)
    state_boundary = home if explicit_home or str(state_dir).startswith(str(home)) else state_dir.parent
    state_path = state_dir / "state.json"
    _assert_no_symlink(state_dir, state_boundary)
    state = _load_state(state_path, state_boundary, {"version": 1, "files": {}, "units": []})

    units_want = desired_user_units(cfg)
    prev_units = list(state.get("units") or [])
    obsolete_units = [u for u in prev_units if u not in units_want]

    if activate_only:
        if apply_runtime and not dry_run:
            _activate_user_units(units_want, obsolete_units, set(), set(), True, runner)
            state["units"] = units_want
            _save_state(state_path, state_boundary, state, mode=0o600)
        return False

    stamp = _stamp()
    desired = render_user_files(cfg, home, runtime_dir, templates_dir)
    prev_files: dict[str, str] = dict(state.get("files") or {})
    new_files, changed, removed = _sync_managed_files(
        home, desired, prev_files, KEEP_EMPTY_USER_DIRS, dry_run, stamp
    )

    if not dry_run:
        new_state = {"version": 1, "files": new_files, "units": units_want}
        _save_state(state_path, state_boundary, new_state, mode=0o600)
        if apply_runtime and not no_start:
            _activate_user_units(units_want, obsolete_units, changed, removed, False, runner)

    return bool(changed or removed)


def uninstall_user(
    home: Path,
    explicit_home: bool = False,
    dry_run: bool = False,
    apply_runtime: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] = _default_runner,
) -> bool:
    state_dir = _user_state_dir(home, explicit_home)
    state_boundary = home if explicit_home or str(state_dir).startswith(str(home)) else state_dir.parent
    state_path = state_dir / "state.json"
    _assert_no_symlink(state_dir, state_boundary)
    if not state_path.exists():
        print("= utilisateur : aucune installation multiroom à retirer")
        return False

    stamp = _stamp()
    state = _load_state(state_path, state_boundary, {"version": 1, "files": {}, "units": []})
    prev_files: dict[str, str] = dict(state.get("files") or {})
    prev_units = list(state.get("units") or [])

    has_user_systemd = (
        apply_runtime
        and not dry_run
        and runner(["systemctl", "--user", "show-environment"], check=False).returncode == 0
    )
    if has_user_systemd:
        for unit in reversed(prev_units):
            runner(["systemctl", "--user", "disable", "--now", unit], check=False)
            if unit == "pipewire-pulse-multiroom.socket":
                runner(["systemctl", "--user", "stop", "pipewire-pulse-multiroom.service"], check=False)

    _, _, removed = _sync_managed_files(home, {}, prev_files, KEEP_EMPTY_USER_DIRS, dry_run, stamp)

    if not dry_run:
        if has_user_systemd:
            runner(["systemctl", "--user", "daemon-reload"], check=False)
            if any(r.startswith((".config/pipewire/", ".config/wireplumber/")) for r in removed):
                runner(["systemctl", "--user", "restart", "pipewire.service", "pipewire-pulse.service", "wireplumber.service"], check=False)
        shutil.rmtree(state_dir, ignore_errors=False)

    return bool(removed or prev_units)


# --- Sous-commande status ---------------------------------------------------------------------------------------------


def check_status(
    cfg: HostConfig,
    home: Path,
    root: Path,
    runtime_dir: Path,
    scope: str = "all",
    templates_dir: Path = DEFAULT_TEMPLATES,
) -> int:
    drifted = False
    if scope in ("all", "user"):
        for rel, expected in sorted(render_user_files(cfg, home, runtime_dir, templates_dir).items()):
            target = home / rel
            if not target.is_file():
                print(f"MISSING  {target}")
                drifted = True
            elif target.read_text(encoding="utf-8") != expected:
                print(f"DIFF     {target}")
                drifted = True
            else:
                print(f"OK       {target}")

    if scope in ("all", "system") and cfg.airplay.enabled:
        for rel, expected in sorted(render_system_files(cfg, templates_dir).items()):
            target = root / rel
            if not target.is_file():
                print(f"MISSING  {target}")
                drifted = True
            elif target.read_text(encoding="utf-8") != expected:
                print(f"DIFF     {target}")
                drifted = True
            else:
                print(f"OK       {target}")
        avahi_conf = root / "etc/avahi/avahi-daemon.conf"
        if not avahi_conf.is_file():
            print(f"MISSING  {avahi_conf}")
            drifted = True
        else:
            cur = avahi_conf.read_text(encoding="utf-8")
            if patch_avahi_conf(cur) != cur:
                print(f"DIFF     {avahi_conf}")
                drifted = True
            else:
                print(f"OK       {avahi_conf}")

    return EXIT_ERROR if drifted else EXIT_OK


# --- Point d'entrée CLI -----------------------------------------------------------------------------------------------


def _check_conflict(conflict_path: Path | None) -> None:
    if conflict_path is None:
        return
    if os.path.lexists(conflict_path):
        raise SetupError(
            f"Conflit détecté : {conflict_path} (tunnel client laptop) coexiste avec la config serveur hôte. "
            "Retirer l'un des deux fichiers pour éviter toute boucle audio."
        )


def _resolve_runtime_dir(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.resolve()
    env_rt = os.environ.get("XDG_RUNTIME_DIR")
    if env_rt:
        return Path(env_rt)
    return Path(f"/run/user/{os.getuid()}")


def _elevate_system(args: argparse.Namespace, config_path: Path, conflict_path: Path | None) -> int:
    cmd = [
        "sudo", "--", sys.executable, "-I", str(Path(__file__).resolve()),
        "--config", str(config_path.resolve()),
        "--conflict-file", str(conflict_path.resolve()) if conflict_path else "",
        "--system-only",
    ]
    if args.dry_run:
        cmd.append("--dry-run")
    cmd.append(args.action)
    return subprocess.call(cmd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--conflict-file", default=str(DEFAULT_CONFLICT))
    parser.add_argument("--dry-run", action="store_true")
    scope_group = parser.add_mutually_exclusive_group()
    scope_group.add_argument("--user-only", action="store_true")
    scope_group.add_argument("--system-only", action="store_true")
    act_group = parser.add_mutually_exclusive_group()
    act_group.add_argument("--no-start", action="store_true")
    act_group.add_argument("--activate-only", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("action", choices=("install", "uninstall", "status"))
    args = parser.parse_args(argv)

    staging_root = args.root is not None
    explicit_home = args.home is not None
    root = args.root.resolve() if staging_root else Path("/")
    if staging_root and root == Path("/"):
        parser.error("--root doit désigner un dossier isolé")
    home = args.home.resolve() if explicit_home else Path(os.environ.get("HOME") or Path.home()).resolve()
    runtime_dir = _resolve_runtime_dir(args.runtime_dir)
    scope = "user" if args.user_only else ("system" if args.system_only else "all")
    conflict_path = Path(args.conflict_file) if args.conflict_file else None
    run_sys_runtime = not staging_root
    run_user_runtime = not explicit_home and not staging_root

    if args.action == "uninstall":
        if scope in ("all", "user"):
            uninstall_user(home=home, explicit_home=explicit_home, dry_run=args.dry_run, apply_runtime=run_user_runtime)
        if scope in ("all", "system"):
            sys_state = _system_state_dir(root) / "state.json"
            if not sys_state.exists():
                print("= système : aucune installation multiroom à retirer")
                return EXIT_OK
            if not staging_root and not args.dry_run and os.geteuid() != 0:
                return _elevate_system(args, args.config, conflict_path)
            uninstall_system(root=root, dry_run=args.dry_run, apply_runtime=run_sys_runtime)
        return EXIT_OK

    if args.action == "install":
        _check_conflict(conflict_path)

    if args.action == "install" and scope == "system" and not args.config.exists():
        # Autorise le nettoyage système si le fichier local a été supprimé mais l'état /etc subsiste.
        sys_state = _system_state_dir(root) / "state.json"
        if sys_state.exists():
            if not staging_root and not args.dry_run and os.geteuid() != 0:
                return _elevate_system(args, args.config, conflict_path)
            uninstall_system(root=root, dry_run=args.dry_run, apply_runtime=run_sys_runtime)
            return EXIT_OK
        print("= système : aucun fichier de config ni état système")
        return EXIT_OK

    cfg = load_config(args.config)

    if args.action == "status":
        return check_status(cfg, home=home, root=root, runtime_dir=runtime_dir, scope=scope)

    # Preflight tout-ou-rien hors bac à sable --root.
    if not staging_root:
        missing = check_prereqs(cfg, root=root, scope=scope)
        if missing:
            label = "avertissement (simulation)" if args.dry_run else "prérequis manquants"
            print(f"! Multiroom ({label}) : " + ", ".join(missing), file=sys.stderr)
            if not args.dry_run:
                return EXIT_MISSING_PREREQS

    # Phase système d'abord (avahi-daemon / nqptp prêts avant démarrage de shairport-sync utilisateur).
    if scope in ("all", "system"):
        sys_state_exists = (_system_state_dir(root) / "state.json").exists()
        need_sys = cfg.airplay.enabled or sys_state_exists
        if need_sys and not staging_root and not args.dry_run and os.geteuid() != 0:
            rc = _elevate_system(args, args.config, conflict_path)
            if rc != 0:
                return rc
        else:
            apply_system(cfg, root=root, dry_run=args.dry_run, apply_runtime=run_sys_runtime)

    if scope in ("all", "user"):
        apply_user(
            cfg,
            home=home,
            runtime_dir=runtime_dir,
            explicit_home=explicit_home,
            dry_run=args.dry_run,
            no_start=args.no_start,
            activate_only=args.activate_only,
            apply_runtime=run_user_runtime,
        )

    return EXIT_OK


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ConfigError, SetupError) as err:
        print(f"! Multiroom : {err}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)
