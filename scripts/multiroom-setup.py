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

from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import re
from typing import Mapping

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO / "hosts/multiroom-host.local.json"
DEFAULT_TEMPLATES = REPO / "dotfiles/multiroom"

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


class ConfigError(ValueError):
    """Erreur de lecture ou de validation du fichier de configuration multiroom."""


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


def render_user_files(
    cfg: HostConfig,
    home: Path,
    runtime_dir: Path,
    templates_dir: Path = DEFAULT_TEMPLATES,
) -> dict[str, str]:
    fifo_path = str(runtime_dir / "snapfifo")
    data_dir = str(home / ".local/share/snapserver")
    coverart_dir = str(home / ".cache/shairport-sync/coverart")
    wants_list: list[str] = []
    if cfg.local_sink:
        wants_list.append("snapclient.service")
    if cfg.airplay.enabled:
        wants_list.append("shairport-sync.service")
    if cfg.remote_ip:
        wants_list.append("pipewire-pulse-multiroom.socket")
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
