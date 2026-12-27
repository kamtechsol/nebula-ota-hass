"""Automatic downloads: pull published Nebula releases from GitHub into the
build library, so panels linked to this Home Assistant see them. Panels are
unchanged — they still read the library feed and still ask before installing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import releases
from .const import AUTO_FILE, RELEASES_API, SIGNAL_BUILDS_CHANGED
from .store import BuildStore

_LOGGER = logging.getLogger(__name__)


class ReleaseFetcher:
    def __init__(self, hass: HomeAssistant, store: BuildStore, *, beta: bool,
                 want_app: bool, want_os: bool, keep: int) -> None:
        self._hass, self._store = hass, store
        self._beta, self._want_app, self._want_os, self._keep = beta, want_app, want_os, keep
        self._lock = asyncio.Lock()
        self._tracked_file = store.root / AUTO_FILE
        self.tracked: dict[str, dict] = {}  # device -> {filename: {"channel", "at"}}
        self.last_check: float | None = None
        self.last_ok = True
        self.last_result = "Not checked yet"

    async def async_load(self) -> None:
        def _read() -> dict:
            try:
                return json.loads(self._tracked_file.read_text())
            except (OSError, ValueError):
                return {}
        self.tracked = await self._hass.async_add_executor_job(_read)

    async def async_check(self, _now=None) -> None:
        if self._lock.locked():
            return
        async with self._lock:
            try:
                got = await self._run()
                self.last_ok = True
                self.last_result = f"Downloaded {', '.join(got)}" if got else "Up to date"
            except Exception as err:  # noqa: BLE001 — surfaced on the Build library page
                self.last_ok = False
                self.last_result = f"Couldn't check: {err}"
                _LOGGER.warning("nebula_ota: release check failed: %s", err)
            self.last_check = time.time()

    async def _run(self) -> list[str]:
        session = async_get_clientsession(self._hass)
        async with session.get(RELEASES_API, headers={"Accept": "application/vnd.github+json"},
                               timeout=aiohttp.ClientTimeout(total=30)) as resp:
            if resp.status == 404:
                raise RuntimeError("no releases published yet")
            resp.raise_for_status()
            rels = await resp.json()

        wanted = releases.plan(
            releases.candidates(rels, self._beta, self._want_app, self._want_os), self._keep)
        got = []
        for dev, cands in wanted.items():
            for c in cands:
                if (self._store.root / dev / c["name"]).is_file():
                    continue
                await self._download(session, c)
                self.tracked.setdefault(dev, {})[c["name"]] = {"channel": c["channel"], "at": int(time.time())}
                got.append(c["name"])
        dropped = releases.prune(self.tracked, wanted)
        if got or dropped:
            await self._hass.async_add_executor_job(self._drop_and_save, dropped)
            if await self._store.async_scan():
                async_dispatcher_send(self._hass, SIGNAL_BUILDS_CHANGED)
        return got

    async def _download(self, session: aiohttp.ClientSession, c: dict) -> None:
        dest_dir = self._store.root / c["device"]
        async with session.get(c["json_url"], timeout=aiohttp.ClientTimeout(total=30)) as resp:
            resp.raise_for_status()
            meta = json.loads(await resp.read())
        sha = str(meta.get("id") or meta.get("sha256") or "").lower()
        if len(sha) != 64:
            raise RuntimeError(f"{c['name']}: release has no checksum")

        def _prep() -> None:
            dest_dir.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(dest_dir).free
            if free < c["size"] * 1.2:
                raise RuntimeError(f"not enough space for {c['name']}")
        await self._hass.async_add_executor_job(_prep)

        part = dest_dir / (c["name"] + ".part")
        h = hashlib.sha256()
        fh = await self._hass.async_add_executor_job(part.open, "wb")
        try:
            timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)
            async with session.get(c["url"], timeout=timeout) as resp:
                resp.raise_for_status()
                async for chunk in resp.content.iter_chunked(1 << 20):
                    h.update(chunk)
                    await self._hass.async_add_executor_job(fh.write, chunk)
        finally:
            await self._hass.async_add_executor_job(fh.close)

        if h.hexdigest() != sha:
            await self._hass.async_add_executor_job(part.unlink)
            raise RuntimeError(f"{c['name']}: checksum didn't match, discarded")

        def _finish() -> None:
            (dest_dir / (c["name"] + ".json")).write_text(json.dumps(meta))
            os.replace(part, dest_dir / c["name"])
        await self._hass.async_add_executor_job(_finish)
        _LOGGER.info("nebula_ota: downloaded %s/%s", c["device"], c["name"])

    def _drop_and_save(self, dropped: list[tuple[str, str]]) -> None:
        for dev, name in dropped:
            for p in (self._store.root / dev / name, self._store.root / dev / (name + ".json")):
                p.unlink(missing_ok=True)
            self.tracked.get(dev, {}).pop(name, None)
            _LOGGER.info("nebula_ota: removed old download %s/%s", dev, name)
        self._tracked_file.write_text(json.dumps(self.tracked, indent=1))

    def is_auto(self, device: str, filename: str) -> dict | None:
        return self.tracked.get(device, {}).get(filename)
