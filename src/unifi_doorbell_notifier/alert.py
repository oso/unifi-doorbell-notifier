"""Desktop notification and sound playback."""

from __future__ import annotations

import asyncio
import logging
import os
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


async def _run(cmd: list[str], capture: bool = False, pass_fds=(),
               env: dict[str, str] | None = None) -> str:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        pass_fds=pass_fds,
        env=env,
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
        self.open_cmd = ncfg.open_command if ncfg.open_url else None
        if self.open_cmd and not shutil.which(self.open_cmd[0]):
            log.warning("%s not found; clicking the notification will do nothing",
                        self.open_cmd[0])
            self.open_cmd = None
        self.tmpdir = Path(tempfile.mkdtemp(prefix="unifi-doorbell-notifier-"))

    async def play_sound(self) -> None:
        if self.sound_cmd:
            await _run(self.sound_cmd)

    async def _notify(self, title: str, body: str, image: Path | None,
                      replace_id: str | None) -> str:
        """Show (or replace) the notification and return its ID."""
        return await _run(self._notify_cmd(title, body, image, replace_id,
                                           ["--print-id"]), capture=True)

    async def _notify_wait(self, title: str, body: str, image: Path | None,
                           replace_id: str | None, url: str) -> None:
        """Show the notification with actions, open url if one is chosen.

        notify-send blocks until the notification is closed. The activation
        token lets the browser take the focus on Wayland.
        """
        rfd, wfd = os.pipe()
        try:
            cmd = self._notify_cmd(title, body, image, replace_id, [
                "--action=default=Show camera",
                "--action=view=Show camera",
                f"--activation-token-fd={wfd}",
            ])
            try:
                action = await _run(cmd, capture=True, pass_fds=(wfd,))
            finally:
                os.close(wfd)
            with open(rfd, "rb", closefd=False) as f:
                token = f.read().decode(errors="replace").strip()
        finally:
            os.close(rfd)

        if action not in ("default", "view"):
            return
        log.info("opening %s", url)
        env = dict(os.environ)
        if token:
            env["XDG_ACTIVATION_TOKEN"] = token
            env["DESKTOP_STARTUP_ID"] = token
        await _run([*self.open_cmd, url], env=env)

    def _notify_cmd(self, title: str, body: str, image: Path | None,
                    replace_id: str | None, extra: list[str]) -> list[str]:
        cmd = [
            "notify-send", *extra,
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
        return cmd

    async def ring(self, camera_name: str,
                   snapshot: Callable[[], Awaitable[bytes]] | None,
                   url: str | None = None) -> None:
        """Alert immediately, then update the notification with a snapshot.

        If url is set, clicking the notification opens it. This task then
        lasts until the notification is closed.
        """
        title = "Doorbell"
        body = f"Someone is at the {camera_name}"
        tasks = [asyncio.create_task(self.play_sound())]
        url = url if self.open_cmd else None
        want_snapshot = snapshot and self.ncfg.snapshot

        if self.ncfg.enabled and not want_snapshot:
            if url:
                await self._notify_wait(title, body, None, None, url)
            else:
                await self._notify(title, body, None, None)
        elif self.ncfg.enabled:
            nid = await self._notify(title, body, None, None)
            img = None
            try:
                data = await asyncio.wait_for(snapshot(), timeout=5)
                fd, name = tempfile.mkstemp(suffix=".jpg", dir=self.tmpdir)
                with open(fd, "wb") as f:
                    f.write(data)
                img = Path(name)
            except Exception as e:  # snapshot is best effort
                log.warning("snapshot failed: %s", e)
            if url:
                await self._notify_wait(title, body, img, nid or None, url)
            elif img:
                await self._notify(title, body, img, nid or None)

        await asyncio.gather(*tasks)

    def close(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)
