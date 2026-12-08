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
import re
import itertools
import json
import logging
import math
import time
from typing import Callable

import uuid

from .toolchanges import ToolChanges
from ..core.net import HandshakeError, WebSocket, get_json, http_get, http_post, http_post_stream, http_stream

log = logging.getLogger(__name__)
VERSION = "0.1.0"
ETA_MODE = "file"

SUBSCRIBE = {
    "print_stats": None,
    "idle_timeout": ["state"],
    "extruder": ["temperature", "target", "power", "pressure_advance", "smooth_time", "can_extrude"],
    "heater_bed": ["temperature", "target", "power"],
    "display_status": ["progress", "message"],
    "virtual_sdcard": ["progress", "is_active", "file_position", "file_size"],
    "webhooks": ["state", "state_message"],
    "configfile": ["warnings", "save_config_pending", "save_config_pending_items"],
    "gcode_move": ["speed_factor", "extrude_factor", "homing_origin", "gcode_position"],
    "toolhead": ["homed_axes", "position", "axis_minimum", "axis_maximum", "extruder",
                 "max_velocity", "max_accel", "square_corner_velocity", "minimum_cruise_ratio", "max_accel_to_decel"],
}

SENSOR_PREFIXES = ("temperature_sensor ", "temperature_fan ", "heater_generic ")
FAN_PREFIXES = ("heater_fan ", "controller_fan ", "fan_generic ")
EXTRA_HEATER = re.compile(r"extruder\d+")
TEMP_ONLY_PREFIXES = ("tmc2240 ", "tmc5262 ", "temperature_probe ")
ENV_PREFIXES = ("aht10 ", "bme280 ", "htu21d ", "sgp40 ", "sht3x ")
TEMP_ONLY = {"z_thermal_adjust"}
CHAMBER = re.compile(r"^\S+ (?:.*(?:chamber|cavity|enclosure).*|case)$", re.I)
OUTPUT_PREFIXES = ("output_pin ", "led ", "neopixel ", "dotstar ", "pca9533 ", "pca9632 ")
FSENSOR_PREFIXES = ("filament_switch_sensor ", "filament_motion_sensor ")
MMU_FIELDS = ["enabled", "num_gates", "gate", "tool", "unit", "filament", "filament_pos", "action", "has_bypass", "is_in_print",
              "gate_status", "gate_material", "gate_color", "gate_filament_name", "gate_temperature", "gate_remaining"]
FEATURES = ("quad_gantry_level", "z_tilt", "bed_mesh", "exclude_object", "firmware_retraction", "probe", "bltouch",
            "safe_z_home", "screws_tilt_adjust")


HELPER_MACROS = {"load": ("LOAD_FILAMENT", "FILAMENT_LOAD", "M701"), "unload": ("UNLOAD_FILAMENT", "FILAMENT_UNLOAD", "M702"),
                 "clean": ("CLEAN_NOZZLE", "NOZZLE_CLEAN", "WIPE_NOZZLE", "NOZZLE_WIPE", "G12"),
                 "park": ("PARK_TOOLHEAD", "TOOLHEAD_PARK", "G27")}


_PARAM_RE = re.compile(r"""params\s*(?:\.\s*([A-Za-z_]\w*)|\[\s*['"]([A-Za-z_]\w*)['"]\s*\])(?:\s*\|\s*default\s*\(\s*([^,)]*))?""")


def _macro_params(gcode: str) -> list[dict]:
    out: dict[str, str | None] = {}
    for m in _PARAM_RE.finditer(gcode):
        name = (m.group(1) or m.group(2)).upper()
        if name in ("RAWPARAMS",):
            continue
        d = (m.group(3) or "").strip().strip("'\"") or None
        if name not in out or (out[name] is None and d is not None):
            out[name] = d
    return [{"name": k, "default": v} for k, v in list(out.items())[:20]]


def _pretty(obj: str) -> str:
    named = {"extruder": "Nozzle", "heater_bed": "Bed", "fan": "Part fan"}
    if obj in named:
        return named[obj]
    if obj.startswith("extruder"):
        return f"Nozzle {obj[8:]}"
    if obj.startswith("tmc"):
        st = obj.split(" ", 1)[1] if " " in obj else obj
        return f"{st.removeprefix('stepper_').replace('_', ' ').upper()} driver"
    name = obj.split(" ", 1)[1] if " " in obj else obj
    return re.sub(r"\bMcu\b", "MCU", name.replace("_", " ").title())


class AuthError(Exception):
    pass


class RPCError(Exception):
    pass


def _merge(dst: dict, src: dict):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


class MoonrakerClient:
    def __init__(self, printer_id: int, host: str, port: int, api_key: str | None,
                 on_change: Callable[["MoonrakerClient"], None]):
        self.id, self.host, self.port, self.api_key = printer_id, host, port, api_key
        self._on_change = on_change
        self.on_gcode: Callable[["MoonrakerClient", str], None] | None = None
        # called with this client and a print's tool-change summary when a print ends (see toolchanges.py)
        self.on_toolchanges: Callable[["MoonrakerClient", dict], None] | None = None
        self.toolchanges = ToolChanges()
        self.connection = "connecting"
        self.error: str | None = None
        self.klippy_state: str | None = None
        self.klippy_message: str | None = None
        self.moonraker_warnings: list[str] = []
        self.failed_components: list[str] = []
        self.components: list[str] = []
        self.status: dict = {}
        self.webcams: list[dict] = []
        self._cam_woke = 0.0
        self.extras: list[str] = []
        self.env: dict[str, str] = {}
        self.filament_diameter = 1.75
        self.nozzle_diameter = 0.4
        self.force_move = False
        self.max_z_accel = 100.0
        self.limits_default: dict = {}
        self.multi_steppers: list[str] = []
        self.steppers: list[str] = []
        self.pa_config = {"pressure_advance": 0.0, "smooth_time": 0.04}
        self.has_materials = False
        self.has_purifier = False
        self.beacon_models: list[str] | None = None
        self.macros: list[dict] = []
        self.pwm_pins: set[str] = set()
        self.native_camera = None
        self._thumbs: dict[str, tuple[str, bytes] | None] = {}
        self._qmeta: dict[str, tuple[float, dict]] = {}
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._ws: WebSocket | None = None
        self._task: asyncio.Task | None = None

    def start(self):
        self._task = asyncio.create_task(self._run(), name=f"moonraker-{self.id}")

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def _run(self):
        backoff = 1.0
        while True:
            started = time.monotonic()
            try:
                await self._session()
                self._set(connection="offline", error="connection closed")
            except asyncio.CancelledError:
                raise
            except AuthError as e:
                self._set(connection="auth_error", error=str(e))
                backoff = 60.0
            except Exception as e:
                self._set(connection="offline", error=f"{type(e).__name__}: {e}" if str(e) else type(e).__name__)
            if time.monotonic() - started > 60:
                backoff = 1.0
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    async def _session(self):
        url = f"ws://{self.host}:{self.port}/websocket"
        if self.api_key:
            status, data = await get_json(f"http://{self.host}:{self.port}/access/oneshot_token",
                                          {"X-Api-Key": self.api_key})
            if status in (401, 403):
                raise AuthError("API key rejected")
            if status == 200 and isinstance(data, dict):
                url += "?token=" + str(data.get("result", ""))
        try:
            ws = await WebSocket.connect(url)
        except HandshakeError as e:
            if e.status in (401, 403):
                raise AuthError("Moonraker requires an API key") from e
            raise
        self._ws = ws
        reader = asyncio.create_task(self._reader(ws))
        pinger = asyncio.create_task(self._pinger(ws))
        try:
            try:
                await self._call("server.connection.identify", {
                    "client_name": "printer-monitor", "version": VERSION, "type": "other",
                    "url": "https://github.com/",
                })
            except RPCError:
                pass
            info = await self._call("server.info")
            self._set(connection="online", error=None, klippy_state=info.get("klippy_state"),
                      moonraker_warnings=[str(w) for w in info.get("warnings") or []],
                      failed_components=[str(c) for c in info.get("failed_components") or []],
                      components=[str(c) for c in info.get("components") or []])
            await self._load_webcams()
            if info.get("klippy_state") == "ready":
                await self._subscribe()
            else:
                await self._load_klippy_message()
            await reader
        finally:
            reader.cancel()
            pinger.cancel()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("disconnected"))
            self._pending.clear()
            await ws.close()
            self._ws = None

    async def _pinger(self, ws: WebSocket):
        while not ws.closed:
            await asyncio.sleep(20)
            if time.monotonic() - ws.last_rx > 65:
                log.info("printer %s: no data for 65s, reconnecting", self.id)
                ws.abort()
                return
            try:
                await ws.ping()
            except Exception:
                ws.abort()
                return

    async def _call(self, method: str, params: dict | None = None, timeout: float = 10.0):
        if not self._ws:
            raise ConnectionError("not connected")
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        msg = {"jsonrpc": "2.0", "method": method, "id": rid}
        if params is not None:
            msg["params"] = params
        try:
            await self._ws.send_text(json.dumps(msg))
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    async def _reader(self, ws: WebSocket):
        while (raw := await ws.recv()) is not None:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            rid = msg.get("id")
            if rid is not None and rid in self._pending:
                fut = self._pending[rid]
                if fut.done():
                    continue
                if "error" in msg:
                    err = msg["error"]
                    fut.set_exception(RPCError(err.get("message", str(err)) if isinstance(err, dict) else str(err)))
                else:
                    fut.set_result(msg.get("result"))
                continue
            self._notification(msg.get("method"), msg.get("params") or [])
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("disconnected"))

    def _notification(self, method: str | None, params: list):
        if method == "notify_status_update" and params and isinstance(params[0], dict):
            _merge(self.status, params[0])
            done = self.toolchanges.tick(self.status, self.filament_diameter)
            if done and done["count"] and self.on_toolchanges:
                try:
                    self.on_toolchanges(self, done)
                except Exception:
                    log.exception("on_toolchanges handler failed")
            self._changed()
        elif method == "notify_klippy_ready":
            self._set(klippy_state="ready", klippy_message=None)
            asyncio.create_task(self._safe(self._subscribe()))
            asyncio.create_task(self._safe(self._load_server_notes()))
        elif method == "notify_klippy_shutdown":
            self._set(klippy_state="shutdown")
            asyncio.create_task(self._safe(self._load_klippy_message()))
        elif method == "notify_klippy_disconnected":
            self._set(klippy_state="disconnected", klippy_message=None)
            asyncio.create_task(self._safe(self._load_server_notes()))
        elif method == "notify_gcode_response" and params:
            if self.on_gcode:
                try:
                    self.on_gcode(self, str(params[0]))
                except Exception:
                    log.exception("on_gcode handler failed")
        elif method == "notify_webcams_changed":
            asyncio.create_task(self._safe(self._load_webcams()))

    async def _safe(self, coro):
        try:
            await coro
        except Exception as e:
            log.warning("printer %s: %s", self.id, e)

    async def _load_klippy_message(self):
        try:
            res = await self._call("printer.info")
            self._set(klippy_state=res.get("state", self.klippy_state), klippy_message=res.get("state_message"))
        except RPCError:
            pass   # Klipper not connected: printer.info only works once it is

    async def _load_server_notes(self):
        info = await self._call("server.info")
        self._set(moonraker_warnings=[str(w) for w in info.get("warnings") or []],
                  failed_components=[str(c) for c in info.get("failed_components") or []],
                  components=[str(c) for c in info.get("components") or []])

    async def _subscribe(self):
        objects = dict(SUBSCRIBE)
        try:
            names = (await self._call("printer.objects.list") or {}).get("objects", [])
        except (RPCError, asyncio.TimeoutError):
            names = []
        self.extras = [n for n in names
                       if n.startswith(SENSOR_PREFIXES + FAN_PREFIXES + TEMP_ONLY_PREFIXES) or n in TEMP_ONLY or n == "fan"
                       or EXTRA_HEATER.fullmatch(n)]
        for n in self.extras:
            objects[n] = ["temperature"] if n.startswith(TEMP_ONLY_PREFIXES) or n in TEMP_ONLY else None
        # humidity / pressure / gas of a temperature_sensor live in a second object named after its sensor chip
        self.env = {n.split(" ", 1)[1]: n for n in names if n.startswith(ENV_PREFIXES)}
        for n in self.env.values():
            objects[n] = ["humidity", "pressure", "gas"]
        if "exclude_object" in names:
            objects["exclude_object"] = None
        if "printer_notices" in names:
            objects["printer_notices"] = None
        if "box" in names:   # Creality K2 CFS
            objects["box"] = None
        for n in names:   # AFC (Box Turtle, Night Owl…): the AFC object, its units and its lanes
            if n == "AFC" or n.startswith("AFC_"):
                objects[n] = None
        if "beacon" in names:
            objects["beacon"] = None
        # per-nozzle filament info and a purifier/top-cover accessory (seen on the Snapmaker U1)
        self.has_materials = "print_task_config" in names
        self.has_purifier = "purifier" in names
        if self.has_materials:
            objects["print_task_config"] = None
        if self.has_purifier:
            objects["purifier"] = None
        self.outputs = [n for n in names if n.startswith(OUTPUT_PREFIXES)]
        self.fsensors = [n for n in names if n.startswith(FSENSOR_PREFIXES)]
        self.features = {f: f in names for f in FEATURES}
        self.extruders = sorted(n for n in names if n == "extruder" or (n.startswith("extruder") and n[8:].isdigit()))
        for n in self.outputs + self.fsensors:
            objects[n] = None
        if "mmu" in names:
            objects["mmu"] = MMU_FIELDS
            objects["mmu_machine"] = None
        for n in ("manual_probe", "bed_screws", "screws_tilt_adjust"):
            if n in names:
                objects[n] = None
        if "motion_report" in names:
            objects["motion_report"] = ["live_velocity", "live_extruder_velocity"]
        self.led_effects = [n for n in names if n.startswith("led_effect ")]
        for n in self.led_effects:
            objects[n] = ["enabled"]
        self.pause_layer = "gcode_macro SET_PAUSE_AT_LAYER" in names or "gcode_macro SET_PAUSE_NEXT_LAYER" in names
        self.tool_macros = sorted((n for n in names if re.fullmatch(r"gcode_macro [Tt]\d+", n)), key=lambda n: int(n.split(" ", 1)[1][1:]))
        for n in self.tool_macros:
            objects[n] = None
        self.tc_tools = sorted(n for n in names if n.startswith("tool "))
        if "toolchanger" in names:
            objects["toolchanger"] = None
        for n in self.tc_tools:
            objects[n] = None
        if "gcode_macro SET_PRINT_STATS_INFO" in names:
            objects["gcode_macro SET_PRINT_STATS_INFO"] = ["pause_next_layer", "pause_at_layer"]
        for n in ("bed_mesh", "firmware_retraction", "quad_gantry_level", "z_tilt"):
            if n in names:
                objects[n] = ["profile_name", "profiles"] if n == "bed_mesh" else None
        await self._load_macros([n[len("gcode_macro "):] for n in names if n.startswith("gcode_macro ")])
        res = await self._call("printer.objects.subscribe", {"objects": objects})
        self.status = (res or {}).get("status", {})
        try:
            cfg = ((await self._call("printer.objects.query", {"objects": {"configfile": ["settings"]}}) or {})
                   .get("status", {}).get("configfile", {}).get("settings", {}))
            self.filament_diameter = float((cfg.get("extruder") or {}).get("filament_diameter") or 1.75)
            self.nozzle_diameter = float((cfg.get("extruder") or {}).get("nozzle_diameter") or 0.4)
            pr = cfg.get("printer") or {}
            self.beacon_models = [k[len("beacon model "):] for k in cfg if k.startswith("beacon model ")] if "beacon" in cfg else None
            self.force_move = bool((cfg.get("force_move") or {}).get("enable_force_move")) and pr.get("kinematics") not in ("delta", "polar", "rotary_delta", "winch")
            ma = float(pr.get("max_accel") or 100)
            self.max_z_accel = float(pr.get("max_z_accel") or ma)
            self.limits_default = {"max_velocity": float(pr.get("max_velocity") or 100), "max_accel": ma,
                                   "square_corner_velocity": float(pr.get("square_corner_velocity") or 5),
                                   "minimum_cruise_ratio": float(pr.get("minimum_cruise_ratio") or 0.5),
                                   "max_accel_to_decel": float(pr.get("max_accel_to_decel") or ma / 2)}
            self.multi_steppers = [a for a in "xyz" if f"stepper_{a}1" in cfg]
            self.steppers = sorted(k for k in cfg if k.startswith("stepper_"))
            ex = cfg.get("extruder") or {}
            self.pa_config = {"pressure_advance": float(ex.get("pressure_advance") or 0), "smooth_time": float(ex.get("pressure_advance_smooth_time") or 0.04)}
        except (RPCError, asyncio.TimeoutError, ValueError, TypeError):
            pass
        self._changed()

    async def _load_macros(self, names: list[str]):
        desc = {}
        try:
            res = await self._call("printer.objects.query", {"objects": {"configfile": ["settings"]}})
            settings = ((res or {}).get("status", {}).get("configfile", {}) or {}).get("settings", {}) or {}
            self.config_sections = set(settings)
            self.z_endstop = (settings.get("stepper_z") or {}).get("position_endstop") is not None
            desc = {k[len("gcode_macro "):]: (v or {}).get("description") for k, v in settings.items()
                    if k.startswith("gcode_macro ")}
            params = {k[len("gcode_macro "):]: _macro_params((v or {}).get("gcode") or "") for k, v in settings.items()
                      if k.startswith("gcode_macro ")}
            # a pin without its own config section (a module's virtual switch) is on/off
            self.pwm_pins = {k for k, v in settings.items() if k.startswith("output_pin ") and (v or {}).get("pwm")}
        except (RPCError, asyncio.TimeoutError):
            params = {}
        self.macros = sorted(({"name": n.upper(), "description": desc.get(n.lower()) or desc.get(n) or None,
                               "params": params.get(n.lower()) or params.get(n) or []}
                              for n in names if not n.startswith("_")), key=lambda m: m["name"])

    @staticmethod
    def _layers(ps: dict, meta: dict, pos, duration: float) -> dict:
        # Klipper only knows the layer if the file calls SET_PRINT_STATS_INFO. Without it, work it out like
        # Fluidd does (store/printer/getters.ts getPrintLayer / getPrintLayers): from the nozzle height and the file's layer heights.
        info = ps.get("info") or {}
        layer, total, from_z = info.get("current_layer"), info.get("total_layer"), False
        flh, lh = meta.get("first_layer_height"), meta.get("layer_height")
        if not isinstance(layer, (int, float)):
            layer = None
            if duration > 0 and flh is not None and lh and pos and len(pos) >= 3:
                n = math.ceil((pos[2] - flh) / lh + 1)
                if n > 0:
                    layer, from_z = n, True
        if not isinstance(total, (int, float)):
            total = meta.get("layer_count")
            if total is None and flh is not None and lh and meta.get("object_height") is not None:
                n = math.ceil((meta["object_height"] - flh) / lh + 1)
                total = n if n > 0 else None
        return {"layer": layer, "total_layers": total, "layer_from_z": from_z}

    async def _load_meta(self, fname: str):
        try:
            m = await self._call("server.files.metadata", {"filename": fname}) or {}
            if self._meta_for == fname:
                self._meta = {k: m.get(k) for k in ("estimated_time", "filament_total", "first_layer_height", "layer_height",
                                                    "layer_count", "object_height")}
        except Exception:
            pass

    async def _load_webcams(self):
        try:
            res = await self._call("server.webcams.list")
            self.webcams = [c for c in (res or {}).get("webcams", []) if c.get("enabled", True)]
        except (RPCError, asyncio.TimeoutError):
            self.webcams = []
        self._changed()

    async def command(self, action: str, **params):
        """Print controls (pause, resume, cancel, E-stop), plus the purifier for the few Klipper printers that have one.
        Keep this the only command() in the class: a second one with the same name silently replaces it."""
        if action == "purifier":
            return await self.purifier_control(params.get("fan", ""), params.get("speed"))
        methods = {"pause": "printer.print.pause", "resume": "printer.print.resume",
                   "cancel": "printer.print.cancel", "estop": "printer.emergency_stop"}
        if action not in methods:
            raise RPCError(f"unknown command: {action}")
        return await self._call(methods[action], timeout=15)

    async def list_files(self) -> list[dict]:
        res = await self._call("server.files.list", {"root": "gcodes"})
        files = [{"path": f.get("path") or f.get("filename"), "size": f.get("size"), "modified": f.get("modified")}
                 for f in (res or []) if isinstance(f, dict)]
        return sorted(files, key=lambda f: f["modified"] or 0, reverse=True)

    async def start_print(self, path: str):
        return await self._call("printer.print.start", {"filename": path}, timeout=30)

    QUEUE = {"status": "server.job_queue.status", "add": "server.job_queue.post_job", "remove": "server.job_queue.delete_job",
             "start": "server.job_queue.start", "pause": "server.job_queue.pause", "jump": "server.job_queue.jump"}

    async def job_queue(self, action: str, params: dict | None = None) -> dict:
        res = await self._call(self.QUEUE[action], params or None, timeout=15) or {}
        if action != "status" and "queued_jobs" not in res:
            res = await self._call(self.QUEUE["status"]) or {}
        jobs = [{"id": j.get("job_id"), "filename": j.get("filename"), "added": j.get("time_added")}
                for j in res.get("queued_jobs") or []]
        names = sorted({j["filename"] for j in jobs if j["filename"]})
        metas = dict(zip(names, await asyncio.gather(*(self.queue_meta(n) for n in names))))
        for j in jobs:
            j.update(metas.get(j["filename"]) or {"time": None, "filament": None, "weight": None})
        return {"jobs": jobs, "state": res.get("queue_state")}

    async def queue_meta(self, filename: str) -> dict:
        hit = self._qmeta.get(filename)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        try:
            m = await self._call("server.files.metadata", {"filename": filename}) or {}
        except RPCError:
            m = {}
        out = {"time": m.get("estimated_time"), "filament": m.get("filament_total"), "weight": m.get("filament_weight_total")}
        self._qmeta[filename] = (time.time(), out)
        return out

    async def delete_file(self, path: str):
        return await self._call("server.files.delete_file", {"path": f"gcodes/{path}"})

    def _upload_parts(self, filename: str, start: bool, root: str, folder: str) -> tuple[bytes, bytes, dict]:
        boundary = uuid.uuid4().hex
        parts = [("root", root)] + ([("path", folder)] if folder else []) + ([("print", "true")] if start else [])
        head = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in parts)
        head += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n').encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        return head, f"\r\n--{boundary}--\r\n".encode(), headers

    @staticmethod
    def _upload_result(status: int, resp: bytes) -> dict:
        if status not in (200, 201):
            raise RuntimeError(f"upload failed (HTTP {status}): {resp[:200].decode(errors='replace')}")
        try:
            r = json.loads(resp)
            return r.get("result", r) if isinstance(r, dict) else {}
        except ValueError:
            return {}

    async def upload(self, filename: str, data: bytes, start: bool = False, root: str = "gcodes", folder: str = "") -> dict:
        head, tail, headers = self._upload_parts(filename, start, root, folder)
        status, _, resp = await http_post(f"http://{self.host}:{self.port}/server/files/upload", head + data + tail, headers)
        return self._upload_result(status, resp)

    async def upload_stream(self, filename: str, chunks, size: int, start: bool = False, root: str = "gcodes",
                            folder: str = "") -> dict:
        """Like upload(), but passes the file through in pieces instead of holding it all in memory."""
        head, tail, headers = self._upload_parts(filename, start, root, folder)

        async def body():
            yield head
            sent = 0
            async for chunk in chunks:
                chunk = chunk[:size - sent]
                sent += len(chunk)
                if chunk:
                    yield chunk
            if sent != size:
                raise RuntimeError("the upload ended early")
            yield tail
        status, _, resp = await http_post_stream(f"http://{self.host}:{self.port}/server/files/upload", body(),
                                                 len(head) + size + len(tail), headers)
        return self._upload_result(status, resp)

    async def history(self, start: int = 0, limit: int = 30) -> dict:
        res = await self._call("server.history.list", {"start": start, "limit": limit, "order": "desc"})
        jobs = [{"id": j.get("job_id"), "filename": j.get("filename"), "status": j.get("status"),
                 "start_time": j.get("start_time"), "end_time": j.get("end_time"),
                 "print_duration": j.get("print_duration"), "filament_used": j.get("filament_used"),
                 "exists": j.get("exists", False)}
                for j in (res or {}).get("jobs", [])]
        return {"count": (res or {}).get("count", len(jobs)), "jobs": jobs}

    async def history_reset(self, what: str) -> None:
        if what == "totals":
            await self._call("server.history.reset_totals")
        else:
            await self._call("server.history.delete_job", {"all": True})

    async def history_since(self, since: float, limit: int = 5000) -> list[dict]:
        res = await self._call("server.history.list", {"since": since, "limit": limit, "order": "desc"}, timeout=20)
        return [{"filename": j.get("filename"), "status": j.get("status"), "start_time": j.get("start_time"),
                 "print_duration": j.get("print_duration") or 0, "filament_used": j.get("filament_used") or 0}
                for j in (res or {}).get("jobs", [])]

    async def history_totals(self) -> dict:
        res = await self._call("server.history.totals")
        return (res or {}).get("job_totals", {})

    async def temperature_history(self) -> dict:
        res = await self._call("server.temperature_store", {"include_monitors": False}, timeout=15) or {}
        keep = {"extruder", "heater_bed", *self.extras}
        return {k: {f: v[f] for f in ("temperatures", "targets", "powers", "speeds") if f in v}
                for k, v in res.items() if k in keep and isinstance(v, dict)}

    async def thumbnail(self, filename: str) -> tuple[str, bytes] | None:
        if filename in self._thumbs:
            return self._thumbs[filename]
        try:
            meta = await self._call("server.files.metadata", {"filename": filename}) or {}
        except RPCError:
            return None
        thumbs = [t for t in meta.get("thumbnails") or [] if t.get("relative_path")]
        if not thumbs:
            self._thumbs[filename] = None
            return None
        fit = [t for t in thumbs if (t.get("width") or 0) <= 400]
        pick = max(fit, key=lambda t: t.get("width") or 0) if fit else min(thumbs, key=lambda t: t.get("width") or 0)
        folder = filename.rsplit("/", 1)[0] + "/" if "/" in filename else ""
        from urllib.parse import quote
        url = f"http://{self.host}:{self.port}/server/files/gcodes/{quote(folder + pick['relative_path'])}"
        status, headers, data = await http_get(url, {"X-Api-Key": self.api_key} if self.api_key else {}, timeout=10,
                                               max_bytes=2_000_000)
        if status != 200 or not data:
            return None
        ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "image/png")
        if len(self._thumbs) > 100:
            self._thumbs.clear()
        self._thumbs[filename] = (ctype, data)
        return self._thumbs[filename]

    async def gcode(self, script: str):
        return await self._call("printer.gcode.script", {"script": script}, timeout=120)

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self._changed()

    def _changed(self):
        try:
            self._on_change(self)
        except Exception:
            log.exception("on_change handler failed")

    def _snap_cams(self) -> list[dict]:
        cams = [cam for cam in self.webcams if cam.get("snapshot_url") or cam.get("stream_url")]
        if not cams and getattr(self, "has_materials", False):
            # Snapmaker U1 stock firmware lists no webcam; it serves a still at this path,
            # kept fresh by a camera.start_monitor websocket call (see wake_camera)
            return [{"name": "Camera", "service": "snapmaker-monitor",
                     "snapshot_url": "/server/files/camera/monitor.jpg"}]
        return cams

    async def wake_camera(self):
        if [c for c in self.webcams if c.get("snapshot_url") or c.get("stream_url")] or not getattr(self, "has_materials", False):
            return
        now = asyncio.get_event_loop().time()
        if now - self._cam_woke < 30:
            return
        self._cam_woke = now
        try:
            await self._call("camera.start_monitor", {"domain": "lan", "interval": 0})
        except Exception:
            pass

    def snapshot_url(self, index: int = 0) -> str | None:
        cams = self._snap_cams()
        if not cams:
            return None
        url = cams[min(max(index, 0), len(cams) - 1)].get("snapshot_url")
        return self._abs(url) if url else None

    def _abs(self, url: str) -> str:
        if url.startswith(("http://", "https://", "rtsp://")):
            return url
        # relative URLs are served by the web frontend (Mainsail/Fluidd nginx), not Moonraker's port
        return f"http://{self.host}{url if url.startswith('/') else '/' + url}"

    @staticmethod
    def _is_mjpeg(cam: dict) -> bool:
        service = (cam.get("service") or "").lower()
        url = (cam.get("stream_url") or "").lower()
        if not url or any(x in service for x in ("webrtc", "hls", "iframe")):
            return False
        return service.startswith(("mjpegstreamer", "uv4l-mjpeg", "ipstream")) or "action=stream" in url or service == ""

    @staticmethod
    def cam_mode(cam: dict) -> str:
        service = (cam.get("service") or "").lower()
        stream = (cam.get("stream_url") or "").lower()
        if MoonrakerClient._is_mjpeg(cam):
            return "mjpeg"
        if "webrtc" in service:
            return "webrtc"
        if "hls" in service or stream.endswith(".m3u8"):
            return "hls"
        if stream.startswith("rtsp://"):
            return "convert"
        return "snapshot"

    def stream_url(self, index: int = 0) -> str | None:
        cams = self._snap_cams()
        if not cams:
            return None
        cam = cams[min(max(index, 0), len(cams) - 1)]
        return self._abs(cam["stream_url"]) if self._is_mjpeg(cam) else None

    def source_url(self, index: int = 0) -> str | None:
        cams = self._snap_cams()
        if not cams:
            return None
        cam = cams[min(max(index, 0), len(cams) - 1)]
        return self._abs(cam["stream_url"]) if cam.get("stream_url") else None

    def cam_mode_at(self, index: int = 0) -> str | None:
        cams = self._snap_cams()
        if not cams:
            return None
        return self.cam_mode(cams[min(max(index, 0), len(cams) - 1)])

    def cams_info(self) -> list[dict]:
        out = []
        for i, cam in enumerate(self._snap_cams()):
            try:
                rotation = int(cam.get("rotation") or 0)
            except (TypeError, ValueError):
                rotation = 0
            mode = self.cam_mode(cam)
            out.append({"name": cam.get("name") or f"Camera {i + 1}", "flip_h": bool(cam.get("flip_horizontal")),
                        "flip_v": bool(cam.get("flip_vertical")), "rotation": rotation, "target_fps": cam.get("target_fps"),
                        "mode": mode, "live": mode in ("mjpeg", "hls", "convert"),
                        "service": cam.get("service") or "", "src": self._abs(cam["stream_url"]) if cam.get("stream_url") else None})
        return out

    def view(self) -> dict:
        s = self.status
        chamber_obj = next((n for n in self.extras if n.startswith(("temperature_sensor ", "heater_generic ")) and "fan" not in n.lower()
                            and CHAMBER.search(n) and isinstance(s.get(n), dict)), None)
        chamber = s.get(chamber_obj, {}) if chamber_obj else {}
        ps = s.get("print_stats", {})
        ds = s.get("display_status", {})
        vs = s.get("virtual_sdcard", {})
        live = self.connection == "online" and self.klippy_state == "ready"
        state = ps.get("state") if live else None
        progress = ds.get("progress") or vs.get("progress") or 0.0
        duration = ps.get("print_duration") or 0.0
        eta = None
        fname = ps.get("filename") or None
        if fname and getattr(self, "_meta_for", None) != fname:
            self._meta_for, self._meta = fname, {}
            asyncio.ensure_future(self._load_meta(fname))
        meta = getattr(self, "_meta", {}) or {}
        if state == "printing" and duration > 0:
            est, ftot, fused = meta.get("estimated_time"), meta.get("filament_total"), ps.get("filament_used") or 0
            if ETA_MODE == "slicer" and est:
                eta = max(0.0, est - duration)
            elif ETA_MODE == "filament" and ftot and fused > 0:
                eta = duration / min(1.0, fused / ftot) - duration
            elif progress > 0.01:
                eta = duration / progress - duration
        return {
            "connection": self.connection,
            "error": self.error,
            "klippy_state": self.klippy_state,
            "klippy_message": self.klippy_message if self.klippy_state != "ready" else None,
            "klipper_warnings": [str(w.get("message") or w) for w in s.get("configfile", {}).get("warnings") or []] if live else [],
            "printer_warnings": [str(n) for n in s.get("printer_notices", {}).get("notices") or []] if live else [],
            "moonraker_warnings": self.moonraker_warnings,
            "save_pending": bool(live and s.get("configfile", {}).get("save_config_pending")),
            "save_pending_items": (s.get("configfile", {}).get("save_config_pending_items") or {}) if live else {},
            "failed_components": self.failed_components,
            "components": self.components,
            "state": state,
            "idle_state": (s.get("idle_timeout") or {}).get("state") if live else None,
            "filename": ps.get("filename") or None,
            "message": ps.get("message") or ds.get("message") or None,
            "display_message": ds.get("message") or None,   # M117 only, as Fluidd shows it (no error text)
            "progress": progress,
            "print_duration": duration,
            "eta": eta,
            "filament_used": ps.get("filament_used"),
            "filament_diameter": self.filament_diameter,
            "nozzle_diameter": self.nozzle_diameter,
            "force_move": self.force_move,
            "max_z_accel": self.max_z_accel,
            "limits_default": self.limits_default,
            "max_accel": s.get("toolhead", {}).get("max_accel"),
            "multi_steppers": self.multi_steppers,
            "steppers": self.steppers,
            "pa_config": self.pa_config,
            "slicer_eta": max(0.0, meta["estimated_time"] - duration) if state == "printing" and duration > 0 and meta.get("estimated_time") else None,
            "file_eta": (duration / vs["progress"] - duration) if state == "printing" and duration > 0 and (vs.get("progress") or 0) > 0.01 else None,
            "live_velocity": s.get("motion_report", {}).get("live_velocity") if live else None,
            "live_flow": (s.get("motion_report", {}).get("live_extruder_velocity") or 0) * 3.14159265 * (self.filament_diameter / 2) ** 2 if live and "motion_report" in s else None,
            "nozzle": s.get(s.get("toolhead", {}).get("extruder") or "extruder", {}).get("temperature"),
            "nozzle_target": s.get(s.get("toolhead", {}).get("extruder") or "extruder", {}).get("target"),
            "bed": s.get("heater_bed", {}).get("temperature"),
            "bed_target": s.get("heater_bed", {}).get("target"),
            "toolchanges": ({k: v for k, v in self.toolchanges.summary(self.filament_diameter).items() if k in ("count", "secs", "purge_g")}
                            if self.toolchanges.active and self.toolchanges.changes else None),
            "chamber": chamber.get("temperature"),
            "chamber_target": chamber.get("target"),
            "has_webcam": self.native_camera is not None or bool(self._snap_cams()),
            **self._layers(ps, meta, s.get("gcode_move", {}).get("gcode_position"), duration),
            "cams": self.cams_info(),
            "speed_factor": s.get("gcode_move", {}).get("speed_factor"),
            "extrude_factor": s.get("gcode_move", {}).get("extrude_factor"),
            "homed_axes": s.get("toolhead", {}).get("homed_axes"),
            "position": (s.get("toolhead", {}).get("position") or [None] * 4)[:4],
            "sensors": self.sensors() if live else [],
            "materials": self.materials() if live else None,
            "purifier": self.purifier() if live else None,
            "macro_count": len(self.macros),
            "objects": self.print_objects() if live else None,
            "file_position": vs.get("file_position"),
            "z_offset": ((s.get("gcode_move", {}).get("homing_origin") or [0, 0, 0])[2:3] or [None])[0],
            "pa": {k: s.get("extruder", {}).get(k) for k in ("pressure_advance", "smooth_time")},
            "can_extrude": s.get("extruder", {}).get("can_extrude"),
            "active_extruder": s.get("toolhead", {}).get("extruder"),
            "extruders": getattr(self, "extruders", []),
            "limits": {k: s.get("toolhead", {}).get(k) for k in
                       ("max_velocity", "max_accel", "square_corner_velocity", "minimum_cruise_ratio", "max_accel_to_decel")},
            "outputs": self.output_view() if live else [],
            "fsensors": [{"id": n, "name": _pretty(n), "enabled": s.get(n, {}).get("enabled"),
                          "detected": s.get(n, {}).get("filament_detected")} for n in getattr(self, "fsensors", [])] if live else [],
            "features": getattr(self, "features", {}),
            "manual_probe": {"active": bool(s.get("manual_probe", {}).get("is_active")), "z": s.get("manual_probe", {}).get("z_position"),
                             "lo": s.get("manual_probe", {}).get("z_position_lower"), "hi": s.get("manual_probe", {}).get("z_position_upper")} if live else None,
            "bed_screws": {"active": bool(s.get("bed_screws", {}).get("is_active")), "state": s.get("bed_screws", {}).get("state"),
                           "screw": s.get("bed_screws", {}).get("current_screw"), "accepted": s.get("bed_screws", {}).get("accepted_screws")} if live else None,
            "led_effects": [{"name": n[len("led_effect "):], "enabled": bool(s.get(n, {}).get("enabled"))}
                            for n in getattr(self, "led_effects", [])] if live else [],
            "pause_layer": {"next": s.get("gcode_macro SET_PRINT_STATS_INFO", {}).get("pause_next_layer") or {},
                            "at": s.get("gcode_macro SET_PRINT_STATS_INFO", {}).get("pause_at_layer") or {}}
                           if live and getattr(self, "pause_layer", False) else None,
            "screws_tilt": {"error": s.get("screws_tilt_adjust", {}).get("error"),
                            "results": s.get("screws_tilt_adjust", {}).get("results") or {}} if live and "screws_tilt_adjust" in s else None,
            "mesh": {"profile": s.get("bed_mesh", {}).get("profile_name"),
                     "profiles": sorted((s.get("bed_mesh", {}).get("profiles") or {}).keys())} if "bed_mesh" in s else None,
            "beacon": {"models": self.beacon_models, "active": s.get("beacon", {}).get("model")} if self.beacon_models is not None else None,
            "retraction": s.get("firmware_retraction"),
            "tools": self.tools_view() if live else None,
            "tool_changes": self.tool_changes_view() if live else None,
            "toolchanger": self.toolchanger_view() if live else None,
            "leveled": {k: s.get(k, {}).get("applied") for k in ("quad_gantry_level", "z_tilt") if k in s},
            "bed_area": self.bed_area(),
            "mmu": self.mmu_view() if live else None,
        }

    def mmu_view(self) -> dict | None:
        m = self.status.get("mmu")
        if not m:
            if isinstance(self.status.get("AFC"), dict):
                return self.afc_view()
            return self.cfs_view() if isinstance(self.status.get("box"), dict) else None
        mm = self.status.get("mmu_machine") or {}

        def at(key, i):
            v = m.get(key) or []
            return v[i] if i < len(v) else None

        def color(c):
            c = str(c or "").strip().lstrip("#")
            if re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", c):
                return "#" + c[:6].lower()
            return c or None

        count = len(m.get("gate_status") or []) or int(m.get("num_gates") or 0)
        gates = [{"status": at("gate_status", i), "material": at("gate_material", i) or "", "color": color(at("gate_color", i)),
                  "name": at("gate_filament_name", i) or "", "temp": at("gate_temperature", i),
                  "remaining": r if isinstance(r := at("gate_remaining", i), (int, float)) and r >= 0 else None}
                 for i in range(count)]
        units = []
        for u in range(int(mm.get("num_units") or 1)):
            info = mm.get(f"unit_{u}") or {}
            env = self.status.get(info.get("environment_sensor") or "", {})
            units.append({"name": info.get("name") or f"Unit {u + 1}", "first": int(info.get("first_gate") or 0),
                          "count": int(info.get("num_gates") or count), "temp": env.get("temperature"),
                          "humidity": env.get("humidity"), "crossload": bool(info.get("can_crossload"))})
        return {"enabled": m.get("enabled", True), "gate": m.get("gate"), "tool": m.get("tool"),
                "loaded": m.get("filament") == "Loaded", "filament_pos": m.get("filament_pos"),
                "action": m.get("action"), "bypass": bool(m.get("has_bypass")),
                "units": units, "gates": gates}

    def afc_view(self) -> dict | None:
        # AFC: each unit (e.g. "Box_Turtle Turtle_1") lists its lanes; a lane is "AFC_stepper <name>" or "AFC_lane <name>"
        a = self.status.get("AFC") or {}

        def lane(n):
            return self.status.get(f"AFC_stepper {n}") or self.status.get(f"AFC_lane {n}") or {}

        def color(c):
            c = str(c or "").strip().lstrip("#")
            return "#" + c[:6].lower() if re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", c) else None

        cur = a.get("current_load") or a.get("current_lane")   # AFC Lite stubs hardcode current_load=None, set current_lane
        units, gates, gate, seen = [], [], -1, set()

        def add(names):
            nonlocal gate
            for n in names:
                o = lane(n)
                w, full = o.get("weight"), o.get("initial_weight") or 1000
                gates.append({"status": 1 if o.get("prep") or o.get("load") else 0, "material": o.get("material") or "",
                              "color": color(o.get("color")), "name": o.get("filament_name") or "", "label": str(n),
                              "extruder": o.get("extruder"), "tool_loaded": bool(o.get("tool_loaded")),
                              "load": bool(o.get("load")), "prep": bool(o.get("prep")), "map": o.get("map"),
                              "runout": o.get("runout_lane"),
                              "temp": o.get("extruder_temp"), "grams": round(w) if isinstance(w, (int, float)) else None,
                              "remaining": max(0, min(100, round(w / full * 100))) if isinstance(w, (int, float)) and full else None})
                if n == cur:
                    gate = len(gates) - 1
                seen.add(n)

        for u in a.get("units") or []:
            kind, _, name = str(u).partition(" ")
            info = next((v for k, v in self.status.items() if k.startswith("AFC_") and k.partition(" ")[2] == name
                         and isinstance(v, dict) and isinstance(v.get("lanes"), list) and "hubs" in v), {})
            first = len(gates)
            add([n for n in info.get("lanes") or [] if n not in seen])
            units.append({"name": (name or kind).replace("_", " "), "first": first, "count": len(gates) - first,
                          "temp": None, "humidity": None})
        rest = [n for n in a.get("lanes") or [] if n not in seen]
        if rest:
            first = len(gates)
            add(rest)
            units.append({"name": "AFC", "first": first, "count": len(rest), "temp": None, "humidity": None})
        if not gates:
            return None
        view = {"enabled": True, "gate": gate, "tool": None, "loaded": bool(cur), "action": a.get("current_state"),
                "bypass": bool(a.get("bypass_state")), "units": units, "gates": gates, "afc": True}
        # Snapmaker U1 (AFC Lite): no per-lane runout, just the firmware's global Auto-Refill and its colour option,
        # set with SET_PRINT_PREFERENCES AUTO_REPLENISH_FILAMENT / REPLENISH_IGNORE_COLOR
        ptc = self.status.get("print_task_config")
        if isinstance(ptc, dict) and "auto_replenish_filament" in ptc:
            view["refill"] = {"on": bool(ptc.get("auto_replenish_filament")),
                              "any_color": bool(ptc.get("replenish_ignore_color"))}
        return view

    def cfs_view(self) -> dict | None:
        # Creality K2 CFS: units T1-T4 with slots A-D, shown in the same shape as an MMU (read only, no load / unload commands)
        b = self.status.get("box") or {}
        names = {}
        for e in (b.get("same_material") or []) + (b.get("diff_material") or []):
            if isinstance(e, list) and len(e) > 3 and isinstance(e[2], list):
                for slot in e[2]:
                    names.setdefault(str(slot).strip().upper(), str(e[3] or "").strip())

        def item(v, i):
            return v[i] if isinstance(v, list) and i < len(v) else None

        def color(v):
            c = re.sub(r"[^0-9a-fA-F]", "", str(v or "").strip().lstrip("#"))
            if len(c) == 7 and c[0] == "0":
                c = c[1:]
            elif len(c) == 8:
                c = c[:6]
            elif len(c) == 3:
                c = "".join(ch * 2 for ch in c)
            return "#" + c.lower() if len(c) == 6 else None

        def num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        units, gates, gate = [], [], -1
        for t in ("T1", "T2", "T3", "T4"):
            u = b.get(t)
            if not isinstance(u, dict) or str(u.get("state") or "").lower() != "connect":
                continue
            first, active = len(gates), str(u.get("filament") or "").strip().upper()
            sensor = num(u.get("material_sensor"))
            for j, letter in enumerate("ABCD"):
                slot, code = t + letter, str(item(u.get("material_type"), j) or "").strip()
                c, material = color(item(u.get("color_value"), j)), names.get(t + letter) or ("" if code in ("", "-1") else code)
                loaded = bool(int(sensor) & (1 << j)) if sensor is not None else bool(material or c)
                gates.append({"status": 1 if loaded else 0, "material": material, "color": c, "name": "", "label": slot,
                              "temp": None, "remaining": None})
                if active in (letter, slot):
                    gate = first + j
            units.append({"name": f"CFS {t}", "first": first, "count": 4, "temp": num(u.get("temperature")),
                          "humidity": num(u.get("dry_and_humidity"))})
        if not units:
            return None
        return {"enabled": b.get("enable", True) not in (False, 0, "0"), "gate": gate, "tool": None, "loaded": gate >= 0,
                "action": None, "bypass": False, "units": units, "gates": gates, "readonly": True}

    def output_view(self) -> list[dict]:
        out = []
        for n in getattr(self, "outputs", []):
            st = self.status.get(n, {})
            if n.startswith("output_pin "):
                out.append({"id": n, "name": _pretty(n), "kind": "pin", "value": st.get("value"),
                            "onoff": n.lower() not in self.pwm_pins})
            else:
                c = (st.get("color_data") or [[0, 0, 0, 0]])[0]
                out.append({"id": n, "name": _pretty(n), "kind": "led", "color": list(c)})
        return out

    def toolchanger_view(self) -> dict | None:
        tc = self.status.get("toolchanger")
        if not isinstance(tc, dict):
            return None
        tools = []
        for n in getattr(self, "tc_tools", []):
            t = self.status.get(n) or {}
            heater = t.get("heater") or t.get("extruder")
            h = self.status.get(heater) or {}
            tools.append({"name": t.get("name") or n.split(" ", 1)[1], "number": t.get("tool_number", -1), "active": bool(t.get("active")),
                          "detect": t.get("detect_state"), "heater": heater, "temp": h.get("temperature"), "target": h.get("target")})
        tools.sort(key=lambda t: (not isinstance(t["number"], int) or t["number"] < 0, t["number"] if isinstance(t["number"], int) else 0, t["name"]))
        return {"status": tc.get("status"), "tool": tc.get("tool"), "number": tc.get("tool_number", -1),
                "detected": tc.get("detected_tool"), "tools": tools}

    def tool_heater_labels(self) -> dict[str, str]:
        out = {}
        for n in getattr(self, "tc_tools", []):
            t = self.status.get(n) or {}
            heater = t.get("heater") or t.get("extruder")
            if heater:
                num = t.get("tool_number", -1)
                out[heater] = f"T{num}" if isinstance(num, int) and num >= 0 else (t.get("name") or n.split(" ", 1)[1])
        return out

    def tool_changes_view(self) -> list[dict] | None:
        desc = {m["name"]: m["description"] for m in self.macros}
        out = []
        for n in getattr(self, "tool_macros", []):
            name = n.split(" ", 1)[1].upper()
            v = self.status.get(n, {})
            color = str(v.get("color") or "").lstrip("#")
            out.append({"name": name, "description": desc.get(name) or f"Select tool {name[1:]}",
                        "color": f"#{color}" if re.fullmatch(r"[0-9a-fA-F]{6}", color) else None, "active": bool(v.get("active"))})
        return out or None

    def tools_view(self) -> dict | None:
        c = getattr(self, "config_sections", None)
        if not c:
            return None
        names = {m["name"] for m in self.macros}
        helpers = {k: next((n for n in opts if n in names), None) for k, opts in HELPER_MACROS.items()}
        probe = bool(c & {"probe", "bltouch", "smart_effector", "cartographer"}) or any(s.startswith("probe_eddy_current ") for s in c)
        calibrate = [name for name, ok in (
            ("AXIS_TWIST_COMPENSATION_CALIBRATE", "axis_twist_compensation" in c),
            ("BEACON_AUTO_CALIBRATE", "beacon" in c),
            ("BED_SCREWS_ADJUST", "bed_screws" in c),
            ("BED_TILT_CALIBRATE", "bed_tilt" in c),
            ("CARTOGRAPHER_SCAN_CALIBRATE", "cartographer" in c),
            ("CARTOGRAPHER_TOUCH_CALIBRATE", "cartographer" in c),
            ("CARTOGRAPHER_AXIS_TWIST_COMPENSATION", "cartographer" in c and "axis_twist_compensation" in c),
            ("DELTA_CALIBRATE", "delta_calibrate" in c),
            ("MANUAL_PROBE", True),
            ("PROBE_ACCURACY", probe),
            ("PROBE_CALIBRATE", probe),
            ("QUAD_GANTRY_LEVEL", "quad_gantry_level" in c),
            ("SCREWS_TILT_CALCULATE", "screws_tilt_adjust" in c),
            ("Z_ENDSTOP_CALIBRATE", getattr(self, "z_endstop", False)),
            ("Z_TILT_ADJUST", "z_tilt" in c or "z_tilt_ng" in c),
        ) if ok]
        return {"helpers": {k: v for k, v in helpers.items() if v}, "calibrate": calibrate}

    async def rpc(self, method: str, params: dict | None = None, timeout: float = 15.0):
        return await self._call(method, params, timeout=timeout)

    async def read_file(self, root: str, path: str):
        from urllib.parse import quote
        url = f"http://{self.host}:{self.port}/server/files/{root}/{quote(path)}"
        return await http_stream(url, {"X-Api-Key": self.api_key} if self.api_key else {}, timeout=15)

    def print_objects(self) -> dict | None:
        eo = self.status.get("exclude_object")
        if not isinstance(eo, dict) or not eo.get("objects"):
            return None
        return {"list": [{"name": o.get("name"), "center": o.get("center"), "polygon": o.get("polygon")}
                         for o in eo["objects"] if o.get("name")],
                "excluded": eo.get("excluded_objects") or [], "current": eo.get("current_object")}

    def materials(self) -> list[dict] | None:
        """Per-nozzle filament info some printers report (seen on the Snapmaker U1, unverified elsewhere)."""
        if not self.has_materials:
            return None
        c = self.status.get("print_task_config") or {}
        vendors, colors = c.get("filament_vendor") or [], c.get("filament_color_rgba") or []
        types, subs, exist = c.get("filament_type") or [], c.get("filament_sub_type") or [], c.get("filament_exist")

        def val(lst, i):
            v = lst[i] if i < len(lst) else None
            return v if v not in (None, "", "NONE") else None

        out = []
        for i in range(len(vendors)):
            if isinstance(exist, list) and not (i < len(exist) and exist[i]):
                out.append({"index": i, "vendor": None, "type": None, "color": None})
                continue
            kind = " ".join(x for x in (val(types, i), val(subs, i)) if x) or None
            out.append({"index": i, "vendor": val(vendors, i), "type": kind,
                        "color": f"#{colors[i][:6]}" if i < len(colors) and len(colors[i]) >= 6 else None})
        return out

    def purifier(self) -> dict | None:
        """A Top Cover / purifier accessory some printers report (seen on the Snapmaker U1, unverified elsewhere)."""
        if not self.has_purifier:
            return None
        p = self.status.get("purifier") or {}
        return {"present": bool(p.get("power_detected")), "mode": p.get("mode"),
                "exhaust": (p.get("exhaust_fan") or {}).get("speed"), "inner": (p.get("inner_fan") or {}).get("speed")}

    async def purifier_control(self, fan: str, speed: float | None = None):
        """Not a gcode/RPC command: the printer's own HTTP endpoint for the purifier (seen on the Snapmaker U1)."""
        if fan not in ("exhaust", "inner"):
            raise RPCError("fan must be exhaust or inner")
        body = {"fan": fan}
        if speed is not None:
            body["speed"] = round(max(0.0, min(1.0, speed)) * 100)
        status, _, data = await http_post(f"http://{self.host}:{self.port}/printer/control/purifier",
                                          json.dumps(body).encode(), {"content-type": "application/json"})
        if status != 200:
            raise RPCError(f"purifier control failed: HTTP {status}")
        try:
            result = json.loads(data).get("result") or {}
        except (ValueError, AttributeError):
            result = {}
        if isinstance(result, dict) and result.get("state") == "error":
            raise RPCError(f"purifier control failed: {result.get('message') or 'error'}")

    def bed_area(self) -> list | None:
        th = self.status.get("toolhead", {})
        lo, hi = th.get("axis_minimum"), th.get("axis_maximum")
        return [lo[0], lo[1], hi[0], hi[1]] if lo and hi and len(lo) > 1 and len(hi) > 1 else None

    def sensors(self) -> list[dict]:
        out = []
        label = self.tool_heater_labels()
        def rank(obj):   # nozzles in order, bed, chamber sensors, other heaters, temperature fans, everything else, fans last
            if obj == "extruder" or EXTRA_HEATER.fullmatch(obj):
                return (0, int(obj[8:] or 0), "")
            if obj == "heater_bed":
                return (1, 0, "")
            if obj == "fan" or obj.startswith(FAN_PREFIXES):
                return (6, 0, obj)
            if obj.startswith(("temperature_sensor ", "heater_generic ")) and "fan" not in obj.lower() and CHAMBER.search(obj):
                return (2, 0, obj)
            if obj.startswith("heater_generic "):
                return (3, 0, obj)
            if obj.startswith("temperature_fan "):
                return (4, 0, obj)
            return (5, 0, obj)
        for obj in sorted(dict.fromkeys(["extruder", "heater_bed", *self.extras]), key=rank):
            st = self.status.get(obj)
            # a TMC2240 reports temperature null while its motor is off: keep it, leave out only one with no temperature field
            if not isinstance(st, dict) or ((obj.startswith(TEMP_ONLY_PREFIXES) or obj in TEMP_ONLY) and "temperature" not in st):
                continue
            is_fan = obj == "fan" or obj.startswith(FAN_PREFIXES)
            name = obj.split(" ", 1)[1] if " " in obj else ""
            if not is_fan and name.startswith("_"):
                continue
            kind = ("fan" if is_fan else "heater" if "target" in st and not obj.startswith("temperature_fan ")
                    else "sensor")
            chip = self.env.get(name, "") if obj.startswith("temperature_sensor ") else ""
            env = self.status.get(chip) or {}
            out.append({"id": obj, "name": label.get(obj) or _pretty(obj), "kind": kind,
                        "temp": st.get("temperature"), "target": st.get("target"),
                        "power": st.get("power"), "speed": st.get("speed"), "rpm": st.get("rpm"),
                        "humidity": env.get("humidity"), "pressure": env.get("pressure"), "gas": env.get("gas"),
                        "gas_voc": chip.startswith("sgp40 ")})
        return out
