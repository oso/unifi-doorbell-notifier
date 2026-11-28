"""Desktop notification and sound playback."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from .config import NotificationConfig, SoundConfig

log = logging.getLogger(__name__)

APP_NAME = "unifi-doorbell-notifier"
ICON = "camera-web"


def _sound_command(cfg: SoundConfig) -> list[str] | None:
    if cfg.command:
        return [*cfg.command, cfg.file]
    if shutil.which("pw-play"):
        return ["pw-play", f"--volume={cfg.volume}", cfg.file]
    if shutil.which("paplay"):
        return ["paplay", f"--volume={int(cfg.volume * 65536)}", cfg.file]
    if shutil.which("canberra-gtk-play"):
        return ["canberra-gtk-play", "-f", cfg.file]
    return None


async def _run(cmd: list[str], capture: bool = False) -> str:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        log.warning("%s failed (%d): %s", cmd[0], proc.returncode,
                    err.decode(errors="replace").strip())
    return out.decode().strip() if out else ""


class Alerter:
    def __init__(self, ncfg: NotificationConfig, scfg: SoundConfig):
        self.ncfg = ncfg
        self.scfg = scfg
        self.sound_cmd = _sound_command(scfg) if scfg.enabled else None
        if scfg.enabled:
            if not self.sound_cmd:
                log.warning("no sound player found (pw-play/paplay); sound disabled")
            elif not Path(scfg.file).is_file():
                log.warning("sound file %s not found; sound disabled", scfg.file)
                self.sound_cmd = None
        if ncfg.enabled and not shutil.which("notify-send"):
            raise RuntimeError("notify-send not found (install libnotify)")
        self.tmpdir = Path(tempfile.mkdtemp(prefix="unifi-doorbell-notifier-"))

    async def play_sound(self) -> None:
        if self.sound_cmd:
            await _run(self.sound_cmd)

    async def _notify(self, title: str, body: str, image: Path | None,
                      replace_id: str | None) -> str:
        cmd = [
            "notify-send", "--print-id",
            f"--app-name={APP_NAME}",
            f"--urgency={self.ncfg.urgency}",
            f"--expire-time={self.ncfg.timeout * 1000}",
            "--category=device",
            f"--icon={image or ICON}",
            # the sound is played by us; ask the server not to add its own
            "--hint=boolean:suppress-sound:true",
        ]
        if image:
            cmd.append(f"--hint=string:image-path:{image}")
        if replace_id:
            cmd.append(f"--replace-id={replace_id}")
        cmd += ["--", title, body]
        return await _run(cmd, capture=True)

    async def ring(self, camera_name: str,
                   snapshot: Callable[[], Awaitable[bytes]] | None) -> None:
        """Alert immediately, then update the notification with a snapshot."""
        title = "Doorbell"
        body = f"Someone is at the {camera_name}"
        tasks = [asyncio.create_task(self.play_sound())]

        if self.ncfg.enabled:
            nid = await self._notify(title, body, None, None)
            if snapshot and self.ncfg.snapshot:
                try:
                    data = await asyncio.wait_for(snapshot(), timeout=5)
                    fd, name = tempfile.mkstemp(suffix=".jpg", dir=self.tmpdir)
                    with open(fd, "wb") as f:
                        f.write(data)
                    img = Path(name)
                    await self._notify(title, body, img, nid or None)
                except Exception as e:  # snapshot is best effort
                    log.warning("snapshot failed: %s", e)

        await asyncio.gather(*tasks)

    def close(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)
