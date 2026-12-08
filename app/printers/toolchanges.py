#LICENSE
#
#Copyright (C) 2026 Printer Buddy <Sterling@dexabyte.ca>
#
#Originally created by: intensivecarebear80 on 2026-12-01
#
#for https://github.com/printer-buddy/printer-buddy
#
#SPDX-License-Identifier: AGPL-3.0-only
#
#Additional term (AGPL-3.0 section 7b, keep author credit): keep this header
#
#Additional term (AGPL-3.0 section 7c, mark changed versions): if you make any changes, you must include a CHANGELOG with all changes and their dates
"""Tool-change stats for multi-nozzle printers (Snapmaker U1, toolchangers): measured live from Moonraker's status.

A change starts when toolhead.extruder switches and ends when the toolhead is printing again (moving and extruding);
the filament pushed through in between is counted as purge. Both are approximate: they come from status updates a few
times a second, and a purge that already moves the head across the bed ends the window early."""
from __future__ import annotations

import math
import time

PRINT_SPEED = 5.0        # mm/s of head movement that counts as printing again
MAX_WINDOW = 900.0       # a change that hasn't finished after 15 minutes is closed (paused, stuck)
DENSITY = 1.24           # g/cm³ used to turn purge length into grams (PLA; most filaments are 1.0–1.3)


class ToolChanges:
    def __init__(self):
        self.reset()
        self.last: dict | None = None      # the finished print's summary

    def reset(self):
        self.active = False
        self.file = None
        self.started = 0.0
        self.ext = None
        self.window = None
        self.changes: list[dict] = []

    def summary(self, diameter: float = 1.75) -> dict:
        done = [c for c in self.changes if "secs" in c]
        per_tool: dict[str, int] = {}
        for c in self.changes:
            per_tool[c["to"]] = per_tool.get(c["to"], 0) + 1
        purge_mm = sum(c["purge"] for c in self.changes)
        area = math.pi * (diameter / 2) ** 2
        secs = sum(c["secs"] for c in done)
        return {"file": self.file, "started": self.started, "count": len(self.changes), "per_tool": per_tool,
                "secs": round(secs, 1), "avg_secs": round(secs / len(done), 1) if done else None,
                "longest_secs": round(max((c["secs"] for c in done), default=0), 1) or None,
                "purge_mm": round(purge_mm, 1), "purge_g": round(purge_mm * area * DENSITY / 1000, 1)}

    def tick(self, status: dict, diameter: float = 1.75, now: float | None = None) -> dict | None:
        """Feed the merged status after each update. Returns the finished print's summary once, when a print ends."""
        now = time.time() if now is None else now
        ps = status.get("print_stats") or {}
        state = ps.get("state")
        th = status.get("toolhead") or {}
        ext = th.get("extruder")
        if state not in ("printing", "paused"):
            if self.active:
                if self.window:
                    self._close(now)
                out = {**self.summary(diameter), "ended": now, "result": state or "unknown"}
                self.last = out
                self.reset()
                return out
            return None
        if not self.active:
            self.reset()
            self.active, self.file, self.started, self.ext = True, ps.get("filename"), now, ext
            return None
        pos = th.get("position") or []
        e = pos[3] if len(pos) > 3 and isinstance(pos[3], (int, float)) else None
        if ext and self.ext and ext != self.ext:
            if self.window:
                self._close(now)
            self.window = {"from": self.ext, "to": ext, "t0": now, "e": e, "purge": 0.0}
            self.changes.append(self.window)
        if ext:
            self.ext = ext
        w = self.window
        if w and state == "printing":
            if e is not None and w["e"] is not None:
                d = e - w["e"]
                if 0 < d < 500:          # forward extrusion only; a G92 reset or a retract doesn't count
                    w["purge"] += d
            if e is not None:
                w["e"] = e
            mr = status.get("motion_report") or {}
            printing = (mr.get("live_velocity") or 0) > PRINT_SPEED and (mr.get("live_extruder_velocity") or 0) > 0
            if (printing and now - w["t0"] > 1) or now - w["t0"] > MAX_WINDOW:
                self._close(now)
        return None

    def _close(self, now: float):
        w = self.window
        w["secs"] = now - w["t0"]
        w.pop("e", None)
        self.window = None
