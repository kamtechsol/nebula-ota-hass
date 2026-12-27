"""Automatic downloads end to end in a test Home Assistant (needs
pytest-homeassistant-custom-component): pytest tests/test_auto_download.py"""

import hashlib
import json

from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.nebula_ota.const import DOMAIN, RELEASES_API

APK = b"fake apk bytes" * 1000
NAME = "nebula-panel-2.1.20-187.apk"


def release(sha):
    meta = {"version": "2.1.20", "romtype": "app", "datetime": 1797545227, "id": sha, "size": len(APK)}
    return [{"tag_name": "2.1.20", "published_at": "2026-12-17", "prerelease": False, "draft": False,
             "assets": [{"name": NAME, "browser_download_url": "https://dl/a.apk", "size": len(APK)},
                        {"name": NAME + ".json", "browser_download_url": "https://dl/a.json"}]}], meta


async def setup(hass, tmp_path, **opts):
    entry = MockConfigEntry(domain=DOMAIN, data={"builds_dir": str(tmp_path)}, options=opts)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_download_prune_and_options(hass, tmp_path, aioclient_mock):
    rels, meta = release(hashlib.sha256(APK).hexdigest())
    aioclient_mock.get(RELEASES_API, json=rels)
    aioclient_mock.get("https://dl/a.json", text=json.dumps(meta))
    aioclient_mock.get("https://dl/a.apk", content=APK)
    # a hand-added build that must never be touched
    (tmp_path / "nebula-panel").mkdir()
    (tmp_path / "nebula-panel" / "nebula-panel-1.8.35-85.apk").write_bytes(b"old")
    (tmp_path / "nebula-panel" / "nebula-panel-1.8.35-85.apk.json").write_text(
        json.dumps({"version": "1.8.35", "datetime": 1789165051, "id": "1" * 64}))
    entry = await setup(hass, tmp_path)

    await hass.services.async_call(DOMAIN, "check_releases", blocking=True)
    got = tmp_path / "nebula-panel" / NAME
    assert got.read_bytes() == APK
    assert json.loads((tmp_path / "nebula-panel" / (NAME + ".json")).read_text())["version"] == "2.1.20"
    assert NAME in json.loads((tmp_path / ".nebula_ota_auto.json").read_text())["nebula-panel"]
    fetcher = hass.data[DOMAIN][entry.entry_id]["fetcher"]
    assert fetcher.last_result == f"Downloaded {NAME}", fetcher.last_result

    # feed now offers it first
    store = hass.data[DOMAIN][entry.entry_id]["store"]
    assert store.latest("nebula-panel").version == "2.1.20"

    await hass.services.async_call(DOMAIN, "check_releases", blocking=True)
    assert fetcher.last_result == "Up to date"

    # Options: menu with the status, library page, then save the auto page.
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] == FlowResultType.MENU and r["menu_options"] == ["auto", "library", "advanced"]
    assert "On · Stable channel · panel app" == r["description_placeholders"]["auto"]
    assert r["description_placeholders"]["see"] == "Nebula 2.1.20"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "library"})
    lib = r["description_placeholders"]["library"]
    assert "✅ Nebula 2.1.20 — newest · downloaded · Stable" in lib and "added by hand" in lib, lib
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "auto"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "auto_download": True, "auto_channel": "beta", "check_hours": "12",
        "download_app": True, "download_os": False, "keep": "1"})
    assert r["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options["auto_channel"] == "beta" and entry.options["builds_dir"] == str(tmp_path)
    assert (tmp_path / "nebula-panel" / "nebula-panel-1.8.35-85.apk").exists()


async def test_bad_checksum_is_discarded(hass, tmp_path, aioclient_mock):
    rels, meta = release("0" * 64)
    aioclient_mock.get(RELEASES_API, json=rels)
    aioclient_mock.get("https://dl/a.json", text=json.dumps(meta))
    aioclient_mock.get("https://dl/a.apk", content=APK)
    entry = await setup(hass, tmp_path)
    await hass.services.async_call(DOMAIN, "check_releases", blocking=True)
    fetcher = hass.data[DOMAIN][entry.entry_id]["fetcher"]
    assert "checksum didn't match" in fetcher.last_result and not fetcher.last_ok
    assert not list((tmp_path / "nebula-panel").glob("*"))


async def test_no_releases_yet(hass, tmp_path, aioclient_mock):
    aioclient_mock.get(RELEASES_API, status=404)
    entry = await setup(hass, tmp_path)
    await hass.services.async_call(DOMAIN, "check_releases", blocking=True)
    assert hass.data[DOMAIN][entry.entry_id]["fetcher"].last_result == "Couldn't check: no releases published yet"
