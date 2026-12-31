"""The panels linked to this Home Assistant: serial, versions, last update. Kept in memory only."""

from __future__ import annotations

import re
import time

_SERIAL = re.compile(r"^Nebula Cosmos (DEV )?\d{5}$")
_TEXT = ("app", "os", "result", "result_version", "error", "device_id")
_NUMBERS = ("free_mb", "uptime_h", "restarts")
MAX_PANELS = 50


def clean_serial(v) -> str | None:
    return v if isinstance(v, str) and _SERIAL.match(v) else None


class Panels:
    def __init__(self) -> None:
        self._all: dict[str, dict] = {}
        self.known: set[str] = set()  # seen before the last restart
        self.shared: set[str] = set()  # serials two different panels here both use
        self._fresh: set[str] = set()  # reported since the last time we passed anything on
        self.forget: set[str] = set()  # delete requests the download site hasn't confirmed yet

    def seen(self, serial: str, report: dict) -> None:
        if serial not in self._all and len(self._all) >= MAX_PANELS:
            return
        row = self._all.setdefault(serial, {"serial": serial})
        got = {k: str(report[k])[:60] for k in _TEXT if isinstance(report.get(k), (str, int))}
        got |= {k: int(report[k]) for k in _NUMBERS if type(report.get(k)) in (int, float)}
        if (new := got.get("device_id")) and (old := row.get("device_id")) and new != old:
            self.shared.add(serial)
        row.update(got, seen=int(time.time()))
        if report:  # an update check alone isn't a report
            self.forget.discard(serial)
            self._fresh.add(serial)

    def drop(self, serial: str) -> None:
        """Someone pressed Delete my data on a panel."""
        self._all.pop(serial, None)
        self.known.discard(serial)
        self.shared.discard(serial)
        self._fresh.discard(serial)
        if len(self.forget) < MAX_PANELS:
            self.forget.add(serial)

    @property
    def serials(self) -> set[str]:
        return set(self._all) | self.known

    def sent(self) -> None:
        self._fresh.clear()

    def report(self) -> list[dict]:
        """What leaves the house: only panels that agreed and reported since last time. No names, no addresses."""
        return [{**{k: v for k, v in r.items() if k != "device_id"}, "shared": r["serial"] in self.shared}
                for r in self._all.values() if r["serial"] in self._fresh]
