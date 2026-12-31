"""The signed list of Nebula builds: check it, and pick what this home should have.

Pure functions (no Home Assistant imports) so the tests can run them directly.

The list is one JSON document with an Ed25519 signature made by a key that is never on the download
server. A home accepts it only if the signature matches a public key built in here, it hasn't expired,
and its number isn't lower than one already accepted.
"""

from __future__ import annotations

import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PREFIX = b"nebula-builds-list-v1\n"  # so the key can't be tricked into signing something else
APP_DEVICE = "nebula-panel"
CHANNELS = {"stable": ("stable",), "beta": ("stable", "beta"), "test": ("stable", "beta", "test")}
CLOCK_SLACK = 600
MAX_LIST = 1 << 20
_NAME = re.compile(r"^nebula-(panel|cosmos)-[A-Za-z0-9._+-]+\.(apk|zip)$")
_DEVICE = re.compile(r"^[a-z0-9_-]{1,40}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class ListError(Exception):
    """The list can't be used. The message is shown to the user."""


def version_key(v: str) -> tuple:
    k = [int(x) for x in re.findall(r"\d+", v)]
    while k and k[-1] == 0:
        k.pop()
    return tuple(k)


def verify(raw: bytes, keys: list[str], *, now: float, last_number: int = 0, first_key: int = 0,
           fresh: bool = True) -> tuple[dict, int]:
    """(list, index of the key that signed it). `first_key` drops keys before it, once a newer one was used.
    `fresh=False` re-reads a list this home already accepted: signature only, no expiry."""
    if len(raw) > MAX_LIST:
        raise ListError("the build list is too large")
    try:
        env = json.loads(raw)
        body, sig = env["list"].encode(), bytes.fromhex(env["sig"])
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise ListError("the build list can't be read") from err
    for i, k in enumerate(keys):
        if i < first_key:
            continue
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(k)).verify(sig, PREFIX + body)
            break
        except InvalidSignature:
            continue
    else:
        raise ListError("the build list isn't signed by Nebula")
    try:
        doc = json.loads(body)
        number, issued, expires = int(doc["number"]), int(doc["issued"]), int(doc["expires"])
        doc["builds"] = [_build(b) for b in doc["builds"]]
        doc["recalled"] = [str(s) for s in doc.get("recalled", [])]
    except (ValueError, KeyError, TypeError) as err:
        raise ListError("the build list is damaged") from err
    if fresh:
        if number < last_number:
            raise ListError(f"the build list is older than the last one (number {number}, had {last_number})")
        if issued > now + CLOCK_SLACK:
            raise ListError("this Home Assistant's clock is behind, so the list can't be checked yet")
        if expires < now:
            raise ListError("the build list has expired")
    return doc, i


def _build(b: dict) -> dict:
    out = {"device": b["device"], "filename": b["filename"], "version": b["version"], "size": int(b["size"]),
           "sha256": b["sha256"], "channel": b["channel"], "datetime": int(b["datetime"]),
           "notes": str(b.get("notes") or "")[:2000], "targets": [str(t) for t in b.get("targets") or []]}
    if not (_DEVICE.match(out["device"]) and _NAME.match(out["filename"]) and _SHA.match(out["sha256"])
            and out["channel"] in ("stable", "beta", "test", "dev") and out["size"] > 0):
        raise ValueError("bad build entry")
    return out


def for_channel(doc: dict, channel: str) -> list[dict]:
    """Builds every panel on this channel may see, newest version first."""
    gone = set(doc["recalled"])
    got = [b for b in doc["builds"] if b["channel"] in CHANNELS.get(channel, ("stable",)) and b["sha256"] not in gone]
    return sorted(got, key=lambda b: version_key(b["version"]), reverse=True)


def for_serials(doc: dict, serials: set[str]) -> list[dict]:
    """Builds sent to particular panels."""
    gone = set(doc["recalled"])
    got = [b for b in doc["builds"] if set(b["targets"]) & serials and b["sha256"] not in gone]
    return sorted(got, key=lambda b: version_key(b["version"]), reverse=True)


def wanted(doc: dict, channel: str, serials: set[str], *, app: bool, os: bool, dev: bool, keep: int) -> list[dict]:
    """What to keep on disk: the newest `keep` apps, one OS image, and anything sent to a panel here."""
    out: dict[str, dict] = {}
    per: dict[str, int] = {}
    for b in for_channel(doc, channel):
        is_app = b["device"] == APP_DEVICE
        if not (app if is_app else os) or per.get(b["device"], 0) >= (keep if is_app else 1):
            continue
        per[b["device"]] = per.get(b["device"], 0) + 1
        out[b["sha256"]] = b
    if dev:
        seen = set()
        for b in for_serials(doc, serials):
            k = (b["device"], tuple(b["targets"]))
            if k not in seen:
                seen.add(k)
                out[b["sha256"]] = b
    return list(out.values())
