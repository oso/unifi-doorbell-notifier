"""Client for the official UniFi Protect Integration API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import ssl
import tempfile
from collections.abc import AsyncIterator

import aiohttp

from .config import ProtectConfig

log = logging.getLogger(__name__)

API_PREFIX = "/proxy/protect/integration/v1"


def ssl_param(cfg: ProtectConfig) -> ssl.SSLContext | aiohttp.Fingerprint | bool:
    """Build the aiohttp ``ssl=`` argument from the TLS settings."""
    if cfg.tls_fingerprint:
        return aiohttp.Fingerprint(bytes.fromhex(cfg.tls_fingerprint))
    if cfg.ca_file:
        return ssl.create_default_context(cafile=cfg.ca_file)
    if not cfg.verify_tls:
        log.warning("TLS verification disabled; consider tls_fingerprint")
        return False
    return ssl.create_default_context()


class ProtectClient:
    def __init__(self, cfg: ProtectConfig, session: aiohttp.ClientSession):
        self.cfg = cfg
        self.session = session
        self.base = f"https://{cfg.host}{API_PREFIX}"
        self.ssl = ssl_param(cfg)
        self.headers = {"X-API-KEY": cfg.api_key, "Accept": "application/json"}

    async def _get(self, path: str, **kw) -> aiohttp.ClientResponse:
        resp = await self.session.get(
            self.base + path, headers=self.headers, ssl=self.ssl, **kw
        )
        if resp.status == 401:
            resp.release()
            raise PermissionError("Protect rejected the API key (401)")
        resp.raise_for_status()
        return resp

    async def info(self) -> dict:
        async with await self._get("/meta/info") as r:
            return await r.json()

    async def cameras(self) -> list[dict]:
        async with await self._get("/cameras") as r:
            return await r.json()

    async def snapshot(self, camera_id: str) -> bytes:
        async with await self._get(f"/cameras/{camera_id}/snapshot") as r:
            return await r.read()

    async def events(self, heartbeat: float = 30.0) -> AsyncIterator[dict]:
        """Yield decoded event messages until the socket closes."""
        url = self.base.replace("https://", "wss://", 1) + "/subscribe/events"
        async with self.session.ws_connect(
            url, headers=self.headers, ssl=self.ssl, heartbeat=heartbeat
        ) as ws:
            log.info("subscribed to Protect events")
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        yield json.loads(msg.data)
                    except json.JSONDecodeError:
                        log.warning("ignoring non-JSON message: %.200s", msg.data)
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    raise ConnectionError(f"websocket error: {ws.exception()}")
            log.warning("websocket closed (code %s)", ws.close_code)


async def fetch_certificate(host: str) -> bytes:
    """Return the DER encoded server certificate, without verifying it.

    ``host`` may be ``name`` or ``name:port`` (default port 443).
    """
    port = 443
    if host.count(":") == 1:
        host, p = host.split(":")
        port = int(p)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    _, writer = await asyncio.open_connection(host, port, ssl=ctx)
    try:
        return writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
        await writer.wait_closed()


async def fetch_fingerprint(host: str) -> str:
    """Return the SHA-256 fingerprint of the server certificate (TOFU)."""
    return hashlib.sha256(await fetch_certificate(host)).hexdigest()


def _decode_certificate(der: bytes) -> dict:
    """Decode a DER certificate into the ``SSLSocket.getpeercert()`` format.

    The stdlib only exposes this through a private helper taking a file;
    return an empty dict if it is unavailable.
    """
    decode = getattr(getattr(ssl, "_ssl", None), "_test_decode_cert", None)
    if decode is None:
        return {}
    with tempfile.NamedTemporaryFile("w", suffix=".pem") as f:
        f.write(ssl.DER_cert_to_PEM_cert(der))
        f.flush()
        try:
            return decode(f.name)
        except (ssl.SSLError, ValueError):
            return {}


def _name(rdns) -> str:
    return ", ".join(f"{k}={v}" for rdn in rdns for k, v in rdn)


async def describe_certificate(host: str) -> str:
    """Return a human readable summary of the certificate served by host."""
    der = await fetch_certificate(host)
    cert = _decode_certificate(der)
    lines = []
    if cert:
        sans = [v for k, v in cert.get("subjectAltName", ()) if k in ("DNS", "IP Address")]
        lines += [
            f"subject:  {_name(cert.get('subject', ()))}",
            f"names:    {', '.join(sans) or '(none)'}",
            f"issuer:   {_name(cert.get('issuer', ()))}",
            f"validity: {cert.get('notBefore')} -> {cert.get('notAfter')}",
        ]
    lines.append(f"sha256:   {hashlib.sha256(der).hexdigest()}")
    return "\n".join(lines)
