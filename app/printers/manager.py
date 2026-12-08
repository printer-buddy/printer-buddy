#LICENSE
#
#Copyright (C) 2026  sterling motuz <Sterling@dexabyte.ca>
#
#for https://github.com/printer-buddy/printer-buddy
#
#SPDX-License-Identifier: AGPL-3.0-only
#
#Additional term (AGPL-3.0 section 7b, keep author credit): keep this header
#
#Additional term (AGPL-3.0 section 7c, mark changed versions): if you make any changes, you must include a CHANGELOG with all changes and their dates
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from .moonraker import MoonrakerClient, _pretty as pretty_sensor
from ..ai.detector import draw_box
from ..core.net import http_get
from ..core.notify import Notifier
from ..core.store import Store

log = logging.getLogger(__name__)
OFFLINE_GRACE = float(os.getenv("OFFLINE_GRACE", "60"))


def _event_for(prev: str | None, new: str | None) -> str | None:
    if prev is None or new is None or prev == new:
        return None
    if new == "printing":
        return "resumed" if prev == "paused" else "started"
    return {"paused": "paused", "complete": "finished", "error": "failed", "cancelled": "cancelled"}.get(new)


PREHEAT_MAX = 4 * 3600   # longest a chamber preheat may take
TEMP_ALERT_GAP = 2.0   # °C back inside a limit before the same alert can fire again


def toolchange_text(tc: dict) -> str:
    """"8 tool changes · 4m 12s · ≈3.1 g purge" for a tool-change summary."""
    secs = int(tc.get("secs") or 0)
    bits = [f"{tc['count']} tool change{'s' if tc['count'] != 1 else ''}", f"{secs // 60}m {secs % 60}s" if secs >= 60 else f"{secs}s"]
    if tc.get("purge_g"):
        bits.append(f"≈{tc['purge_g']} g purge")
    return " · ".join(bits)


class Manager:
    def __init__(self, store: Store, notifier: Notifier):
        self.store = store
        self.notifier = notifier
        self.clients: dict[int, MoonrakerClient] = {}
        self.rows: dict[int, dict] = {}
        self._last: dict[int, dict] = {}
        self._offline_timers: dict[int, asyncio.Task] = {}
        self._milestone: dict[int, int] = {}
        self._temp_rules: dict = {}
        self._preheat: dict[int, dict] = {}
        self._temp_rules_at = 0.0
        self._temp_fired: dict[tuple, float] = {}
        self.timelapse = None
        self.ai = None
        self.collect = None
        self._subs: set[asyncio.Queue] = set()

    async def start(self):
        from .native import migrate_bridged
        migrate_bridged(self.store)
        for row in self.store.list():
            self._spawn(row)

    async def stop(self):
        for t in self._offline_timers.values():
            t.cancel()
        await asyncio.gather(*(c.stop() for c in self.clients.values()))

    def _spawn(self, row: dict):
        self.rows[row["id"]] = row
        if row.get("kind") in ("bambu", "elegoo"):
            from .native import BridgeClient
            try:
                extra = json.loads(row.get("extra") or "{}")
            except ValueError:
                extra = {}
            c = BridgeClient(row["id"], row["host"], row["port"], row["api_key"], self._on_change, extra)
        else:
            c = MoonrakerClient(row["id"], row["host"], row["port"], row["api_key"], self._on_change)
        c.on_gcode = self._on_gcode
        c.on_toolchanges = self._on_toolchanges
        self.clients[row["id"]] = c
        c.start()

    def add(self, name: str, host: str, port: int, api_key: str | None, kind: str = "moonraker", extra: dict | None = None) -> dict:
        row = self.store.add(name, host, port, api_key, kind, extra)
        self._spawn(row)
        return self.view(row["id"])

    def rename(self, pid: int, name: str):
        self.store.update(pid, name=name)
        self.rows[pid]["name"] = name
        self._broadcast("printer", self.view(pid))

    def set_group(self, pid: int, group: str | None):
        self.store.update(pid, grp=group)
        self.rows[pid]["grp"] = group
        self._broadcast("printer", self.view(pid))

    @staticmethod
    def _cam_settings(row: dict) -> dict | None:
        if not row.get("cam"):
            return None
        cfg = json.loads(row["cam"])
        if "cams" not in cfg:
            cfg = {"main": 0, "cams": {"0": cfg}}
        return cfg

    def set_camera(self, pid: int, cfg: dict | None):
        value = json.dumps(cfg) if cfg else None
        self.store.update(pid, cam=value)
        self.rows[pid]["cam"] = value
        self._broadcast("printer", self.view(pid))

    def set_notify(self, pid: int, on: bool):
        self.store.update(pid, notify=1 if on else 0)
        self.rows[pid]["notify"] = 1 if on else 0
        self._broadcast("printer", self.view(pid))

    def ai_mode(self, pid: int) -> str:
        from ..ai.detector import DEFAULT_MODE, MODES
        m = (self.rows.get(pid) or {}).get("ai")
        return m if m in MODES else DEFAULT_MODE

    def set_ai_mode(self, pid: int, mode: str):
        self.store.update(pid, ai=mode)
        self.rows[pid]["ai"] = mode
        if self.ai:
            self.ai.refresh(pid, self.view(pid))
        self._broadcast("printer", self.view(pid))

    def set_order(self, ids: list[int]):
        ids = [i for i in ids if i in self.rows]
        self.store.set_order(ids)
        for pos, pid in enumerate(ids):
            self.rows[pid]["position"] = pos
            self._broadcast("printer", self.view(pid))

    async def remove(self, pid: int):
        c = self.clients.pop(pid, None)
        self.rows.pop(pid, None)
        self._last.pop(pid, None)
        if self.timelapse:
            self.timelapse.cancel(pid)
        if self.ai:
            self.ai.cancel(pid)
        if self.collect:
            self.collect.marks.pop(pid, None)
            self.collect.job.pop(pid, None)
        if t := self._offline_timers.pop(pid, None):
            t.cancel()
        self.store.delete(pid)
        if c:
            await c.stop()
        self._broadcast("removed", {"id": pid})

    def view(self, pid: int) -> dict:
        row = self.rows[pid]
        return {
            "id": pid, "name": row["name"], "host": row["host"], "port": row["port"], "kind": row.get("kind") or "moonraker",
            "has_api_key": bool(row["api_key"]), "group": row.get("grp"), "position": row.get("position"),
            "cam_settings": self._cam_settings(row), "notify": row.get("notify") != 0,
            "recording": self.timelapse.recording(pid) if self.timelapse else None,
            "preheat": {k: v for k, v in self._preheat[pid].items() if k != "task"} if pid in self._preheat else None,
            "ai": self.ai.status(pid) if self.ai else None,
            **self.clients[pid].view(),
        }

    def views(self) -> list[dict]:
        return [self.view(pid) for pid in self.clients]

    def _on_change(self, client: MoonrakerClient):
        pid = client.id
        if pid not in self.rows:
            return
        v = self.view(pid)
        prev = self._last.get(pid)
        self._last[pid] = v
        if prev:
            self._detect(pid, prev, v)
        self._check_temps(client, v)
        self._broadcast("printer", v)

    def _detect(self, pid: int, prev: dict, v: dict):
        if event := _event_for(prev["state"], v["state"]):
            self._emit(pid, event, v)
            if event == "started":
                self._milestone[pid] = 0
        if prev["state"] in ("printing", "paused") and v["state"] in ("complete", "cancelled", "error", "standby"):
            self.store.end_print_shares(pid)
        if self.timelapse:
            self.timelapse.on_change(pid, prev, v)
        if self.ai:
            self.ai.on_change(pid, prev, v)
        if self.collect:
            self._collect_on_change(pid, prev, v)
        step = self.notifier.progress_step()
        if step and v["state"] == "printing" and prev["state"] in ("printing", "paused"):
            reached = int(v["progress"] * 100) // step * step
            last = self._milestone.setdefault(pid, reached)
            if step <= reached < 100 and reached > last:
                self._milestone[pid] = reached
                self._emit(pid, "progress", {**v, "milestone": reached})
        # Klipper shut down / errored (MCU shutdown, thermal runaway, ...): wait a moment for the reason
        if v["connection"] == "online" and prev["klippy_state"] == "ready" and v["klippy_state"] in ("shutdown", "error"):
            asyncio.get_running_loop().call_later(
                2, lambda: self._emit(pid, "shutdown", self.view(pid)) if pid in self.rows else None)
        # lost the printer mid-print: alert only if it stays gone for OFFLINE_GRACE seconds
        if prev["connection"] == "online" and v["connection"] != "online" and prev["state"] in ("printing", "paused"):
            if pid not in self._offline_timers:
                self._offline_timers[pid] = asyncio.create_task(self._offline_check(pid, prev))
        elif v["connection"] == "online" and (t := self._offline_timers.pop(pid, None)):
            t.cancel()

    async def _offline_check(self, pid: int, before: dict):
        try:
            await asyncio.sleep(OFFLINE_GRACE)
            c = self.clients.get(pid)
            if c and c.connection != "online":
                self._emit(pid, "offline", before)
        finally:
            self._offline_timers.pop(pid, None)

    def _emit(self, pid: int, event: str, v: dict):
        self._broadcast("event", {"id": pid, "event": event, "name": v["name"]})
        if self.rows.get(pid, {}).get("notify") == 0:
            return
        if self.notifier.enabled and self.notifier.wants(event):
            asyncio.get_running_loop().create_task(self._notify(pid, event, v))

    def _ai_meta(self, pid: int) -> dict:
        st = (self.ai.state.get(pid) if self.ai else None) or {}
        return {"model": self.ai.model.tag if self.ai and self.ai.model else None,
                "score": st.get("score"), "top": st.get("top"), "scores": st.get("scores"),
                "threshold": self.ai.settings()["ai_threshold"] if self.ai else None}

    def _collect_on_change(self, pid: int, prev: dict, v: dict):
        event = _event_for(prev["state"], v["state"])
        if event == "started":
            self.collect.print_started(pid)
        elif event == "finished":
            self.collect.print_finished(pid, ok=True)
        elif event in ("failed", "cancelled"):
            self.collect.print_finished(pid, ok=False)
            asyncio.get_running_loop().create_task(self._collect_snapshot(pid, "print_failed", "pending"))
        if v["state"] == "printing" and self.collect.wants_print_snapshot(pid, v.get("progress") or 0):
            asyncio.get_running_loop().create_task(self._collect_snapshot(pid, "print", "waiting"))

    async def _collect_snapshot(self, pid: int, source: str, status: str):
        img = await self.snapshot(pid)
        row = self.rows.get(pid)
        if not img or not row:
            return
        if status == "waiting":
            self.collect.add_print_snapshot(pid, row["name"], img, self._ai_meta(pid))
        else:
            self.collect.add(pid, row["name"], img, source, status, meta=self._ai_meta(pid))

    async def save_for_ai(self, pid: int, label: str) -> dict | None:
        if self.collect:
            self.collect.rejected = None
        img = await self.snapshot(pid)
        row = self.rows.get(pid)
        if not img or not row or not self.collect:
            return None
        return self.collect.add(pid, row["name"], img, "user", "ready", label=label, meta=self._ai_meta(pid))

    def ai_update(self, pid: int):
        if pid in self.rows:
            self._broadcast("printer", self.view(pid))

    async def ai_alert(self, pid: int, label: str, score: float, image: bytes | None, mode: str,
                       box: list | None = None, again: bool = False):
        """mode "pause" pauses the print. again: the pause that follows an alert already sent
        (the failure held), so its photo isn't saved a second time."""
        c, row = self.clients.get(pid), self.rows.get(pid)
        if not c or not row:
            return
        paused = False
        if mode == "pause" and c.view().get("state") == "printing":
            try:
                await c.command("pause")
                paused = True
            except Exception as e:
                log.warning("AI: couldn't pause printer %s: %s", pid, e)
        nice = label.replace("_", " ")
        if self.collect and image and not again:
            item = self.collect.add(pid, row["name"], image, "alert", "pending", suggested=label,
                                    meta=self._ai_meta(pid))
            if item and self.ai:
                self.ai.state.setdefault(pid, {})["alert_item"] = item["id"]
        self._broadcast("event", {"id": pid, "event": "ai_failure", "name": row["name"],
                                  "label": label, "score": score, "paused": paused})
        if row.get("notify") == 0 or not self.notifier.enabled:
            return
        v = self.view(pid)
        title = f"{row['name']}: possible {nice} ({score * 100:.0f}%)"
        parts = [v.get("filename") or "unknown file", f"{v['progress'] * 100:.0f}% done",
                 "print paused - check it and resume or cancel" if paused else "check the print"]
        if image and box:
            try:
                image = draw_box(image, box, f"{nice} {score * 100:.0f}%")
            except Exception as e:
                log.info("AI: couldn't draw the box for printer %s: %s", pid, e)
        await self.notifier.send(title, " · ".join(parts), image)

    # ---- chamber preheat: run the printer's own heat-up command, wait for the chamber, then optionally start a print ----
    def preheat_settings(self, pid: int) -> dict:
        p = (self.store.settings().get("preheat") or {}).get(str(pid)) or {}
        return {"command": p.get("command") or "CHAMBER_HEAT", "target": p.get("target") or 50}

    def start_preheat(self, pid: int, target: float, command: str, file: str | None = None):
        c = self.clients[pid]
        cur = self._preheat.get(pid)
        if cur and cur["phase"] in ("heating", "finishing"):
            raise ValueError("already preheating")
        temp = self.view(pid).get("chamber")
        if temp is None:
            raise ValueError("this printer has no chamber sensor")
        allp = self.store.settings().get("preheat") or {}
        allp[str(pid)] = {"command": command, "target": target}
        self.store.save_settings({"preheat": allp})
        st = {"target": target, "command": command.replace("{target}", f"{target:g}"), "file": file, "since": time.time(),
              "start": temp, "phase": "heating", "error": None}
        self._preheat[pid] = st
        st["task"] = asyncio.get_running_loop().create_task(self._run_preheat(pid, c, st))
        self._broadcast("printer", self.view(pid))

    def cancel_preheat(self, pid: int):
        st = self._preheat.get(pid)
        if st and st["phase"] in ("heating", "finishing"):
            st["phase"] = "cancelled"
            st["task"].cancel()
        self._preheat.pop(pid, None)
        if pid in self.rows:
            self._broadcast("printer", self.view(pid))

    async def _run_preheat(self, pid: int, c: MoonrakerClient, st: dict):
        # the command may itself wait for the chamber (TEMPERATURE_WAIT), so it gets up to PREHEAT_MAX to finish
        macro = asyncio.get_running_loop().create_task(c._call("printer.gcode.script", {"script": st["command"]}, timeout=PREHEAT_MAX))
        try:
            while True:
                await asyncio.sleep(2)
                if macro.done() and macro.exception():
                    raise RuntimeError(f"{st['command'].split()[0]} failed: {macro.exception()}")
                t = self.view(pid).get("chamber") if pid in self.rows else None
                reached = t is not None and t >= st["target"] - 0.5
                st["phase"] = "finishing" if reached and not macro.done() else "heating"
                if reached and macro.done():
                    break
                if time.time() - st["since"] > PREHEAT_MAX:
                    raise RuntimeError("the chamber didn't reach its target within 4 hours")
                if pid in self.rows:
                    self._broadcast("printer", self.view(pid))
            st["phase"] = "ready"
            row = self.rows.get(pid) or {}
            self._broadcast("event", {"id": pid, "event": "preheat_ready", "name": row.get("name"), "target": st["target"]})
            if st["file"]:
                await c.start_print(st["file"])
                st["phase"] = "printing"
        except asyncio.CancelledError:
            macro.cancel()
            raise
        except Exception as e:
            st["phase"], st["error"] = "failed", str(e)
            log.warning("preheat on printer %s: %s", pid, e)
        if pid in self.rows:
            self._broadcast("printer", self.view(pid))

    # ---- temperature alerts: per-printer rules {sensor, above, below, printing}, stored in settings "temp_alerts" ----
    def temp_rules(self, pid: int) -> list[dict]:
        now = time.monotonic()
        if now - self._temp_rules_at > 5:     # status updates come several times a second; read the settings at most every 5 s
            self._temp_rules = self.store.settings().get("temp_alerts") or {}
            self._temp_rules_at = now
        return [r for r in self._temp_rules.get(str(pid), []) if isinstance(r, dict)]

    def set_temp_rules(self, pid: int, rules: list[dict]):
        allr = self.store.settings().get("temp_alerts") or {}
        allr[str(pid)] = rules
        self.store.save_settings({"temp_alerts": allr})
        self._temp_rules_at = 0.0
        for k in [k for k in self._temp_fired if k[0] == pid]:
            self._temp_fired.pop(k, None)

    def _check_temps(self, client: MoonrakerClient, v: dict):
        rules = self.temp_rules(client.id)
        if not rules or v.get("connection") != "online":
            return
        busy = v["state"] in ("printing", "paused")
        for r in rules:
            st = client.status.get(r.get("sensor"))
            t = st.get("temperature") if isinstance(st, dict) else None
            if not isinstance(t, (int, float)):
                continue
            for kind in ("above", "below"):
                lim = r.get(kind)
                key = (client.id, r["sensor"], kind)
                if not isinstance(lim, (int, float)) or (r.get("printing") and not busy):
                    self._temp_fired.pop(key, None)
                    continue
                # a "below" limit only counts once a print has run 10 minutes (the chamber may still be warming up)
                if kind == "below" and r.get("printing") and (v.get("print_duration") or 0) < 600:
                    continue
                bad = t > lim if kind == "above" else t < lim
                back = t <= lim - TEMP_ALERT_GAP if kind == "above" else t >= lim + TEMP_ALERT_GAP
                if bad and key not in self._temp_fired:
                    self._temp_fired[key] = time.time()
                    asyncio.get_running_loop().create_task(self._temp_alert(client.id, r["sensor"], t, lim, kind, v))
                elif back:
                    self._temp_fired.pop(key, None)

    async def _temp_alert(self, pid: int, sensor: str, t: float, lim: float, kind: str, v: dict):
        row = self.rows.get(pid)
        if not row:
            return
        label = pretty_sensor(sensor)
        self._broadcast("event", {"id": pid, "event": "temp_alert", "name": row["name"], "sensor": label,
                                  "temp": round(t, 1), "limit": lim, "kind": kind})
        if row.get("notify") == 0 or not self.notifier.enabled:
            return
        title = f"{row['name']}: {label} at {t:.0f}°C ({'over' if kind == 'above' else 'under'} {lim:g}°C)"
        parts = [f"printing {v.get('filename')} · {v['progress'] * 100:.0f}% done" if v["state"] in ("printing", "paused") else "not printing"]
        await self.notifier.send(title, " · ".join(parts), await self.snapshot(pid))

    def _on_toolchanges(self, client: MoonrakerClient, summary: dict):
        """Keep each print's tool-change summary (the last 30 per printer) for the history and the finish notification."""
        if client.id not in self.rows:
            return
        allstats = self.store.settings().get("toolchange_stats") or {}
        mine = [summary] + [x for x in allstats.get(str(client.id), []) if isinstance(x, dict)]
        allstats[str(client.id)] = mine[:30]
        self.store.save_settings({"toolchange_stats": allstats})

    def toolchange_stats(self, pid: int) -> list[dict]:
        return (self.store.settings().get("toolchange_stats") or {}).get(str(pid), [])

    def _on_gcode(self, client: MoonrakerClient, line: str):
        if client.id in self.rows:
            self._broadcast("gcode", {"id": client.id, "line": line})

    async def _notify(self, pid: int, event: str, v: dict):
        name, file = v["name"], v.get("filename") or "unknown file"
        if event == "offline":
            title, parts = f"{name}: went offline mid-print", [file, f"{v['progress'] * 100:.0f}% done"]
        elif event == "progress":
            title, parts = f"{name}: {v['milestone']}% done", [file]
            if v.get("eta"):
                m = int(v["eta"] // 60)
                parts.append(f"{m // 60}h {m % 60}m left" if m >= 60 else f"{m}m left")
        elif event == "shutdown":
            title, parts = f"{name}: Klipper {v['klippy_state']}", [v.get("klippy_message") or "no reason given"]
        else:
            title, parts = f"{name}: print {event}", [file]
            if event == "failed" and v.get("message"):
                parts.append(v["message"])
            if event in ("paused", "cancelled", "failed"):
                parts.append(f"{v['progress'] * 100:.0f}% done")
            if event == "finished" and v.get("print_duration"):
                m = int(v["print_duration"] // 60)
                parts.append(f"took {m // 60}h {m % 60}m" if m >= 60 else f"took {m}m")
            if event in ("finished", "failed", "cancelled"):
                c = self.clients.get(pid)
                tc = c.toolchanges.last if c else None
                if tc and tc.get("count") and time.time() - tc.get("ended", 0) < 120:
                    parts.append(toolchange_text(tc))
        image = await self.snapshot(pid) if event != "offline" else None
        await self.notifier.send(title, " · ".join(parts), image)

    def cam_transform(self, pid: int) -> tuple[bool, bool, int]:
        row, c = self.rows.get(pid), self.clients.get(pid)
        if not row or not c:
            return False, False, 0
        cs = self._cam_settings(row) or {}
        main = cs.get("main", 0)
        own = (cs.get("cams") or {}).get(str(main), {})
        cams = c.cams_info()
        mr = cams[min(main, len(cams) - 1)] if cams else {}
        pick = lambda k: own[k] if k in own else mr.get(k, 0 if k == "rotation" else False)
        return bool(pick("flip_h")), bool(pick("flip_v")), int(pick("rotation") or 0)

    async def snapshot(self, pid: int) -> bytes | None:
        c, row = self.clients.get(pid), self.rows.get(pid)
        if not c or not row:
            return None
        cam = (self._cam_settings(row) or {}).get("main", 0)
        if c.native_camera:
            return await c.native_camera.snapshot()
        if hasattr(c, "wake_camera"):
            await c.wake_camera()
        url = c.snapshot_url(cam)
        if not url or not url.startswith("http://"):
            return None
        try:
            status, _, data = await http_get(url, timeout=6)
            return data if status == 200 and data else None
        except Exception as e:
            log.info("snapshot for printer %s failed: %s", pid, e)
            return None

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        self._subs.discard(q)

    def _broadcast(self, kind: str, data: dict):
        for q in list(self._subs):
            try:
                q.put_nowait((kind, data))
            except asyncio.QueueFull:
                pass
