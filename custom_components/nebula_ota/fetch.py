"""Automatic downloads: read the signed list of Nebula builds, fetch what this home should have into the
build library, and drop what it shouldn't. Panels still read the library feed and still ask first."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import shutil
import time

import aiohttp

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import signed
from .const import (
    AUTO_FILE,
    LIST_FILE,
    MIN_FREE,
    MIN_LIST,
    PUBLIC_KEYS,
    RETRY_WAITS,
    SIGNAL_BUILDS_CHANGED,
    SITE,
)
from .panels import Panels
from .store import BuildStore

_LOGGER = logging.getLogger(__name__)


class ReleaseFetcher:
    def __init__(self, hass: HomeAssistant, store: BuildStore, panels: Panels, *, code: str, channel: str,
                 want_app: bool, want_os: bool, allow_dev: bool, share_health: bool, keep: int) -> None:
        self._hass, self._store, self._panels = hass, store, panels
        self._code, self._channel, self._keep = code, channel, keep
        self._want_app, self._want_os, self._allow_dev, self._share = want_app, want_os, allow_dev, share_health
        self._lock = asyncio.Lock()
        self._tracked_file, self._list_file = store.root / AUTO_FILE, store.root / LIST_FILE
        self.tracked: dict[str, dict] = {}  # device -> {filename: {"channel", "at"}}
        self._state = {"number": 0, "key": 0, "raw": "", "serials": [], "forget": []}
        self.expires: int | None = None
        self.last_check: float | None = None
        self.last_ok = True
        self.last_result = "Not checked yet"

    async def async_load(self) -> None:
        def _read(p) -> dict:
            try:
                return json.loads(p.read_text())
            except (OSError, ValueError):
                return {}
        self.tracked = await self._hass.async_add_executor_job(_read, self._tracked_file)
        self._state |= await self._hass.async_add_executor_job(_read, self._list_file)
        for serial in self._state["serials"]:  # so a restart doesn't drop a build sent to a panel here
            self._panels.known.add(serial)
        self._panels.forget |= set(self._state["forget"])
        if self._state["raw"]:
            try:  # already accepted once, so good builds stay on offer while offline or after it expires
                doc, _ = signed.verify(self._state["raw"].encode(), PUBLIC_KEYS, now=time.time(),
                                       first_key=self._state["key"], fresh=False)
                self._store.doc, self.expires = doc, int(doc["expires"])
            except signed.ListError as err:
                _LOGGER.warning("nebula_ota: saved build list ignored: %s", err)

    async def async_check(self, _now=None) -> None:
        if self._lock.locked():
            return
        async with self._lock:
            try:
                got, failed = await self._run()
                self.last_ok = not failed
                self.last_result = "; ".join(failed) or (f"Downloaded {', '.join(got)}" if got else "Up to date")
            except Exception as err:  # noqa: BLE001 - surfaced on the Build library page
                self.last_ok = False
                self.last_result = f"Couldn't check: {err or type(err).__name__}"
            if not self.last_ok:
                _LOGGER.warning("nebula_ota: %s", self.last_result)
            self.last_check = time.time()
            if self._share:
                await self._send_health()
            await self._pass_on_deletes()

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._code}"}

    async def _run(self) -> tuple[list[str], list[str]]:
        if not self._code:
            raise RuntimeError("no download code entered yet")
        session = async_get_clientsession(self._hass)
        async with session.get(f"{SITE}/list.json", headers=self._headers(),
                               timeout=aiohttp.ClientTimeout(total=30)) as resp:
            if resp.status == 401:
                raise RuntimeError("the download code isn't accepted")
            resp.raise_for_status()
            body = resp.content
            raw = await body.read(signed.MAX_LIST + 1)
            while len(raw) <= signed.MAX_LIST and (more := await body.read(1 << 16)):
                raw += more
        doc, key = signed.verify(raw, PUBLIC_KEYS, now=time.time(), first_key=self._state["key"],
                                 last_number=max(self._state["number"], MIN_LIST))
        changed = doc != self._store.doc
        self._store.doc, self.expires = doc, int(doc["expires"])
        serials = sorted(self._panels.serials)
        if changed or serials != self._state["serials"]:
            self._state = {"number": int(doc["number"]), "key": key, "raw": raw.decode(), "serials": serials,
                           "forget": sorted(self._panels.forget)}
            await self._hass.async_add_executor_job(self._write, self._list_file, self._state)

        want = signed.wanted(doc, self._channel, self._panels.serials, app=self._want_app, os=self._want_os,
                             dev=self._allow_dev, keep=self._keep)
        # Recalls and old builds go first: that also frees the space.
        dropped = await self._hass.async_add_executor_job(self._drop, want, set(doc["recalled"]))
        got, failed = [], []
        for b in want:
            if any(f.sha256 == b["sha256"] for f in self._store.on_disk(b["device"])):
                continue
            try:
                await self._download(session, b)
                got.append(b["filename"])
            except Exception as err:  # noqa: BLE001 - one bad download doesn't stop the others
                failed.append(f"{b['filename']}: {err or type(err).__name__}")
        if got or dropped:
            await self._store.async_scan()
        if got or dropped or changed:
            async_dispatcher_send(self._hass, SIGNAL_BUILDS_CHANGED)
        return got, failed

    async def _download(self, session: aiohttp.ClientSession, b: dict) -> None:
        dest = self._store.root / b["device"] / b["filename"]
        part = dest.with_name(f".{b['sha256'][:16]}.part")
        job = self._hass.async_add_executor_job
        digest = hashlib.sha256()

        def _prep() -> int:
            """Space check, then pick up where an earlier try stopped."""
            dest.parent.mkdir(parents=True, exist_ok=True)
            have = part.stat().st_size if part.exists() else 0
            if have > b["size"]:
                part.unlink()
                have = 0
            free = shutil.disk_usage(dest.parent).free
            if free < b["size"] - have + MIN_FREE:
                raise RuntimeError(f"not enough space ({free // 1_000_000} MB free)")
            if have:
                with part.open("rb") as fh:
                    while chunk := fh.read(1 << 20):
                        digest.update(chunk)
            return have

        have = await job(_prep)
        for wait in (*RETRY_WAITS, None):
            try:
                have = await self._stream(session, b, part, digest, have)
                if have == b["size"]:
                    break
                raise aiohttp.ClientPayloadError("the download stopped early")
            except (aiohttp.ClientError, TimeoutError) as err:
                have = await job(lambda: part.stat().st_size if part.exists() else 0)
                if wait is None or (isinstance(err, aiohttp.ClientResponseError) and err.status in (401, 403, 404)):
                    raise RuntimeError(f"download stopped at {have * 100 // b['size']}%, will carry on next time") from err
                await asyncio.sleep(wait * random.uniform(0.8, 1.2))

        if digest.hexdigest() != b["sha256"]:
            await job(part.unlink)
            raise RuntimeError("didn't match the signed list, thrown away")

        def _finish() -> None:
            os.replace(part, dest)
            self.tracked.setdefault(b["device"], {})[b["filename"]] = {"channel": b["channel"], "at": int(time.time())}
            self._write(self._tracked_file, self.tracked)
        await job(_finish)
        _LOGGER.info("nebula_ota: downloaded %s", b["filename"])

    async def _stream(self, session, b, part, digest, have: int) -> int:
        job = self._hass.async_add_executor_job
        headers = self._headers() | ({"Range": f"bytes={have}-"} if have else {})
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)
        async with session.get(f"{SITE}/builds/{b['sha256']}/{b['filename']}", headers=headers, timeout=timeout) as resp:
            resp.raise_for_status()
            if have and resp.status != 206:
                raise RuntimeError("the download site can't resume")
            fh = await job(part.open, "ab")

            def _write(chunk: bytes) -> None:
                fh.write(chunk)
                digest.update(chunk)
            try:
                async for chunk in resp.content.iter_chunked(1 << 20):
                    if have + len(chunk) > b["size"]:
                        raise RuntimeError("larger than the signed list says")
                    await job(_write, chunk)
                    have += len(chunk)
            finally:
                await job(fh.close)
        return have

    def _drop(self, want: list[dict], recalled: set[str]) -> bool:
        """Remove our own downloads that are no longer wanted, and any copy of a recalled build."""
        keep, changed = {b["sha256"] for b in want}, False
        for dev in self._store.devices():
            for f in list(self._store.on_disk(dev)):
                mine = self.is_auto(dev, f.filename)
                if f.sha256 in recalled or (mine and f.sha256 not in keep):
                    for p in (self._store.root / dev / f.filename, self._store.root / dev / (f.filename + ".json")):
                        p.unlink(missing_ok=True)
                    self.tracked.get(dev, {}).pop(f.filename, None)
                    changed = True
                    _LOGGER.info("nebula_ota: removed %s", f.filename)
        parts = {f".{b['sha256'][:16]}.part" for b in want}
        for p in self._store.root.glob("*/.*.part"):
            if p.name not in parts:
                p.unlink(missing_ok=True)
        if changed:
            self._write(self._tracked_file, self.tracked)
        return changed

    @staticmethod
    def _write(path, data) -> None:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, path)

    async def _send_health(self) -> None:
        body = {"ha": HA_VERSION, "list": self._state["number"], "channel": self._channel, "dev": self._allow_dev,
                "ok": self.last_ok, "result": self.last_result[:200], "panels": self._panels.report()}
        try:
            async with async_get_clientsession(self._hass).post(
                    f"{SITE}/report", json=body, headers=self._headers(), timeout=aiohttp.ClientTimeout(total=15)) as resp:
                resp.raise_for_status()
            self._panels.sent()
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("nebula_ota: health report not sent: %s", err)

    async def async_forget(self) -> None:
        """Written down first, so a restart or a dead connection can't lose a delete request."""
        self._state["serials"] = sorted(self._panels.serials)
        await self._save_deletes()
        await self._pass_on_deletes()

    async def _save_deletes(self) -> None:
        self._state["forget"] = sorted(self._panels.forget)
        await self._hass.async_add_executor_job(self._write, self._list_file, self._state)

    async def _pass_on_deletes(self) -> None:
        for serial in sorted(self._panels.forget) if self._code else ():
            try:  # sent even with sharing off here: it may have been on before
                async with async_get_clientsession(self._hass).post(
                        f"{SITE}/forget", json={"serial": serial}, headers=self._headers(), timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    resp.raise_for_status()
            except (aiohttp.ClientError, TimeoutError) as err:
                _LOGGER.debug("nebula_ota: delete request not sent yet: %s", err)
                return
            self._panels.forget.discard(serial)
            await self._save_deletes()

    def is_auto(self, device: str, filename: str) -> dict | None:
        return self.tracked.get(device, {}).get(filename)
