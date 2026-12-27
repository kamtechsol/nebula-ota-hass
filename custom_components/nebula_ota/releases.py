"""Which GitHub release assets to download, and which old downloads to drop.

Pure functions (no Home Assistant imports) so tests/test_releases.py can run
them directly.

Release contract (what a published Nebula release looks like):
  * each build is a release asset plus a `<asset>.json` sidecar asset in the
    library's sidecar format: {"version", "romtype", "datetime", "id" (sha256), "size"}
  * `nebula-panel-<ver>-<code>.apk`      -> panel app, library device "nebula-panel"
  * `nebula-cosmos-<anything>-<dev>.zip` -> Nebula OS for device <dev>
  * a GitHub *pre-release* is the Beta channel; a normal release is Stable
  * an asset without its sidecar is ignored
"""

from __future__ import annotations

import re

APP_DEVICE = "nebula-panel"
_SAFE = re.compile(r"^[A-Za-z0-9._+-]+$")
_APP = re.compile(r"^nebula-panel-.+\.apk$")
_OS = re.compile(r"^nebula-cosmos-.+-(?P<device>[a-z0-9_]+)\.zip$")


def device_for(name: str) -> str | None:
    if _APP.match(name):
        return APP_DEVICE
    m = _OS.match(name)
    return m.group("device") if m else None


def candidates(releases: list[dict], beta: bool, want_app: bool, want_os: bool) -> list[dict]:
    """Every wanted build, newest release first."""
    out: list[dict] = []
    rels = [r for r in releases if not r.get("draft") and (beta or not r.get("prerelease"))]
    rels.sort(key=lambda r: r.get("published_at") or "", reverse=True)
    for rel in rels:
        assets = {a.get("name", ""): a for a in rel.get("assets", [])}
        for name, asset in assets.items():
            side = assets.get(name + ".json")
            dev = device_for(name)
            if not side or not dev or not _SAFE.match(name):
                continue
            if (dev == APP_DEVICE and not want_app) or (dev != APP_DEVICE and not want_os):
                continue
            out.append({
                "device": dev,
                "name": name,
                "url": asset.get("browser_download_url", ""),
                "json_url": side.get("browser_download_url", ""),
                "size": int(asset.get("size") or 0),
                "channel": "beta" if rel.get("prerelease") else "stable",
            })
    return out


def plan(cands: list[dict], keep: int) -> dict[str, list[dict]]:
    """The newest `keep` builds per device."""
    per: dict[str, list[dict]] = {}
    for c in cands:
        lst = per.setdefault(c["device"], [])
        if len(lst) < keep and all(x["name"] != c["name"] for x in lst):
            lst.append(c)
    return per


def prune(tracked: dict[str, dict], wanted: dict[str, list[dict]]) -> list[tuple[str, str]]:
    """Auto-downloaded files no longer in the plan. Devices the plan doesn't
    cover (a kind switched off) are left alone; hand-added files are never in
    `tracked`, so they're never touched."""
    drop = []
    for dev, names in tracked.items():
        if dev not in wanted:
            continue
        keep = {c["name"] for c in wanted[dev]}
        drop += [(dev, n) for n in names if n not in keep]
    return drop
