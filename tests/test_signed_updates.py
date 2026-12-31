"""Automatic downloads end to end in a test Home Assistant, from a pretend download site
(needs pytest-homeassistant-custom-component): pytest tests"""

import hashlib
import json
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.nebula_ota import const, fetch, signed

SITE, APK = const.SITE, b"fake apk bytes" * 1000
SHA, NAME = hashlib.sha256(APK).hexdigest(), "nebula-panel-2.2.10-245.apk"
MAIN, SPARE, STRANGER = (Ed25519PrivateKey.generate() for _ in range(3))


def the_list(key=MAIN, number=1, sha=SHA, recalled=(), expires=86400, channel="stable", targets=()):
    now = int(time.time())
    body = json.dumps({"number": number, "issued": now - 100, "expires": now + expires, "recalled": list(recalled), "builds": [
        {"device": "nebula-panel", "filename": NAME, "version": "2.2.10 build 245", "size": len(APK), "sha256": sha,
         "channel": channel, "datetime": now, "notes": "New", "targets": list(targets)}]})
    return json.dumps({"list": body, "sig": key.sign(signed.PREFIX + body.encode()).hex()})


@pytest.fixture
async def home(hass, tmp_path, aioclient_mock, monkeypatch):
    monkeypatch.setattr(fetch, "PUBLIC_KEYS", [k.public_key().public_bytes_raw().hex() for k in (MAIN, SPARE)])
    monkeypatch.setattr(fetch, "MIN_FREE", 0)
    monkeypatch.setattr(fetch, "RETRY_WAITS", ())

    class Home:
        folder = tmp_path / "nebula-panel"

        async def start(self, **opts):
            entry = MockConfigEntry(domain=const.DOMAIN, data={"builds_dir": str(tmp_path)}, options={"download_code": "code", **opts})
            entry.add_to_hass(hass)
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            self.data = hass.data[const.DOMAIN][entry.entry_id]
            return self

        async def check(self, text, apk=APK):
            aioclient_mock.clear_requests()
            aioclient_mock.get(f"{SITE}/list.json", text=text)
            aioclient_mock.get(f"{SITE}/builds/{SHA}/{NAME}", content=apk)
            await hass.services.async_call(const.DOMAIN, "check_releases", blocking=True)
            return self.data["fetcher"].last_result

        def offers(self, serial=None):
            return [b.version for b in self.data["store"].builds_for("nebula-panel", serial)]
    return Home()


def test_real_keys_are_built_in():
    assert len(const.PUBLIC_KEYS) == 2 and all(len(bytes.fromhex(k)) == 32 for k in const.PUBLIC_KEYS)


async def test_download_offer_and_recall(home):
    await home.start()
    assert await home.check(the_list()) == f"Downloaded {NAME}"
    assert (home.folder / NAME).read_bytes() == APK and home.offers() == ["2.2.10 build 245"]
    assert await home.check(the_list()) == "Up to date"
    await home.check(the_list(number=2, recalled=[SHA]))
    assert not home.offers() and not (home.folder / NAME).exists()


@pytest.mark.parametrize("text,why", [
    (lambda: the_list(STRANGER), "isn't signed by Nebula"),
    (lambda: the_list(expires=-1), "has expired"),
    (lambda: the_list().replace("245", "246"), "isn't signed by Nebula"),
    (lambda: "<html>", "can't be read"),
])
async def test_a_bad_list_changes_nothing(home, text, why):
    await home.start()
    assert why in await home.check(text())
    assert not home.offers() and not home.folder.exists()


async def test_old_list_and_old_key_refused(home):
    await home.start()
    await home.check(the_list(number=5))
    assert "older than the last one" in await home.check(the_list(number=4))
    await home.check(the_list(SPARE, number=6))  # the spare took over: the first key is no longer trusted
    assert "isn't signed by Nebula" in await home.check(the_list(MAIN, number=7))
    assert home.offers() == ["2.2.10 build 245"]


async def test_wrong_file_is_thrown_away(home):
    await home.start()
    assert "didn't match the signed list" in await home.check(the_list(), apk=APK[:-1] + b"X")
    assert not home.offers() and not list(home.folder.glob("*"))


async def test_by_hand_only_when_allowed(home):
    home.folder.mkdir()
    (home.folder / "nebula-panel-2.2.10-241.apk").write_bytes(b"by hand")
    await home.start()
    assert home.offers() == []
    home.data["store"].allow_manual = True
    assert home.offers() == ["2.2.10 build 241"]
    await home.check(the_list())
    assert home.offers() == ["2.2.10 build 245", "2.2.10 build 241"]
    assert (home.folder / "nebula-panel-2.2.10-241.apk").exists()


async def test_dev_build_only_reaches_its_panel(home):
    me = "Nebula Cosmos DEV 22104"
    await home.start(allow_dev=True)
    home.data["panels"].seen(me, {})
    await home.check(the_list(channel="dev", targets=[me]))
    assert home.offers(me) == ["2.2.10 build 245"] and home.offers() == [] and home.offers("Nebula Cosmos DEV 22105") == []


async def test_nothing_without_a_code(home):
    await home.start(download_code="")
    assert "no download code" in await home.check(the_list())
