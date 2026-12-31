"""HTTP surface for Nebula OTA.

* GET /api/nebula_ota/v1/{device}/{build_type}/{incr}   (no auth) - update feed
* GET /api/nebula_ota/{device}                          (no auth) - update feed (alias)
* GET /api/nebula_ota/download/{device}/{filename}      (no auth) - the zip

All unauthenticated because the LineageOS Updater sends no HA credentials;
gated by the optional shared `?token=` secret from the config entry.
"""

from __future__ import annotations

import hmac
import logging
from http import HTTPStatus

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BASE_URL,
    CONF_TOKEN,
    DATA_PANELS,
    DATA_STORE,
    DEFAULT_CHANNEL,
    DOMAIN,
    DOWNLOAD_URL,
    FEED_URL,
    FEED_URL_EXTRA,
    DATA_FETCHER,
    FORGET_URL,
    REPORT_URL,
)

from .panels import clean_serial

_LOGGER = logging.getLogger(__name__)


def _entry_data(hass: HomeAssistant) -> dict:
    for value in hass.data.get(DOMAIN, {}).values():
        if isinstance(value, dict) and DATA_STORE in value:
            return value
    return {}


def _check_token(hass: HomeAssistant, request: web.Request) -> bool:
    want = _entry_data(hass).get(CONF_TOKEN) or ""
    if not want:
        return True
    got = request.query.get("token", "")
    return hmac.compare_digest(got, want)


def _base_url(hass: HomeAssistant, request: web.Request) -> str:
    """The address the panel just used, since that one works for it: no guessed port, no .local name."""
    return (_entry_data(hass).get(CONF_BASE_URL) or "").rstrip("/") or f"{request.scheme}://{request.host}"


def async_register_http(hass: HomeAssistant) -> None:
    hass.http.register_view(NebulaOtaFeedView())
    hass.http.register_view(NebulaOtaDownloadView())
    hass.http.register_view(NebulaOtaReportView())
    hass.http.register_view(NebulaOtaForgetView())


class NebulaOtaFeedView(HomeAssistantView):
    url = FEED_URL
    extra_urls = list(FEED_URL_EXTRA)
    name = "api:nebula_ota:feed"
    requires_auth = False

    async def get(
        self,
        request: web.Request,
        device: str,
        build_type: str = DEFAULT_CHANNEL,
        incr: str = "",
    ) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        data = _entry_data(hass)
        store = data.get(DATA_STORE)
        if store is None:
            return self.json_message("Nebula OTA not set up", HTTPStatus.SERVICE_UNAVAILABLE)
        if not _check_token(hass, request):
            return self.json_message("Forbidden", HTTPStatus.FORBIDDEN)

        serial = clean_serial(request.query.get("serial"))
        if serial:
            data[DATA_PANELS].seen(serial, {})
        builds = store.builds_for(device, serial)
        token = data.get(CONF_TOKEN) or None
        base = _base_url(hass, request)
        return self.json(
            {"response": [b.as_feed_entry(base, token) for b in builds]},
            headers={"Cache-Control": "no-store"},
        )


class NebulaOtaDownloadView(HomeAssistantView):
    url = DOWNLOAD_URL
    name = "api:nebula_ota:download"
    requires_auth = False

    async def get(self, request: web.Request, device: str, filename: str) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        store = _entry_data(hass).get(DATA_STORE)
        if store is None:
            return self.json_message("Nebula OTA not set up", HTTPStatus.SERVICE_UNAVAILABLE)
        if not _check_token(hass, request):
            return self.json_message("Forbidden", HTTPStatus.FORBIDDEN)

        build = store.get(device, filename)
        if build is None:
            return self.json_message("Unknown build", HTTPStatus.NOT_FOUND)

        # FileResponse handles Range / resume, which the Updater uses.
        return web.FileResponse(
            build.path,
            headers={
                "Content-Disposition": f'attachment; filename="{build.filename}"',
                "Cache-Control": "public, max-age=31536000, immutable",
            },
        )


class NebulaOtaReportView(HomeAssistantView):
    """A panel says which versions it runs and how its last update went."""

    url = REPORT_URL
    name = "api:nebula_ota:report"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        data = _entry_data(hass)
        if DATA_PANELS not in data:
            return self.json_message("Nebula OTA not set up", HTTPStatus.SERVICE_UNAVAILABLE)
        if not _check_token(hass, request):
            return self.json_message("Forbidden", HTTPStatus.FORBIDDEN)
        if (request.content_length or 1 << 20) > 4096:
            return self.json_message("Too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            body = await request.json()
        except ValueError:
            body = None
        serial = clean_serial(body.get("serial")) if isinstance(body, dict) else None
        if not serial:
            return self.json_message("Bad report", HTTPStatus.BAD_REQUEST)
        await self.take(hass, data, serial, body)
        return self.json({"ok": True})

    async def take(self, hass: HomeAssistant, data: dict, serial: str, body: dict) -> None:
        data[DATA_PANELS].seen(serial, body)


class NebulaOtaForgetView(NebulaOtaReportView):
    """Someone pressed Delete my data on a panel: forget it here, and pass the request on until it's confirmed."""

    url = FORGET_URL
    name = "api:nebula_ota:forget"

    async def take(self, hass: HomeAssistant, data: dict, serial: str, body: dict) -> None:
        data[DATA_PANELS].drop(serial)
        if fetcher := data.get(DATA_FETCHER):
            await fetcher.async_forget()
