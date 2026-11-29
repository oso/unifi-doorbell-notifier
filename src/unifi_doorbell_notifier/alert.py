"""Desktop notification and sound playback."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import sounds
from .config import NotificationConfig, SoundConfig

log = logging.getLogger(__name__)

APP_NAME = "unifi-doorbell-notifier"
ICON = "camera-web"


def _sound_command(cfg: SoundConfig, file: Path) -> list[str] | None:
    if cfg.command:
        return [*cfg.command, str(file)]
    if shutil.which("pw-play"):
        return ["pw-play", f"--volume={cfg.volume}", str(file)]
    if shutil.which("paplay"):
        return ["paplay", f"--volume={int(cfg.volume * 65536)}", str(file)]
    if shutil.which("canberra-gtk-play"):
        return ["canberra-gtk-play", "-f", str(file)]
    return None


async def _exec(cmd: list[str], capture: bool = False, pass_fds=(),
                env: dict[str, str] | None = None) -> tuple[int, str]:
    """Run cmd, return its exit status and stdout. Kill it if cancelled."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        pass_fds=pass_fds,
        env=env,
    )
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    if proc.returncode != 0:
        log.warning("%s failed (%d): %s", cmd[0], proc.returncode,
                    err.decode(errors="replace").strip())
    return proc.returncode, out.decode().strip() if out else ""


async def _run(cmd: list[str], capture: bool = False, pass_fds=(),
               env: dict[str, str] | None = None) -> str:
    return (await _exec(cmd, capture, pass_fds, env))[1]


class Alerter:
    def __init__(self, ncfg: NotificationConfig, scfg: SoundConfig):
        self.ncfg = ncfg
        self.scfg = scfg
        self.sound_cmd = None
        if scfg.enabled:
            if (sounds.is_name(scfg.file)
                    and not sounds.theme_exists(scfg.theme)):
                log.warning("sound theme %r not found", scfg.theme)
            file = sounds.resolve(scfg.file, scfg.theme)
            if not file:
                if sounds.is_name(scfg.file):
                    log.warning("sound %r not found in theme %r (see "
                                "--list-sounds); sound disabled",
                                scfg.file, scfg.theme)
                else:
                    log.warning("sound file %s not found; sound disabled",
                                scfg.file)
            else:
                log.debug("sound: %s", file)
                self.sound_cmd = _sound_command(scfg, file)
                if not self.sound_cmd:
                    log.warning("no sound player found (pw-play/paplay); "
                                "sound disabled")
        if ncfg.enabled and not shutil.which("notify-send"):
            raise RuntimeError("notify-send not found (install libnotify)")
        self.open_cmd = ncfg.open_command if ncfg.open_url else None
        if self.open_cmd and not shutil.which(self.open_cmd[0]):
            log.warning("%s not found; clicking the notification will do nothing",
                        self.open_cmd[0])
            self.open_cmd = None
        self.tmpdir = Path(tempfile.mkdtemp(prefix="unifi-doorbell-notifier-"))

    async def play_sound(self) -> None:
        """Play the sound, repeated for up to scfg.duration seconds."""
        if not self.sound_cmd:
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.scfg.duration
        while True:
            left = deadline - loop.time()
            try:
                rc, _ = await asyncio.wait_for(_exec(self.sound_cmd),
                                               timeout=max(left, 0) or None)
            except asyncio.TimeoutError:
                return
            # don't loop on a broken player
            if rc != 0 or loop.time() >= deadline:
                return

    async def _notify(self, title: str, body: str, image: Path | None,
                      replace_id: str | None) -> str:
        """Show (or replace) the notification and return its ID."""
        return await _run(self._notify_cmd(title, body, image, replace_id,
                                           ["--print-id"]), capture=True)

    async def _notify_wait(self, title: str, body: str, image: Path | None,
                           replace_id: str | None,
                           actions: bool) -> tuple[bool, str, str]:
        """Show the notification and wait until it is closed.

        Return whether notify-send succeeded, the action chosen (if any)
        and the activation token, which lets the browser take the focus
        on Wayland.
        """
        extra = ["--wait"]
        if actions:
            extra += ["--action=default=Show camera",
                      "--action=view=Show camera"]
        rfd, wfd = os.pipe()
        try:
            cmd = self._notify_cmd(title, body, image, replace_id,
                                   [*extra, f"--activation-token-fd={wfd}"])
            try:
                rc, action = await _exec(cmd, capture=True, pass_fds=(wfd,))
            finally:
                os.close(wfd)
            with open(rfd, "rb", closefd=False) as f:
                token = f.read().decode(errors="replace").strip()
        finally:
            os.close(rfd)
        return rc == 0, action, token

    async def _open(self, url: str, token: str) -> None:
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

        The sound is repeated until the notification is closed, or for
        scfg.duration seconds at most. If url is set, clicking the
        notification opens it.
        """
        title = "Doorbell"
        body = f"Someone is at the {camera_name}"
        sound = asyncio.create_task(self.play_sound())
        url = url if self.open_cmd else None
        try:
            if self.ncfg.enabled:
                nid, img = None, None
                if snapshot and self.ncfg.snapshot:
                    nid = await self._notify(title, body, None, None)
                    img = await self._snapshot(snapshot)
                ok, action, token = await self._notify_wait(
                    title, body, img, nid or None, bool(url))
                if ok:
                    sound.cancel()
                if url and action in ("default", "view"):
                    await self._open(url, token)
            await asyncio.gather(sound, return_exceptions=True)
        finally:
            sound.cancel()

    async def _snapshot(self,
                        snapshot: Callable[[], Awaitable[bytes]]) -> Path | None:
        try:
            data = await asyncio.wait_for(snapshot(), timeout=5)
        except Exception as e:  # snapshot is best effort
            log.warning("snapshot failed: %s", e)
            return None
        fd, name = tempfile.mkstemp(suffix=".jpg", dir=self.tmpdir)
        with open(fd, "wb") as f:
            f.write(data)
        return Path(name)

    def close(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)
