"""Configuration loading (TOML)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .sounds import DEFAULT_THEME

DEFAULT_CONFIG = Path(
    os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
) / "unifi-doorbell-notifier" / "config.toml"

DEFAULT_OPEN_URL = "https://{host}/protect/events/event/{event_id}"
# used instead of an open_url that needs an event ID when there is none
DEVICE_URL = "https://{host}/protect/devices/{camera_id}"

DEFAULT_SOUND = "phone-incoming-call"


class ConfigError(Exception):
    pass


@dataclass
class ProtectConfig:
    host: str
    api_key: str
    tls_fingerprint: str | None = None
    ca_file: str | None = None
    verify_tls: bool = True
    cameras: list[str] = field(default_factory=list)


@dataclass
class NotificationConfig:
    enabled: bool = True
    timeout: int = 30
    urgency: str = "critical"
    snapshot: bool = True
    cooldown: float = 10.0
    open_url: str = DEFAULT_OPEN_URL
    open_command: list[str] = field(default_factory=lambda: ["xdg-open"])

    def view_url(self, host: str, camera_id: str, event_id: str = "",
                 start: int = 0) -> str | None:
        if not self.open_url:
            return None
        url = self.open_url
        if not event_id and "{event_id}" in url:
            url = DEVICE_URL
        return url.format(host=host, camera_id=camera_id,
                                    event_id=event_id, start=start)


@dataclass
class SoundConfig:
    enabled: bool = True
    file: str = DEFAULT_SOUND
    theme: str = DEFAULT_THEME
    volume: float = 1.0
    duration: float = 120.0
    command: list[str] | None = None


@dataclass
class Config:
    protect: ProtectConfig
    notification: NotificationConfig
    sound: SoundConfig


def _read_api_key(p: dict) -> str:
    if "api_key" in p and "api_key_file" in p:
        raise ConfigError("set only one of protect.api_key and protect.api_key_file")
    if "api_key" in p:
        return str(p["api_key"]).strip()
    if "api_key_file" in p:
        path = Path(p["api_key_file"]).expanduser()
        try:
            return path.read_text().strip()
        except OSError as e:
            raise ConfigError(f"cannot read api_key_file {path}: {e}") from e
    env = os.environ.get("UNIFI_DOORBELL_API_KEY")
    if env:
        return env.strip()
    # systemd LoadCredential= support
    cred_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    if cred_dir:
        cred = Path(cred_dir) / "api_key"
        if cred.is_file():
            return cred.read_text().strip()
    raise ConfigError(
        "no API key: set protect.api_key_file, protect.api_key or UNIFI_DOORBELL_API_KEY"
    )


def load(path: Path | None = None) -> Config:
    path = path or DEFAULT_CONFIG
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError as e:
        raise ConfigError(f"config file not found: {path}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {path}: {e}") from e

    p = raw.get("protect", {})
    if "host" not in p:
        raise ConfigError("protect.host is required")

    fp = p.get("tls_fingerprint")
    if fp:
        fp = fp.replace(":", "").lower()
        if len(fp) != 64:
            raise ConfigError("protect.tls_fingerprint must be a SHA-256 hex digest")

    protect = ProtectConfig(
        host=p["host"],
        api_key=_read_api_key(p),
        tls_fingerprint=fp,
        ca_file=p.get("ca_file"),
        verify_tls=bool(p.get("verify_tls", True)),
        cameras=list(p.get("cameras", [])),
    )

    n = raw.get("notification", {})
    notification = NotificationConfig(
        enabled=bool(n.get("enabled", True)),
        timeout=int(n.get("timeout", 30)),
        urgency=str(n.get("urgency", "critical")),
        snapshot=bool(n.get("snapshot", True)),
        cooldown=float(n.get("cooldown", 10)),
        open_url=str(n.get("open_url", DEFAULT_OPEN_URL)),
        open_command=list(n.get("open_command", ["xdg-open"])),
    )
    try:
        notification.view_url("host", "id", "id", 0)
    except (KeyError, IndexError, ValueError) as e:
        raise ConfigError(f"invalid notification.open_url: {e!r} "
                          "(placeholders: {host}, {camera_id}, {event_id}, {start})") from e
    if notification.open_url and not notification.open_command:
        raise ConfigError("notification.open_command must not be empty")
    if notification.urgency not in ("low", "normal", "critical"):
        raise ConfigError("notification.urgency must be low, normal or critical")

    s = raw.get("sound", {})
    sound = SoundConfig(
        enabled=bool(s.get("enabled", True)),
        file=str(s.get("file", DEFAULT_SOUND)),
        theme=str(s.get("theme", DEFAULT_THEME)),
        volume=float(s.get("volume", 1.0)),
        duration=float(s.get("duration", 120)),
        command=s.get("command"),
    )

    if not sound.file:
        raise ConfigError("sound.file must not be empty")
    if not sound.theme or "/" in sound.theme:
        raise ConfigError("sound.theme must be a sound theme name")
    if sound.duration < 0:
        raise ConfigError("sound.duration must be >= 0")

    return Config(protect=protect, notification=notification, sound=sound)
