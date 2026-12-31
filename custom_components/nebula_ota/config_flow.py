"""Config flow for Nebula OTA (single instance)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ALLOW_DEV,
    CONF_ALLOW_MANUAL,
    CONF_AUTO,
    CONF_AUTO_CHANNEL,
    CONF_CHECK_HOURS,
    CONF_CODE,
    CONF_DL_APP,
    CONF_DL_OS,
    CONF_KEEP,
    CONF_SHARE_HEALTH,
    DATA_FETCHER,
    DATA_STORE,
    DEFAULTS,
    CONF_BASE_URL,
    CONF_BUILDS_DIR,
    CONF_CHANNEL,
    CONF_TOKEN,
    DEFAULT_BUILDS_DIR,
    DEFAULT_CHANNEL,
    DOMAIN,
)
from .signed import APP_DEVICE


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_BUILDS_DIR, default=defaults.get(CONF_BUILDS_DIR, DEFAULT_BUILDS_DIR)
            ): str,
            vol.Optional(CONF_BASE_URL, default=defaults.get(CONF_BASE_URL, "")): str,
            vol.Optional(CONF_TOKEN, default=defaults.get(CONF_TOKEN, "")): str,
            vol.Optional(
                CONF_CHANNEL, default=defaults.get(CONF_CHANNEL, DEFAULT_CHANNEL)
            ): str,
        }
    )


class NebulaOtaConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(title="Nebula OTA", data=user_input)

        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return NebulaOtaOptionsFlow(config_entry)


def _pick(options: list[tuple[str, str]]) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(
        options=[SelectOptionDict(value=v, label=l) for v, l in options],
        mode=SelectSelectorMode.DROPDOWN))


def _when(ts: float) -> str:
    d = dt_util.as_local(dt_util.utc_from_timestamp(ts))
    day = "Today" if d.date() == dt_util.now().date() else d.strftime("%b %-d")
    return f"{day} {d.strftime('%-I:%M %p')}"


def _mb(n: int) -> str:
    return f"{round(n / 1_000_000)} MB"


class NebulaOtaOptionsFlow(OptionsFlow):
    def __init__(self, config_entry: ConfigEntry) -> None:
        # Current HA exposes config_entry as a read-only property (populated
        # by the flow manager) — assigning to it here throws and the options
        # dialog 500s. Keep our own reference instead. See the identical fix
        # in nebula-hass's NebulaOptionsFlow.
        self._entry = config_entry
        self._opts = {**DEFAULTS, **config_entry.data, **config_entry.options}

    def _live(self) -> dict:
        return self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) or {}

    def _save(self) -> FlowResult:
        return self.async_create_entry(title="", data=self._opts)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        o, live = self._opts, self._live()
        kinds = [k for k, on in (("panel app", o[CONF_DL_APP]), ("Nebula OS", o[CONF_DL_OS])) if on]
        auto = (f"On · {o[CONF_AUTO_CHANNEL].title()} channel · {' + '.join(kinds) or 'nothing selected'}"
                if o[CONF_AUTO] else "Off")
        fetcher, store = live.get(DATA_FETCHER), live.get(DATA_STORE)
        last = (f"{_when(fetcher.last_check)} · {fetcher.last_result}"
                if fetcher and fetcher.last_check else "Not checked yet")
        see = []
        if store:
            for dev in store.devices():
                if not (b := store.latest(dev)):
                    continue
                see.append(f"Nebula {b.version}" if dev == APP_DEVICE else f"Nebula OS {b.version}")
        return self.async_show_menu(
            step_id="init",
            menu_options=["auto", "library", "advanced"],
            description_placeholders={"auto": auto, "last": last, "see": " · ".join(see) or "Nothing yet"},
        )

    async def async_step_auto(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._opts.update(user_input)
            return self._save()
        o = self._opts
        return self.async_show_form(step_id="auto", data_schema=vol.Schema({
            vol.Required(CONF_AUTO, default=o[CONF_AUTO]): bool,
            vol.Optional(CONF_CODE, description={"suggested_value": o[CONF_CODE]}, default=""):
                TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Required(CONF_AUTO_CHANNEL, default=o[CONF_AUTO_CHANNEL]): _pick(
                [("stable", "Stable"), ("beta", "Beta"), ("test", "Test")]),
            vol.Required(CONF_CHECK_HOURS, default=str(o[CONF_CHECK_HOURS])): _pick(
                [("1", "Every hour"), ("3", "Every 3 hours"), ("6", "Every 6 hours"), ("12", "Every 12 hours"), ("24", "Once a day")]),
            vol.Required(CONF_DL_APP, default=o[CONF_DL_APP]): bool,
            vol.Required(CONF_DL_OS, default=o[CONF_DL_OS]): bool,
            vol.Required(CONF_KEEP, default=str(o[CONF_KEEP])): _pick(
                [("1", "Last release of each"), ("2", "Last 2 releases of each"), ("3", "Last 3 releases of each"), ("5", "Last 5 releases of each")]),
            vol.Required(CONF_SHARE_HEALTH, default=o[CONF_SHARE_HEALTH]): bool,
        }))

    async def async_step_library(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        live = self._live()
        fetcher, store = live.get(DATA_FETCHER), live.get(DATA_STORE)
        if user_input is not None:
            if user_input.get("check_now") and fetcher:
                self._entry.async_create_background_task(self.hass, fetcher.async_check(), "nebula_ota check now")
            return self._save()
        lines = []
        for dev in (store.devices() if store else []):
            lines.append(f"**{'Panel app' if dev == APP_DEVICE else f'Nebula OS ({dev})'}**")
            for b in store.on_disk(dev):
                auto = fetcher.is_auto(dev, b.filename) if fetcher else None
                how = f"downloaded · {auto['channel'].title()}" if auto else "added by hand"
                name = f"Nebula {b.version}" if dev == APP_DEVICE else b.version
                lines.append(f"{name} — {how} · {_mb(b.size)}")
            lines.append("")
        if fetcher and fetcher.last_check:
            lines.append(f"**Last check:** {'✅' if fetcher.last_ok else '⚠️'} {_when(fetcher.last_check)} — {fetcher.last_result}")
        else:
            lines.append("**Last check:** not checked yet")
        return self.async_show_form(
            step_id="library",
            data_schema=vol.Schema({vol.Optional("check_now", default=False): bool}),
            description_placeholders={"library": "\n".join(lines) or "Nothing yet"},
        )

    async def async_step_advanced(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._opts.update(user_input)
            return self._save()
        return self.async_show_form(step_id="advanced", data_schema=_schema(self._opts).extend({
            vol.Required(CONF_ALLOW_DEV, default=self._opts[CONF_ALLOW_DEV]): bool,
            vol.Required(CONF_ALLOW_MANUAL, default=self._opts[CONF_ALLOW_MANUAL]): bool,
        }))
