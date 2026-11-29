"""Command line entry point and event loop."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import signal
import sys
import time
from collections import OrderedDict
from pathlib import Path

import aiohttp

from . import __version__, sounds
from .alert import Alerter
from .config import DEFAULT_CONFIG, Config, ConfigError, load
from .protect import ProtectClient, describe_certificate, fetch_fingerprint

log = logging.getLogger("unifi_doorbell_notifier")

BACKOFF_MIN = 1.0
BACKOFF_MAX = 60.0


class RingFilter:
    """Drop duplicate messages for the same ring and rapid re-presses."""

    def __init__(self, cooldown: float, max_ids: int = 256):
        self.cooldown = cooldown
        self.seen: OrderedDict[str, None] = OrderedDict()
        self.last: dict[str, float] = {}
        self.max_ids = max_ids

    def accept(self, event_id: str | None, device: str) -> bool:
        if event_id:
            if event_id in self.seen:
                return False
            self.seen[event_id] = None
            if len(self.seen) > self.max_ids:
                self.seen.popitem(last=False)
        now = time.monotonic()
        if now - self.last.get(device, -1e9) < self.cooldown:
            return False
        self.last[device] = now
        return True


def ring_from_message(msg: dict) -> dict | None:
    """Return the event item if this message is a new doorbell ring."""
    if msg.get("type") not in ("add", "update"):
        return None
    item = msg.get("item")
    if not isinstance(item, dict) or item.get("type") != "ring":
        return None
    return item


class Daemon:
    def __init__(self, cfg: Config, dump: bool = False):
        self.cfg = cfg
        self.dump = dump
        self.alerter = None if dump else Alerter(cfg.notification, cfg.sound)
        self.filter = RingFilter(cfg.notification.cooldown)
        self.names: dict[str, str] = {}
        self.pending: set[asyncio.Task] = set()

    def _wanted(self, cam_id: str) -> bool:
        sel = self.cfg.protect.cameras
        return not sel or cam_id in sel or self.names.get(cam_id) in sel

    async def _refresh_cameras(self, client: ProtectClient) -> None:
        cams = await client.cameras()
        self.names = {c["id"]: c.get("name") or c["id"] for c in cams}
        log.info("cameras: %s", ", ".join(sorted(self.names.values())) or "none")

    def _handle(self, client: ProtectClient, msg: dict) -> None:
        if self.dump:
            print(json.dumps(msg), flush=True)
            return
        item = ring_from_message(msg)
        if not item:
            return
        cam_id = item.get("device", "")
        if not self._wanted(cam_id):
            return
        if not self.filter.accept(item.get("id"), cam_id):
            log.debug("duplicate ring %s ignored", item.get("id"))
            return
        name = self.names.get(cam_id, "doorbell")
        log.info("ring on %s (event %s)", name, item.get("id"))
        snap = (lambda: client.snapshot(cam_id)) if cam_id else None
        start = item.get("start")
        if not isinstance(start, int):
            start = int(time.time() * 1000)
        url = (self.cfg.notification.view_url(self.cfg.protect.host, cam_id,
                                              item.get("id") or "", start)
               if cam_id else None)
        task = asyncio.create_task(self.alerter.ring(name, snap, url))
        self.pending.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self.pending.discard(task)
        if not task.cancelled() and task.exception():
            log.error("alert failed", exc_info=task.exception())

    async def run(self) -> None:
        backoff = BACKOFF_MIN
        timeout = aiohttp.ClientTimeout(total=None, connect=10, sock_read=None)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            client = ProtectClient(self.cfg.protect, session)
            while True:
                try:
                    await self._refresh_cameras(client)
                    async for msg in client.events():
                        backoff = BACKOFF_MIN
                        self._handle(client, msg)
                except PermissionError as e:
                    log.error("%s", e)
                    raise SystemExit(2)
                except aiohttp.ServerFingerprintMismatch:
                    log.error("TLS fingerprint mismatch: certificate changed!")
                    raise SystemExit(2)
                except aiohttp.ClientConnectorCertificateError as e:
                    log.error("%s", e)
                    await self._dump_certificate()
                    print("hint: fix protect.host to match one of the names "
                          "above, or pin the certificate with tls_fingerprint "
                          "(see --fingerprint)", file=sys.stderr)
                    raise SystemExit(2)
                except (aiohttp.ClientError, ConnectionError, OSError,
                        asyncio.TimeoutError) as e:
                    log.warning("connection problem: %s", e or type(e).__name__)
                delay = backoff * random.uniform(0.8, 1.2)
                log.info("reconnecting in %.1fs", delay)
                await asyncio.sleep(delay)
                backoff = min(backoff * 2, BACKOFF_MAX)

    async def _dump_certificate(self) -> None:
        host = self.cfg.protect.host
        try:
            info = await describe_certificate(host)
        except (OSError, ValueError) as e:
            log.error("cannot fetch certificate from %s: %s", host, e)
            return
        print(f"certificate served by {host}:", file=sys.stderr)
        for line in info.splitlines():
            print(f"  {line}", file=sys.stderr)

    def close(self) -> None:
        if self.alerter:
            self.alerter.close()


def _list_sounds(args: argparse.Namespace) -> int:
    theme = args.list_sounds
    if not theme:
        # the configured theme, if there is a configuration yet
        theme = (load(args.config).sound.theme if args.config.exists()
                 else sounds.DEFAULT_THEME)
    if not sounds.theme_exists(theme):
        log.warning("sound theme %r not found", theme)
    found = sounds.available(theme)
    if not found:
        log.error("no sounds found for theme %r", theme)
        return 1
    width = max(map(len, found))
    for name, path in found.items():
        print(f"{name:<{width}}  {path}")
    return 0


async def _amain(args: argparse.Namespace) -> int:
    if args.fingerprint:
        try:
            print(await fetch_fingerprint(args.fingerprint))
        except (OSError, ValueError) as e:
            log.error("cannot fetch certificate from %s: %s", args.fingerprint, e)
            return 1
        return 0

    if args.list_sounds is not None:
        return _list_sounds(args)

    cfg = load(args.config)

    if args.test_camera is not None:
        alerter = Alerter(cfg.notification, cfg.sound)
        try:
            url = (cfg.notification.view_url(cfg.protect.host, args.test_camera,
                                             "", int(time.time() * 1000))
                   if args.test_camera else None)
            await alerter.ring("front door (test)", None, url)
        finally:
            alerter.close()
        return 0

    daemon = Daemon(cfg, dump=args.dump)
    loop = asyncio.get_running_loop()
    main_task = asyncio.current_task()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, main_task.cancel)
    try:
        await daemon.run()
    except asyncio.CancelledError:
        log.info("exiting")
    finally:
        daemon.close()
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="unifi-doorbell-notifier",
        description="Notify and play a sound when a UniFi Protect doorbell rings.",
    )
    ap.add_argument("-c", "--config", type=Path, default=DEFAULT_CONFIG,
                    help=f"config file (default: {DEFAULT_CONFIG})")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--test", nargs="?", const="", default=None,
                      metavar="CAMERA_ID", dest="test_camera",
                      help="trigger a fake ring (notification + sound) and exit; "
                      "clicking it opens the view of CAMERA_ID")
    mode.add_argument("--dump", action="store_true",
                      help="print every raw event as JSON instead of alerting")
    mode.add_argument("--fingerprint", metavar="HOST",
                      help="print the SHA-256 fingerprint of HOST's TLS certificate")
    mode.add_argument("--list-sounds", nargs="?", const="", default=None,
                      metavar="THEME",
                      help="list the sound names usable in sound.file, from "
                      "THEME (default: sound.theme) and the themes it "
                      "inherits from")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    try:
        sys.exit(asyncio.run(_amain(args)))
    except ConfigError as e:
        log.error("%s", e)
        sys.exit(1)
