"""Release picking for automatic downloads — run: python3 tests/test_releases.py"""

import importlib.util
import pathlib

p = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "nebula_ota" / "releases.py"
spec = importlib.util.spec_from_file_location("releases", p)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def rel(tag, when, names, pre=False, draft=False):
    assets = [{"name": n, "browser_download_url": f"https://x/{n}", "size": 10} for n in names]
    assets += [{"name": n + ".json", "browser_download_url": f"https://x/{n}.json"} for n in names]
    return {"tag_name": tag, "published_at": when, "prerelease": pre, "draft": draft, "assets": assets}


RELS = [
    rel("2.1.19", "2026-12-10", ["nebula-panel-2.1.19-186.apk"]),
    rel("2.1.21b", "2026-12-20", ["nebula-panel-2.1.21-188.apk"], pre=True),
    rel("2.1.20", "2026-12-17", ["nebula-panel-2.1.20-187.apk",
                                 "nebula-cosmos-18.1-20261217-UNOFFICIAL-checkers.zip"]),
    rel("draft", "2026-12-30", ["nebula-panel-9.9.9-999.apk"], draft=True),
    {"published_at": "2026-12-18", "assets": [  # no sidecar / unknown / unsafe names
        {"name": "nebula-panel-2.2.0-190.apk"}, {"name": "notes.txt"}, {"name": "notes.txt.json"},
        {"name": "../evil.apk"}, {"name": "../evil.apk.json"}]},
]


def names(plan, dev):
    return [c["name"] for c in plan.get(dev, [])]


def test():
    # Stable, app only, keep 2: newest two stable app builds; no draft, beta, OS or junk.
    p = r.plan(r.candidates(RELS, beta=False, want_app=True, want_os=False), keep=2)
    assert list(p) == ["nebula-panel"], p
    assert names(p, "nebula-panel") == ["nebula-panel-2.1.20-187.apk", "nebula-panel-2.1.19-186.apk"]

    # Beta includes the pre-release first; OS goes under its device.
    p = r.plan(r.candidates(RELS, beta=True, want_app=True, want_os=True), keep=1)
    assert names(p, "nebula-panel") == ["nebula-panel-2.1.21-188.apk"]
    assert names(p, "checkers") == ["nebula-cosmos-18.1-20261217-UNOFFICIAL-checkers.zip"]
    assert p["nebula-panel"][0]["channel"] == "beta"

    # Pruning: only auto-downloaded files of planned devices that fell out of the plan.
    tracked = {"nebula-panel": {"nebula-panel-2.1.18-185.apk": {}, "nebula-panel-2.1.20-187.apk": {}},
               "checkers": {"nebula-cosmos-old-checkers.zip": {}}}
    p = r.plan(r.candidates(RELS, beta=False, want_app=True, want_os=False), keep=2)
    assert r.prune(tracked, p) == [("nebula-panel", "nebula-panel-2.1.18-185.apk")]

    assert r.device_for("nebula-cosmos-x-checkers.zip") == "checkers"
    assert r.device_for("other.apk") is None


if __name__ == "__main__":
    test()
    print("ok")
