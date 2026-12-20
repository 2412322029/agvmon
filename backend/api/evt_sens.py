"""EVT / SENS / RCD 联合诊断接口。

把同一次故障现场上传的多个 EVT（任务/告警/决策事件）、SENS（感知库输入输出）
与 RCD（定位/控制状态）日志合并成一个「诊断包」，统一对齐到墙钟时间，输出总览、
联合时间线、自动诊断发现，以及 EVT / SENS / RCD 分项与事件关联定位数据。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from util.codec import evt_log, laser_log, rcd_log as rcd_codec, sens_log
from util.core.projects import project_data_dir

evt_sens_router = APIRouter(prefix="/evt_sens", tags=["evt_sens"])

DATA_DIR = project_data_dir() / "evt_sens"
DATA_DIR.mkdir(parents=True, exist_ok=True)
PROJECT_DIR = DATA_DIR.parent
# 上传的日志按类型直接放入文件管理可见的日志目录，保留原文件名
LIB_DIRS = {
    "evt": PROJECT_DIR / "evt",
    "sens": PROJECT_DIR / "sens",
    "laser": PROJECT_DIR / "lidar",
    "rcd": PROJECT_DIR / "rcd_log",
}
TMP_DIR = DATA_DIR / "_tmp"
_LEGACY_STORE_DIR = DATA_DIR / "_store"
BUNDLE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
DEFAULT_DIST_THRESHOLD = 800.0
ACCEPTED_TYPES = ("evt", "sens", "rcd", "laser")
_CST = timezone(timedelta(hours=8))
_lock = threading.RLock()
_cache: "OrderedDict[str, tuple[tuple, BundleData]]" = OrderedDict()
# 一个完整诊断包（EVT/SENS/RCD/激光）解析后可占几十 MB，缓存按数量 + 源文件大小双重限制
_MAX_CACHE = 2
_MAX_CACHE_BYTES = 96 << 20
_laser_blob_cache: "OrderedDict[str, bytes]" = OrderedDict()
_MAX_LASER_BLOBS = 2
_MAX_LASER_BLOB_BYTES = 24 << 20


_cache_sizes: dict[str, int] = {}


def _cache_drop(bid: str) -> None:
    _cache.pop(bid, None)
    _cache_sizes.pop(bid, None)


def _fmt_dur(ms: float | int | None) -> str:
    if ms is None:
        return "—"
    s = max(0.0, float(ms) / 1000.0)
    if s < 1:
        return f"{s * 1000:.0f} ms"
    if s < 60:
        return f"{s:.1f} s"
    m = int(s // 60)
    return f"{m} 分 {s - m * 60:.0f} 秒"


def _fmt_wall(ms: float | int | None) -> str:
    if ms is None:
        return "—"
    d = datetime.fromtimestamp(float(ms) / 1000.0, _CST)
    return d.strftime("%H:%M:%S")


def _fmt_wall_date(ms: float | int | None) -> str:
    if ms is None:
        return "—"
    d = datetime.fromtimestamp(float(ms) / 1000.0, _CST)
    return d.strftime("%Y-%m-%d %H:%M:%S")


def _safe_filename(name: str | None) -> str:
    name = Path(name or "log.hiklog").name
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "log.hiklog"
    if len(name) > 120:
        name = name[-120:]
    return name


def _bundle_dir(bid: str) -> Path:
    if not BUNDLE_ID_RE.fullmatch(bid or ""):
        raise HTTPException(status_code=400, detail="无效的诊断包 id")
    return DATA_DIR / bid


def _bundle_entries(directory: Path) -> list[dict[str, Any]]:
    """读取诊断包索引，返回带解析路径的条目列表；兼容旧版直接存放文件的诊断包。"""
    meta = _read_meta(directory)
    idx = meta.get("index")
    entries: list[dict[str, Any]] = []
    if isinstance(idx, list):
        for e in idx:
            if not isinstance(e, dict):
                continue
            name = str(e.get("name") or "")
            if not name:
                continue
            store = str(e.get("store") or "")
            path = (PROJECT_DIR / store) if store else (directory / name)
            if store and not path.is_file() and (_LEGACY_STORE_DIR / store).is_file():
                path = _LEGACY_STORE_DIR / store
            if not path.is_file():
                legacy = directory / name
                if legacy.is_file():
                    path = legacy
            item = dict(e)
            item["name"] = name
            item["rel_path"] = str(e.get("rel_path") or name)
            item["_path"] = path
            entries.append(item)
    else:
        for f in sorted(directory.iterdir()):
            if not f.is_file() or f.name.endswith(".part") or f.name == "meta.json":
                continue
            entries.append(
                {
                    "name": f.name,
                    "rel_path": f.name,
                    "store": "",
                    "size": f.stat().st_size,
                    "type": None,
                    "sha256": "",
                    "_path": f,
                }
            )
    return entries


def _target_entry(directory: Path, filename: str) -> dict[str, Any] | None:
    if not filename or Path(filename).name != filename or filename == "meta.json":
        return None
    for e in _bundle_entries(directory):
        if e.get("name") == filename:
            return e
    return None


def _write_index_entries(directory: Path, entries: list[dict[str, Any]]) -> None:
    meta = _read_meta(directory)
    meta["index"] = entries
    _write_meta(directory, meta)


def _file_signature(directory: Path) -> tuple:
    items = []
    for e in _bundle_entries(directory):
        p = e.get("_path")
        try:
            st = p.stat() if p is not None else None
        except OSError:
            st = None
        if st is None:
            items.append((e.get("name"), e.get("store"), 0, 0))
        else:
            items.append((e.get("name"), e.get("store"), st.st_size, st.st_mtime_ns))
    return tuple(items)


def _read_meta(directory: Path) -> dict[str, Any]:
    try:
        data = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_meta(directory: Path, meta: dict[str, Any]) -> None:
    tmp = directory / "meta.json.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(directory / "meta.json")


def _classify_file(path: Path) -> str | None:
    if evt_log.detect_evt(path):
        return "evt"
    if sens_log.detect_sens(path):
        return "sens"
    try:
        kind = rcd_codec.detect_type(path)
    except Exception:
        return None
    return "rcd" if kind == "rcd" else ("laser" if kind == "laser" else None)


def _load_rcd_entry(path: Path, name: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": name or path.name,
        "size": path.stat().st_size if path.exists() else 0,
        "type": "rcd",
        "session": "",
        "record_count": 0,
        "wall_start_ms": None,
        "wall_end_ms": None,
        "duration": 0.0,
        "alerts": [],
        "alert_groups": [],
        "alerts_total": 0,
        "groups_total": 0,
        "alert_summary": {"total": 0, "error": 0, "alarm": 0},
        "note": "",
        "error": None,
    }
    try:
        log = rcd_codec.load(path)
    except Exception as e:
        item["error"] = str(e)
        return item
    try:
        info = log.info()
        item["session"] = info.get("session") or ""
        item["record_count"] = int(info.get("record_count") or 0)
        ws = log.wall_start_ms
        dur = float(log.duration or 0.0)
        item["wall_start_ms"] = ws
        item["duration"] = round(dur, 3)
        item["wall_end_ms"] = None if ws is None else round(float(ws) + dur * 1000.0, 1)
        if ws is None or dur <= 0 or not len(log._rec_ids):
            item["note"] = "该文件缺少时间轴数据（可能为导出片段或空日志）"
            return item
        try:
            tl = log.timeline_page(limit=1)
        except Exception as e:
            item["note"] = f"生成 RCD 状态时间线失败：{e}"
            return item
        ws2 = float(tl.get("wall_start_ms") if tl.get("wall_start_ms") is not None else ws)
        item["wall_start_ms"] = ws2
        alerts: list[dict[str, Any]] = []
        for a in tl.get("alerts") or []:
            t = float(a.get("t") or 0.0)
            end = a.get("end")
            end = t if end is None else float(end)
            alerts.append(
                {
                    "start_ms": round(ws2 + t * 1000.0, 1),
                    "end_ms": round(ws2 + end * 1000.0, 1),
                    "duration_ms": round(max(0.0, end - t) * 1000.0, 1),
                    "level": a.get("level") or "alarm",
                    "module": a.get("module") or "",
                    "tip": a.get("tip") or a.get("title") or "",
                    "title": a.get("title") or "",
                    "text": a.get("text") or "",
                    "advice": a.get("advice") or "",
                    "value": a.get("value"),
                    "initial": bool(a.get("initial")),
                    "topic": a.get("topic") or "",
                    "label": a.get("label") or "",
                }
            )
        alerts.sort(key=lambda x: x["start_ms"])
        item["alerts"] = alerts[:1500]
        item["alerts_total"] = int(tl.get("alerts_total") or len(alerts))
        groups: list[dict[str, Any]] = []
        for g in tl.get("alert_groups") or []:
            ft = g.get("first_t")
            if ft is None:
                ft = g.get("t") or 0
            last_end = g.get("last_end")
            if last_end is None:
                last_end = g.get("last_t")
            if last_end is None:
                last_end = ft
            occ = []
            for o in g.get("occurrences") or []:
                ot = float(o.get("t") or 0.0)
                oe = o.get("end")
                oe = ot if oe is None else float(oe)
                occ.append(
                    {
                        "start_ms": round(ws2 + ot * 1000.0, 1),
                        "end_ms": round(ws2 + oe * 1000.0, 1),
                        "duration_ms": round(max(0.0, oe - ot) * 1000.0, 1),
                        "initial": bool(o.get("initial")),
                    }
                )
            groups.append(
                {
                    "module": g.get("module") or "",
                    "tip": g.get("tip") or g.get("title") or "",
                    "title": g.get("title") or "",
                    "text": g.get("text") or "",
                    "level": g.get("level") or "alarm",
                    "advice": g.get("advice") or "",
                    "count": int(g.get("count") or 0),
                    "total_duration_ms": round(float(g.get("total_duration") or 0.0) * 1000.0, 1),
                    "first_ms": round(ws2 + float(ft) * 1000.0, 1),
                    "last_ms": round(ws2 + float(last_end) * 1000.0, 1),
                    "initial": bool(g.get("initial")),
                    "topic": g.get("topic") or "",
                    "occurrences": occ[:30],
                    "file": path.name,
                }
            )
        item["alert_groups"] = groups[:400]
        item["groups_total"] = int(tl.get("alert_groups_total") or len(groups))
        item["alert_summary"] = tl.get("alert_summary") or {
            "total": len(alerts),
            "error": sum(1 for a in alerts if a["level"] == "error"),
            "alarm": sum(1 for a in alerts if a["level"] == "alarm"),
        }
        if item["alerts_total"] > len(item["alerts"]):
            item["note"] = f"告警较多，仅保留前 {len(item['alerts'])} 条用于时间线"
        return item
    finally:
        log = None


def _load_laser_entry(path: Path, name: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": name or path.name,
        "size": path.stat().st_size if path.exists() else 0,
        "type": "laser",
        "rel_path": name or path.name,
        "format": "",
        "session": "",
        "frames": 0,
        "beams": 0,
        "fps": None,
        "pose_valid": False,
        "start_ms": None,
        "end_ms": None,
        "duration_ms": 0.0,
        "start_deg": 0.0,
        "step_deg": 0.0,
        "extrinsics": None,
        "bounds": None,
        "sensor": None,
        "note": "",
        "error": None,
    }
    try:
        meta, _blob = laser_log.load_laser_log(path, with_blob=False)
    except Exception as e:
        item["error"] = str(e)
        return item
    start = meta.get("start_ms")
    end = meta.get("end_ms")
    item.update(
        {
            "format": meta.get("type") or "",
            "session": "",
            "frames": int(meta.get("frames") or 0),
            "beams": int(meta.get("beams") or 0),
            "fps": meta.get("fps"),
            "pose_valid": bool(meta.get("pose_valid")),
            "start_ms": start,
            "end_ms": end,
            "duration_ms": float(meta.get("duration_ms") or 0.0),
            "start_deg": float(meta.get("start_deg") or 0.0),
            "step_deg": float(meta.get("step_deg") or 0.0),
            "extrinsics": meta.get("extrinsics"),
            "bounds": meta.get("bounds"),
            "sensor": meta.get("sensor"),
            "note": meta.get("note") or "",
        }
    )
    if start is None:
        item["note"] = item["note"] or "缺少时间信息，无法对齐到统一时间轴"
    return item


class BundleData:
    def __init__(self, bid: str, directory: Path, entries: list[dict[str, Any]] | None = None):
        self.id = bid
        self.dir = directory
        self.evt_logs: list[evt_log.EvtLog] = []
        self.sens_logs: list[sens_log.SensLog] = []
        self.rcd_entries: list[dict[str, Any]] = []
        self.laser_entries: list[dict[str, Any]] = []
        self.parse_errors: list[dict[str, Any]] = []
        self.file_types: dict[str, str] = {}
        self.rel_paths: dict[str, str] = {}
        entries = entries if entries is not None else _bundle_entries(directory)
        entries = sorted(entries, key=lambda e: str(e.get("rel_path") or e.get("name") or "").lower())
        for entry in entries:
            f = entry.get("_path")
            name = str(entry.get("name") or (f.name if f is not None else ""))
            rel_path = str(entry.get("rel_path") or name)
            if f is None or not Path(f).is_file():
                self.parse_errors.append({"name": name, "rel_path": rel_path, "error": "索引指向的文件不存在（内容仓库文件可能已被清理）"})
                continue
            try:
                kind = entry.get("type") if entry.get("type") in ACCEPTED_TYPES else _classify_file(Path(f))
                if kind == "evt":
                    log = evt_log.EvtLog(f, name=name)
                    self.evt_logs.append(log)
                    self.file_types[name] = "evt"
                    self.rel_paths[name] = rel_path
                elif kind == "sens":
                    log = sens_log.SensLog(f, name=name)
                    self.sens_logs.append(log)
                    self.file_types[name] = "sens"
                    self.rel_paths[name] = rel_path
                elif kind == "rcd":
                    rcd = _load_rcd_entry(Path(f), name=name)
                    rcd["rel_path"] = rel_path
                    rcd["_path"] = Path(f)
                    rcd["_store"] = entry.get("store") or ""
                    self.rcd_entries.append(rcd)
                    self.file_types[name] = "rcd"
                    self.rel_paths[name] = rel_path
                elif kind == "laser":
                    laser = _load_laser_entry(Path(f), name=name)
                    laser["rel_path"] = rel_path
                    laser["_path"] = Path(f)
                    laser["_store"] = entry.get("store") or ""
                    self.laser_entries.append(laser)
                    self.file_types[name] = "laser"
                    self.rel_paths[name] = rel_path
                else:
                    self.parse_errors.append(
                        {"name": name, "rel_path": rel_path, "error": "未识别到 EVT / SENS / RCD / 激光日志结构"}
                    )
            except Exception as e:
                self.parse_errors.append({"name": name, "rel_path": rel_path, "error": str(e)})

        tmp_events: list[tuple[int, int, int, dict[str, Any]]] = []
        for li, log in enumerate(self.evt_logs):
            for e in log.events:
                tmp_events.append((e["wall_ms"], li, e["seq"], e))
        tmp_events.sort(key=lambda x: x[:3])
        self.events: list[dict[str, Any]] = []
        for i, (_t, _li, _seq, e) in enumerate(tmp_events):
            e = dict(e)
            e["seq"] = i
            self.events.append(e)

        self.sens = sens_log.SensBundle(self.sens_logs) if self.sens_logs else None
        starts: list[float] = []
        ends: list[float] = []
        if self.events:
            starts.append(self.events[0]["wall_ms"])
            ends.append(self.events[-1]["wall_ms"])
        if self.sens and self.sens.start_ms is not None:
            starts.append(self.sens.start_ms)
            ends.append(self.sens.end_ms or self.sens.start_ms)
        for entry in self.rcd_entries:
            if entry.get("wall_start_ms") is not None:
                starts.append(entry["wall_start_ms"])
                ends.append(entry.get("wall_end_ms") or entry["wall_start_ms"])
        for entry in self.laser_entries:
            if entry.get("start_ms") is not None and not entry.get("error"):
                starts.append(float(entry["start_ms"]))
                ends.append(float(entry.get("end_ms") or entry["start_ms"]))
        self.start_ms: float | None = min(starts) if starts else None
        self.end_ms: float | None = max(ends) if ends else None
        self._alarms: list[dict[str, Any]] | None = None
        self._decisions: dict[str, Any] | None = None
        self._tasks: dict[str, Any] | None = None
        self._summary: dict[str, Any] | None = None
        self._rcd_groups: list[dict[str, Any]] | None = None

    @property
    def duration(self) -> float:
        if self.start_ms is None or self.end_ms is None:
            return 0.0
        return max(0.0, (self.end_ms - self.start_ms) / 1000.0)

    @property
    def alarms(self) -> list[dict[str, Any]]:
        if self._alarms is None:
            self._alarms = evt_log.aggregate_alarms(self.events, self.end_ms)
        return self._alarms

    @property
    def decisions(self) -> dict[str, Any]:
        if self._decisions is None:
            self._decisions = evt_log.aggregate_decisions(self.events, self.start_ms, self.end_ms)
        return self._decisions

    @property
    def tasks(self) -> dict[str, Any]:
        if self._tasks is None:
            self._tasks = evt_log.aggregate_tasks(self.events, self.start_ms, self.end_ms)
        return self._tasks

    @property
    def evt_summary(self) -> dict[str, Any]:
        if self._summary is None:
            self._summary = evt_log.summarize_events(self.events)
        return self._summary

    def robot_id(self) -> str | None:
        for log in self.evt_logs:
            m = re.match(r"evt_(\d+)_", log.name)
            if m:
                return m.group(1)
        for log in self.sens_logs:
            m = re.search(r"_(\d{3,6})_", log.name)
            if m:
                return m.group(1)
        for entry in self.rcd_entries:
            m = re.match(r"rcd_(\d+)_", entry["name"])
            if m:
                return m.group(1)
        for entry in self.laser_entries:
            m = re.search(r"lidar_[^_]+_(\d{3,6})_", entry["name"])
            if m:
                return m.group(1)
        return None

    def file_infos(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for log in self.evt_logs:
            info = log.file_info()
            info["rel_path"] = self.rel_paths.get(log.name, log.name)
            info["rel_start"] = (
                None if log.start_ms is None or self.start_ms is None else round((log.start_ms - self.start_ms) / 1000.0, 3)
            )
            info["rel_end"] = (
                None if log.end_ms is None or self.start_ms is None else round((log.end_ms - self.start_ms) / 1000.0, 3)
            )
            out.append(info)
        for log in self.sens_logs:
            info = log.file_info()
            info["rel_path"] = self.rel_paths.get(log.name, log.name)
            ws = log.wall_start_ms
            we = log.wall_end_ms
            info["rel_start"] = None if ws is None or self.start_ms is None else round((ws - self.start_ms) / 1000.0, 3)
            info["rel_end"] = None if we is None or self.start_ms is None else round((we - self.start_ms) / 1000.0, 3)
            out.append(info)
        for entry in self.rcd_entries:
            ws = entry.get("wall_start_ms")
            we = entry.get("wall_end_ms")
            out.append(
                {
                    "name": entry["name"],
                    "rel_path": entry.get("rel_path") or entry["name"],
                    "size": entry.get("size", 0),
                    "type": "rcd",
                    "session": entry.get("session"),
                    "record_count": entry.get("record_count", 0),
                    "duration": entry.get("duration", 0),
                    "start_ms": ws,
                    "end_ms": we,
                    "rel_start": None if ws is None or self.start_ms is None else round((ws - self.start_ms) / 1000.0, 3),
                    "rel_end": None if we is None or self.start_ms is None else round((we - self.start_ms) / 1000.0, 3),
                    "alerts_total": entry.get("alerts_total", 0),
                    "groups_total": entry.get("groups_total", 0),
                    "note": entry.get("note") or "",
                    "error": entry.get("error"),
                }
            )
        for entry in self.laser_entries:
            ws = entry.get("start_ms")
            we = entry.get("end_ms")
            out.append(
                {
                    "name": entry["name"],
                    "rel_path": entry.get("rel_path") or entry["name"],
                    "size": entry.get("size", 0),
                    "type": "laser",
                    "session": entry.get("format") or "",
                    "record_count": entry.get("frames", 0),
                    "frames": entry.get("frames", 0),
                    "beams": entry.get("beams", 0),
                    "fps": entry.get("fps"),
                    "pose_valid": entry.get("pose_valid", False),
                    "duration": round(float(entry.get("duration_ms") or 0.0) / 1000.0, 3),
                    "start_ms": ws,
                    "end_ms": we,
                    "rel_start": None if ws is None or self.start_ms is None else round((ws - self.start_ms) / 1000.0, 3),
                    "rel_end": None if we is None or self.start_ms is None else round((we - self.start_ms) / 1000.0, 3),
                    "note": entry.get("note") or "",
                    "error": entry.get("error"),
                }
            )
        for err in self.parse_errors:
            out.append({"name": err["name"], "rel_path": err.get("rel_path"), "type": "error", "error": err["error"], "size": 0})
        out.sort(key=lambda f: (f.get("rel_start") if f.get("rel_start") is not None else 1e12))
        return out

    def _lanes(self, threshold: float) -> list[dict[str, Any]]:
        start = self.start_ms or 0.0

        def rel(ms: float) -> float:
            return round((ms - start) / 1000.0, 3)

        lanes: list[dict[str, Any]] = []
        if self.events:
            segs: list[dict[str, Any]] = []
            for g in self.alarms:
                for occ in g["occurrences"]:
                    st = occ["start_ms"]
                    en = occ["end_ms"] if occ["end_ms"] is not None else (self.end_ms or st)
                    decs = "；".join(g.get("decs_values") or [])
                    text = g["title"] + (f"：{decs}" if decs else "")
                    segs.append(
                        {
                            "start": rel(st),
                            "end": rel(max(st, en)),
                            "level": g["level"],
                            "text": text,
                            "value": g.get("code") or g.get("m"),
                            "advice": g.get("advice") or "",
                            "initial": False,
                        }
                    )
            segs.sort(key=lambda s: s["start"])
            if segs:
                lanes.append(
                    {
                        "key": "evt-alarm",
                        "module": "EVT",
                        "tip": "状态告警",
                        "topic": "evt",
                        "label": "alarm",
                        "type": "alarm",
                        "segments": segs,
                        "alert_count": len(segs),
                        "has_alert": True,
                    }
                )

            dec_segs = [
                {
                    "start": rel(sp["start_ms"]),
                    "end": rel(sp["end_ms"]),
                    "level": sp["level"],
                    "text": sp["state"],
                    "value": sp["state"],
                    "advice": "决策处于等待恢复状态，结合同时段定位/感知告警排查"
                    if sp["level"] in ("alarm", "error")
                    else "",
                    "initial": sp.get("initial", False),
                }
                for sp in self.decisions.get("spans") or []
            ]
            if dec_segs:
                lanes.append(
                    {
                        "key": "evt-decision",
                        "module": "EVT",
                        "tip": "决策状态",
                        "topic": "evt",
                        "label": "decision",
                        "type": "decision",
                        "segments": dec_segs,
                        "alert_count": sum(1 for s in dec_segs if s["level"] != "normal"),
                        "has_alert": any(s["level"] != "normal" for s in dec_segs),
                    }
                )

            task_segs = [
                {
                    "start": rel(sp["start_ms"]),
                    "end": rel(sp["end_ms"]),
                    "level": sp["level"],
                    "text": sp["state"],
                    "value": sp["state"],
                    "advice": "",
                    "initial": False,
                }
                for sp in self.tasks.get("spans") or []
            ]
            if task_segs:
                lanes.append(
                    {
                        "key": "evt-task",
                        "module": "EVT",
                        "tip": "任务状态",
                        "topic": "evt",
                        "label": "task",
                        "type": "task",
                        "segments": task_segs,
                        "alert_count": 0,
                        "has_alert": False,
                    }
                )

        if self.sens is not None:
            alerts = self.sens.distance_alerts(threshold)
            if alerts:
                segs = [
                    {
                        "start": rel(a["start_ms"]),
                        "end": rel(max(a["end_ms"], a["start_ms"])),
                        "level": a["level"],
                        "text": a["text"],
                        "value": a["min_mm"],
                        "advice": a["advice"],
                        "initial": False,
                    }
                    for a in alerts
                ]
                lanes.append(
                    {
                        "key": "sens-dist",
                        "module": "SENS",
                        "tip": "障碍距离",
                        "topic": "sens_outp_extra_info",
                        "label": "obs_dist",
                        "type": "distance",
                        "segments": segs,
                        "alert_count": len(segs),
                        "has_alert": True,
                    }
                )

            state = self.sens.state_segments()
            advice_by_code: dict[int, str] = {}
            for g in self.sens.error_groups():
                if g["advice"]:
                    advice_by_code[g["value"]] = g["advice"]
            err_segs = [
                {
                    "start": rel(sp["start_ms"]),
                    "end": rel(max(sp["end_ms"], sp["start_ms"])),
                    "level": sp["level"],
                    "text": ("感知错误：" + sp["text"]) if sp["value"] else "感知错误码：正常",
                    "value": sp["value"],
                    "advice": advice_by_code.get(sp["value"], ""),
                    "initial": True,
                }
                for sp in state["error"]
            ]
            if err_segs:
                lanes.append(
                    {
                        "key": "sens-error",
                        "module": "SENS",
                        "tip": "感知错误",
                        "topic": "sens_outp(0x81b)",
                        "label": "mrasens_error",
                        "type": "error",
                        "segments": err_segs,
                        "alert_count": sum(1 for s in err_segs if s["level"] != "normal"),
                        "has_alert": any(s["level"] != "normal" for s in err_segs),
                    }
                )
            warn_segs = [
                {
                    "start": rel(sp["start_ms"]),
                    "end": rel(max(sp["end_ms"], sp["start_ms"])),
                    "level": sp["level"],
                    "text": ("感知告警：" + sp["text"]) if sp["value"] else "感知告警码：正常",
                    "value": sp["value"],
                    "advice": advice_by_code.get(sp["value"], ""),
                    "initial": True,
                }
                for sp in state["warning"]
            ]
            if warn_segs and any(s["value"] for s in warn_segs):
                lanes.append(
                    {
                        "key": "sens-warning",
                        "module": "SENS",
                        "tip": "感知告警",
                        "topic": "sens_outp(0x81c)",
                        "label": "mrasens_warning",
                        "type": "warning",
                        "segments": warn_segs,
                        "alert_count": sum(1 for s in warn_segs if s["level"] != "normal"),
                        "has_alert": any(s["level"] != "normal" for s in warn_segs),
                    }
                )
        if self.rcd_entries:
            rcd_segs = []
            for entry in self.rcd_entries:
                for a in entry.get("alerts") or []:
                    st = a["start_ms"]
                    en = a["end_ms"]
                    rcd_segs.append(
                        {
                            "start": rel(st),
                            "end": rel(max(st, en)),
                            "level": a.get("level") or "alarm",
                            "text": f"{a.get('module', '')} · {a.get('tip', '')}：{a.get('text', '')}".strip(" ·："),
                            "value": a.get("value"),
                            "advice": a.get("advice") or "",
                            "initial": bool(a.get("initial")),
                        }
                    )
            rcd_segs.sort(key=lambda x: x["start"])
            if rcd_segs:
                lanes.append(
                    {
                        "key": "rcd-alert",
                        "module": "RCD",
                        "tip": "状态告警",
                        "topic": "rcd",
                        "label": "alert",
                        "type": "alarm",
                        "segments": rcd_segs[:800],
                        "alert_count": len(rcd_segs),
                        "has_alert": True,
                    }
                )
        if self.laser_entries:
            laser_segs = []
            for entry in self.laser_entries:
                ws = entry.get("start_ms")
                we = entry.get("end_ms")
                if ws is None or entry.get("error"):
                    continue
                laser_segs.append(
                    {
                        "start": rel(float(ws)),
                        "end": rel(max(float(ws), float(we or ws))),
                        "level": "normal",
                        "text": f"{entry['name']} · {entry.get('frames', 0)} 帧"
                        + ("" if entry.get("pose_valid") else "（无位姿）"),
                        "value": entry.get("frames", 0),
                        "advice": "",
                        "initial": False,
                    }
                )
            laser_segs.sort(key=lambda x: x["start"])
            if laser_segs:
                lanes.append(
                    {
                        "key": "laser",
                        "module": "LASER",
                        "tip": "激光轮廓",
                        "topic": "laser",
                        "label": "frames",
                        "type": "laser",
                        "segments": laser_segs,
                        "alert_count": 0,
                        "has_alert": False,
                    }
                )
        return lanes

    def _bins(self, n_bins: int = 48) -> list[dict[str, Any]]:
        if not self.start_ms or not self.end_ms or self.end_ms <= self.start_ms:
            return []
        dur = self.duration
        bins = [
            {
                "t0": round(dur * i / n_bins, 2),
                "t1": round(dur * (i + 1) / n_bins, 2),
                "evt_events": 0,
                "evt_alarms": 0,
                "evt_waiting": 0,
                "rcd_alarms": 0,
                "sens_cost": None,
                "sens_obs": None,
                "dist_min": None,
            }
            for i in range(n_bins)
        ]
        _cost_sum = [0.0] * n_bins
        _cost_n = [0] * n_bins

        def idx(ms: float) -> int:
            r = max(0.0, min(0.999999, (ms - self.start_ms) / max(1.0, self.end_ms - self.start_ms)))
            return int(r * n_bins)

        for e in self.events:
            i = idx(e["wall_ms"])
            bins[i]["evt_events"] += 1
            if e["kind"] == "alarm":
                bins[i]["evt_alarms"] += 1
        for entry in self.rcd_entries:
            for a in entry.get("alerts") or []:
                bins[idx(a["start_ms"])]["rcd_alarms"] += 1
        for sp in self.decisions.get("spans") or []:
            if sp["level"] not in ("alarm", "error"):
                continue
            i0 = idx(sp["start_ms"])
            i1 = idx(max(sp["start_ms"], sp["end_ms"] - 1))
            for i in range(i0, min(n_bins, i1 + 1)):
                bins[i]["evt_waiting"] = 1
        if self.sens is not None:
            for t, v in self.sens.cost:
                i = idx(t)
                _cost_sum[i] += v
                _cost_n[i] += 1
            for i in range(n_bins):
                if _cost_n[i]:
                    bins[i]["sens_cost"] = round(_cost_sum[i] / _cost_n[i], 2)
            for t, v in self.sens.obs_counts:
                i = idx(t)
                cur = bins[i]["sens_obs"]
                bins[i]["sens_obs"] = v if cur is None else max(cur, v)
            for row in self.sens.distances:
                i = idx(row[0])
                real = [x for x in row[1:5] if x < sens_log._SENTINEL_MM]
                if real:
                    m = min(real)
                    cur = bins[i]["dist_min"]
                    bins[i]["dist_min"] = round(m, 1) if cur is None else min(cur, round(m, 1))
        return bins

    def _findings(self, threshold: float) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        if self.start_ms is None:
            return findings
        for g in self.alarms:
            occ = g["occurrences"]
            parts = [f"共 {g['count']} 次"]
            if g["total_duration_ms"]:
                parts.append(f"累计持续 {_fmt_dur(g['total_duration_ms'])}")
            if g["ongoing"]:
                parts.append("仍有未恢复记录")
            if g["codes"]:
                parts.append("告警码 " + " / ".join(str(c) for c in g["codes"]))
            if g.get("decs_values"):
                parts.append("；".join(g["decs_values"]))
            if occ:
                parts.append(f"首次 {_fmt_wall(occ[0]['start_ms'])}")
                if occ[0].get("x") is not None:
                    parts.append(f"位置 ({occ[0]['x']}, {occ[0]['y']})")
            title = g["title"] + (f"（{g['table_name']}）" if g.get("table_name") else "")
            findings.append(
                {
                    "level": g["level"],
                    "source": "evt",
                    "title": title,
                    "detail": "，".join(parts),
                    "advice": g.get("advice") or "",
                    "wall_ms": occ[0]["start_ms"] if occ else g["first_ms"],
                    "rel": round((occ[0]["start_ms"] if occ else g["first_ms"]) - self.start_ms, 0) / 1000.0,
                }
            )
        dec = self.decisions
        if dec.get("waiting_ms"):
            wait_states = [c for c in dec["states"] if c["level"] in ("alarm", "error")]
            state_txt = "、".join(f"{c['state']} {c['count']} 次" for c in wait_states)
            first_wait = next((sp for sp in dec["spans"] if sp["level"] in ("alarm", "error")), None)
            findings.append(
                {
                    "level": "alarm",
                    "source": "evt",
                    "title": "决策进入等待恢复状态",
                    "detail": f"累计等待 {_fmt_dur(dec['waiting_ms'])}（{state_txt}）",
                    "advice": "等待恢复期间任务会暂停/转人工，结合同时段定位、感知与急停记录排查原因",
                    "wall_ms": first_wait["start_ms"] if first_wait else None,
                    "rel": round(((first_wait["start_ms"] if first_wait else self.start_ms) - self.start_ms) / 1000.0, 3),
                }
            )
        if self.evt_logs:
            tk = self.tasks
            if tk["tasks"]:
                parts = []
                for t in tk["tasks"]:
                    parts.append(
                        f"#{t['tid']} {t['mission_type'] or ''}/{t['task_type'] or ''}（{t['count']} 条，移动方向：{'、'.join(t['move_types']) or '—'}）"
                    )
                findings.append(
                    {
                        "level": "info",
                        "source": "evt",
                        "title": f"任务记录：{len(tk['tasks'])} 个任务编号",
                        "detail": "；".join(parts),
                        "advice": "",
                        "wall_ms": tk["tasks"][0]["first_ms"],
                        "rel": 0.0,
                    }
                )
        if self.sens is not None:
            ss = self.sens.summary(threshold)
            err = ss["errors"]
            warn = ss["warnings"]
            if err or warn:
                findings.append(
                    {
                        "level": "error" if err else "alarm",
                        "source": "sens",
                        "title": "感知库错误/告警码非零",
                        "detail": "；".join(f"{g['title']} {g['value']}（{g['name']}）{g['count']} 帧" for g in err + warn),
                        "advice": next((g["advice"] for g in err + warn if g.get("advice")), ""),
                        "wall_ms": (err or warn)[0]["first_ms"],
                        "rel": (err or warn)[0]["first_rel"],
                    }
                )
            else:
                findings.append(
                    {
                        "level": "info",
                        "source": "sens",
                        "title": "感知库错误码 / 告警码全程为 0",
                        "detail": f"共解析 {ss['frames']} 帧、{ss['records']} 条记录，感知库输出状态正常",
                        "advice": "",
                        "wall_ms": self.sens.start_ms,
                        "rel": 0.0,
                    }
                )
            cost = ss["cost"]
            if cost.get("count"):
                level = "alarm" if (cost.get("p95") or 0) >= 10 else "info"
                findings.append(
                    {
                        "level": level,
                        "source": "sens",
                        "title": "感知处理耗时",
                        "detail": (
                            f"统计 {cost['count']} 帧：平均 {cost['avg']} ms，P50 {cost['p50']} ms，"
                            f"P95 {cost['p95']} ms，最大 {cost['max']} ms"
                            f"（{_fmt_wall(cost.get('max_wall_ms'))}）；≥10 ms 共 {cost['slow_count']} 帧"
                        ),
                        "advice": "",
                        "wall_ms": self.sens.start_ms,
                        "rel": 0.0,
                    }
                )
            for g in ss["distance_alert_groups"]:
                findings.append(
                    {
                        "level": g["level"],
                        "source": "sens",
                        "title": f"{g['direction_name']}障碍距离过近：最近 {g['min_mm']:.0f} mm",
                        "detail": (
                            f"阈值 {threshold:.0f} mm，共 {g['count']} 段，累计 {_fmt_dur(g['total_duration_ms'])}，"
                            f"首次 {_fmt_wall(g['first_ms'])}"
                        ),
                        "advice": g.get("advice") or "",
                        "wall_ms": g["first_ms"],
                        "rel": round((g["first_ms"] - self.start_ms) / 1000.0, 3),
                    }
                )
            obs = ss["obstacles"]
            if obs.get("frames"):
                findings.append(
                    {
                        "level": "info",
                        "source": "sens",
                        "title": f"车体轨迹 {ss['travel_m']:.1f} m · 障碍物峰值 {obs['max']} 个",
                        "detail": (
                            f"SENS 日志覆盖 {_fmt_wall(self.sens.start_ms)}–{_fmt_wall(self.sens.end_ms)}"
                            f"（{_fmt_dur(self.sens.duration * 1000)}）；障碍物数量平均 {obs['avg']} 个/帧，"
                            f"最大 {obs['max']} 个（{_fmt_wall(obs.get('max_wall_ms'))}）"
                        ),
                        "advice": "",
                        "wall_ms": self.sens.start_ms,
                        "rel": round((self.sens.start_ms - self.start_ms) / 1000.0, 3),
                    }
                )
        if self.rcd_entries:
            rcd_groups = self.rcd_groups()
            agg_groups: dict[tuple, dict[str, Any]] = {}
            for g in rcd_groups:
                key = (g.get("text"), g.get("level"))
                cur = agg_groups.get(key)
                if cur is None:
                    cur = {
                        "text": g.get("text") or "未知状态",
                        "level": g.get("level") or "alarm",
                        "advice": g.get("advice") or "",
                        "modules": [],
                        "count": 0,
                        "total_duration_ms": 0.0,
                        "first_ms": g.get("first_ms"),
                    }
                    agg_groups[key] = cur
                if g.get("module") and g["module"] not in cur["modules"]:
                    cur["modules"].append(g["module"])
                cur["count"] += g.get("count") or 0
                cur["total_duration_ms"] += g.get("total_duration_ms") or 0.0
                if g.get("first_ms") is not None:
                    cur["first_ms"] = g["first_ms"] if cur["first_ms"] is None else min(cur["first_ms"], g["first_ms"])
                if g.get("advice") and not cur["advice"]:
                    cur["advice"] = g["advice"]
            for cur in sorted(
                agg_groups.values(),
                key=lambda g: (0 if g["level"] == "error" else 1, -(g["total_duration_ms"] or 0)),
            )[:4]:
                advice = cur["advice"] or "打开 RCD 日志查看器核对对应状态曲线与定位信息"
                if "控制权" in cur["text"]:
                    advice = "RCD 显示部分轮组/旋转机构未听从主控控制，需结合急停、安全回路与驱动器状态确认；可在 RCD 日志查看器中查看对应状态曲线"
                findings.append(
                    {
                        "level": cur["level"],
                        "source": "rcd",
                        "title": f"RCD 状态告警：{cur['text']}",
                        "detail": (
                            f"{len(cur['modules'])} 个状态字段（{'、'.join(cur['modules'][:5])}），"
                            f"共 {cur['count']} 次，累计 {_fmt_dur(cur['total_duration_ms'])}"
                            + (f"，首次 {_fmt_wall(cur['first_ms'])}" if cur.get("first_ms") else "")
                        ),
                        "advice": advice,
                        "wall_ms": cur.get("first_ms") or self.start_ms,
                        "rel": round(((cur.get("first_ms") or self.start_ms) - self.start_ms) / 1000.0, 3),
                    }
                )
            rcd_stats = self.rcd_payload()["summary"]
            notes = [e["name"] for e in self.rcd_entries if e.get("wall_start_ms") is None and not e.get("error")]
            findings.append(
                {
                    "level": "info",
                    "source": "rcd",
                    "title": f"RCD 日志：{rcd_stats['files']} 个文件，{rcd_stats['alerts']} 条状态告警",
                    "detail": (
                        f"RCD 覆盖 {_fmt_wall(rcd_stats.get('start_ms'))}–{_fmt_wall(rcd_stats.get('end_ms'))}"
                        + (f"；{len(notes)} 个文件缺少时间轴数据" if notes else "")
                    ),
                    "advice": "",
                    "wall_ms": rcd_stats.get("start_ms") or self.start_ms,
                    "rel": 0.0,
                }
            )
        if self.evt_logs and self.sens_logs and self.start_ms is not None:
            es = self.events[0]["wall_ms"] if self.events else None
            ee = self.events[-1]["wall_ms"] if self.events else None
            se = self.sens.end_ms if self.sens else None
            if se is not None and ee is not None and ee - se > 120000:
                findings.append(
                    {
                        "level": "info",
                        "source": "bundle",
                        "title": "SENS 日志覆盖时间早于 EVT 日志结束",
                        "detail": (
                            f"EVT 覆盖 {_fmt_wall(es)}–{_fmt_wall(ee)}，SENS 仅覆盖 "
                            f"{_fmt_wall(self.sens.start_ms)}–{_fmt_wall(se)}，之后时段缺少感知日志"
                        ),
                        "advice": "",
                        "wall_ms": se,
                        "rel": round((se - self.start_ms) / 1000.0, 3),
                    }
                )
        order = {"error": 0, "alarm": 1, "normal": 2, "info": 3}
        findings.sort(key=lambda f: (order.get(f["level"], 9), f.get("wall_ms") or 0))
        return findings

    def rcd_groups(self) -> list[dict[str, Any]]:
        if self._rcd_groups is not None:
            return self._rcd_groups
        combined: dict[tuple, dict[str, Any]] = {}
        for entry in self.rcd_entries:
            for g in entry.get("alert_groups") or []:
                key = (g.get("module"), g.get("tip"), g.get("text"), g.get("level"))
                cur = combined.get(key)
                if cur is None:
                    cur = {
                        "module": g.get("module") or "",
                        "tip": g.get("tip") or "",
                        "title": g.get("title") or "",
                        "text": g.get("text") or "",
                        "level": g.get("level") or "alarm",
                        "advice": g.get("advice") or "",
                        "count": 0,
                        "total_duration_ms": 0.0,
                        "first_ms": g.get("first_ms"),
                        "last_ms": g.get("last_ms"),
                        "initial": True,
                        "topic": g.get("topic") or "",
                        "occurrences": [],
                        "files": [],
                    }
                    combined[key] = cur
                cur["count"] += int(g.get("count") or 0)
                cur["total_duration_ms"] += float(g.get("total_duration_ms") or 0.0)
                if g.get("first_ms") is not None:
                    cur["first_ms"] = g["first_ms"] if cur["first_ms"] is None else min(cur["first_ms"], g["first_ms"])
                if g.get("last_ms") is not None:
                    cur["last_ms"] = g["last_ms"] if cur["last_ms"] is None else max(cur["last_ms"], g["last_ms"])
                cur["initial"] = cur["initial"] and bool(g.get("initial"))
                if g.get("advice") and not cur["advice"]:
                    cur["advice"] = g["advice"]
                for o in g.get("occurrences") or []:
                    if len(cur["occurrences"]) < 30:
                        cur["occurrences"].append(o)
                fname = g.get("file") or entry["name"]
                if fname not in cur["files"]:
                    cur["files"].append(fname)
        out = list(combined.values())
        out.sort(
            key=lambda g: (
                0 if g["level"] == "error" else 1,
                -(g["total_duration_ms"] or 0),
                -(g["count"] or 0),
            )
        )
        for g in out:
            g["occurrences_truncated"] = g["count"] > len(g["occurrences"])
        self._rcd_groups = out
        return out

    def rcd_payload(self) -> dict[str, Any]:
        files = []
        alerts = []
        for entry in self.rcd_entries:
            ws = entry.get("wall_start_ms")
            we = entry.get("wall_end_ms")
            files.append(
                {
                    "name": entry["name"],
                    "size": entry.get("size", 0),
                    "type": "rcd",
                    "session": entry.get("session"),
                    "record_count": entry.get("record_count", 0),
                    "start_ms": ws,
                    "end_ms": we,
                    "duration": entry.get("duration", 0),
                    "alerts_total": entry.get("alerts_total", 0),
                    "groups_total": entry.get("groups_total", 0),
                    "alert_summary": entry.get("alert_summary") or {},
                    "note": entry.get("note") or "",
                    "error": entry.get("error"),
                }
            )
            for a in entry.get("alerts") or []:
                item = dict(a)
                item["file"] = entry["name"]
                alerts.append(item)
        alerts.sort(key=lambda a: a["start_ms"])
        groups = self.rcd_groups()
        return {
            "wall_start_ms": self.start_ms,
            "bundle_start_ms": self.start_ms,
            "duration": round(self.duration, 3),
            "empty": not bool(self.rcd_entries),
            "files": files,
            "groups": groups,
            "alerts": alerts[:800],
            "alerts_total": sum(int(e.get("alerts_total") or len(e.get("alerts") or [])) for e in self.rcd_entries),
            "alerts_truncated": len(alerts) > 800,
            "summary": {
                "files": len(self.rcd_entries),
                "records": sum(int(e.get("record_count") or 0) for e in self.rcd_entries),
                "alerts": sum(int(e.get("alerts_total") or len(e.get("alerts") or [])) for e in self.rcd_entries),
                "groups": len(groups),
                "start_ms": min((e["wall_start_ms"] for e in self.rcd_entries if e.get("wall_start_ms") is not None), default=None),
                "end_ms": max((e.get("wall_end_ms") or e.get("wall_start_ms") for e in self.rcd_entries if e.get("wall_start_ms") is not None), default=None),
                "missing_time_files": sum(1 for e in self.rcd_entries if e.get("wall_start_ms") is None and not e.get("error")),
            },
        }

    def correlate(self, wall_ms: float, window_ms: int = 5000, threshold: float = DEFAULT_DIST_THRESHOLD) -> dict[str, Any]:
        from util.codec import rcd_mapping as _rm

        center = float(wall_ms)
        w0 = center - float(window_ms)
        w1 = center + float(window_ms)
        evt = []
        for e in evt_log.filter_events(self.events, start_ms=w0, end_ms=w1):
            evt.append(
                {
                    "seq": e["seq"],
                    "wall_ms": e["wall_ms"],
                    "rel": round((e["wall_ms"] - center) / 1000.0, 3),
                    "category": e["category"],
                    "kind": e["kind"],
                    "level": e["level"],
                    "summary": e["summary"],
                    "has_pos": e.get("has_pos", False),
                    "x": e.get("x"),
                    "y": e.get("y"),
                    "theta": e.get("theta"),
                    "text": e.get("text", "")[:600],
                    "alarm": e.get("alarm"),
                }
            )
        evt.sort(key=lambda e: e["wall_ms"])
        evt_total = len(evt)
        evt = evt[:120]

        sens_out: dict[str, Any] = {"has_data": False}
        if self.sens is not None:
            sb = self.sens
            covering = [
                l.name
                for l in sb.logs
                if l.wall_start_ms is not None
                and l.wall_end_ms is not None
                and l.wall_start_ms <= w1
                and l.wall_end_ms >= w0
            ]
            cost_vals = [v for t, v in sb.cost if w0 <= t <= w1]
            obs_vals = [v for t, v in sb.obs_counts if w0 <= t <= w1]
            dist_rows = [row for row in sb.distances if w0 <= row[0] <= w1]
            dir_mins: dict[str, float | None] = {}
            dir_names = {"left": "左侧", "top": "前方", "right": "右侧", "bottom": "后方"}
            for i, k in enumerate(("left", "top", "right", "bottom"), start=1):
                vals = [row[i] for row in dist_rows if row[i] < sens_log._SENTINEL_MM]
                dir_mins[k] = round(min(vals), 1) if vals else None
            nearest = None
            for k, v in dir_mins.items():
                if v is not None and (nearest is None or v < nearest["mm"]):
                    nearest = {"direction": k, "name": dir_names[k], "mm": v}
            if nearest is not None and dist_rows:
                idx = {"left": 1, "top": 2, "right": 3, "bottom": 4}[nearest["direction"]]
                for row in dist_rows:
                    if abs(row[idx] - nearest["mm"]) < 0.01:
                        nearest["wall_ms"] = int(row[0])
                        break
            alerts = [
                a
                for a in sb.distance_alerts(threshold)
                if a["start_ms"] <= w1 and a["end_ms"] >= w0
            ]
            errs: list[dict[str, Any]] = []
            for kind, recs, level, title in (
                ("error", sb.errors, "error", "感知错误码"),
                ("warning", sb.warnings, "alarm", "感知告警码"),
            ):
                counts: dict[int, list[int]] = {}
                for t, v in recs:
                    if v and w0 <= t <= w1:
                        counts.setdefault(v, []).append(int(t))
                for v, ts in counts.items():
                    entry = _rm.lookup_perception_code(v)
                    errs.append(
                        {
                            "kind": kind,
                            "level": level,
                            "title": title,
                            "value": v,
                            "name": (entry or {}).get("name") or f"未识别码 {v}",
                            "meaning": (entry or {}).get("meaning") or "",
                            "advice": (entry or {}).get("advice") or "",
                            "count": len(ts),
                            "first_ms": min(ts),
                            "last_ms": max(ts),
                        }
                    )
            traj = [(int(t), x, y, th) for t, x, y, th in sb.trajectory if w0 <= t <= w1]
            travel = 0.0
            prev = None
            for _t, x, y, _th in traj:
                if prev is not None:
                    travel += ((x - prev[0]) ** 2 + (y - prev[1]) ** 2) ** 0.5
                prev = (x, y)
            pts = [[x, y] for _t, x, y, _th in traj]
            if len(pts) > 180:
                step = len(pts) / 180
                pts = [pts[int(i * step)] for i in range(180)]
            sens_out = {
                "has_data": bool(covering or cost_vals or dist_rows or obs_vals or traj),
                "covering_files": covering,
                "cost": {
                    "count": len(cost_vals),
                    "avg": round(sum(cost_vals) / len(cost_vals), 2) if cost_vals else None,
                    "max": max(cost_vals) if cost_vals else None,
                },
                "obs_max": max(obs_vals) if obs_vals else None,
                "nearest": nearest,
                "dir_mins": dir_mins,
                "alerts": alerts[:20],
                "errors": errs,
                "traj": {
                    "count": len(traj),
                    "travel_m": round(travel / 1000.0, 2),
                    "points": pts,
                    "start": pts[0] if pts else None,
                    "end": pts[-1] if pts else None,
                },
            }

        rcd_cov = [
            {
                "name": e["name"],
                "start_ms": e.get("wall_start_ms"),
                "end_ms": e.get("wall_end_ms"),
                "record_count": e.get("record_count", 0),
                "note": e.get("note") or "",
                "error": e.get("error"),
            }
            for e in self.rcd_entries
            if e.get("wall_start_ms") is not None
            and e.get("wall_end_ms") is not None
            and e["wall_start_ms"] <= w1
            and e["wall_end_ms"] >= w0
        ]
        rcd_alerts = []
        for entry in self.rcd_entries:
            for a in entry.get("alerts") or []:
                if a["start_ms"] <= w1 and a["end_ms"] >= w0:
                    item = dict(a)
                    item["file"] = entry["name"]
                    rcd_alerts.append(item)
        rcd_alerts.sort(key=lambda a: a["start_ms"])
        rcd_groups: dict[tuple, dict[str, Any]] = {}
        for a in rcd_alerts:
            key = (a.get("module"), a.get("tip"), a.get("text"), a.get("level"))
            g = rcd_groups.get(key)
            if g is None:
                g = {
                    "module": a.get("module") or "",
                    "tip": a.get("tip") or "",
                    "text": a.get("text") or "",
                    "level": a.get("level") or "alarm",
                    "advice": a.get("advice") or "",
                    "count": 0,
                    "total_duration_ms": 0.0,
                    "first_ms": a["start_ms"],
                    "last_ms": a["end_ms"],
                }
                rcd_groups[key] = g
            g["count"] += 1
            g["total_duration_ms"] += a.get("duration_ms") or 0.0
            g["first_ms"] = min(g["first_ms"], a["start_ms"])
            g["last_ms"] = max(g["last_ms"], a["end_ms"])
            if a.get("advice") and not g["advice"]:
                g["advice"] = a["advice"]

        clipped_lanes: list[dict[str, Any]] = []
        if w1 > w0:
            for lane in self._lanes(threshold):
                segs = []
                for seg in lane["segments"]:
                    s_ms = self.start_ms + seg["start"] * 1000.0
                    e_ms = self.start_ms + seg["end"] * 1000.0
                    if e_ms < w0 or s_ms > w1:
                        continue
                    cs = max(w0, s_ms)
                    ce = min(w1, max(w0, e_ms))
                    item = dict(seg)
                    item["start"] = round((cs - w0) / 1000.0, 3)
                    item["end"] = round((ce - w0) / 1000.0, 3)
                    segs.append(item)
                if segs:
                    clipped = dict(lane)
                    clipped["segments"] = segs
                    clipped_lanes.append(clipped)

        return {
            "center_ms": center,
            "window_ms": window_ms,
            "window_start_ms": w0,
            "window_end_ms": w1,
            "duration": round((w1 - w0) / 1000.0, 3),
            "evt": evt,
            "evt_total": evt_total,
            "sens": sens_out,
            "rcd": {
                "covering_files": rcd_cov,
                "alerts": rcd_alerts[:80],
                "alerts_total": len(rcd_alerts),
                "groups": sorted(
                    rcd_groups.values(),
                    key=lambda g: (0 if g["level"] == "error" else 1, -g["total_duration_ms"]),
                )[:20],
            },
            "lanes": clipped_lanes,
        }

    def laser_summary(self) -> dict[str, Any]:
        return {
            "files": len(self.laser_entries),
            "frames": sum(int(e.get("frames") or 0) for e in self.laser_entries),
            "files_detail": [
                {
                    "name": e["name"],
                    "start_ms": e.get("start_ms"),
                    "end_ms": e.get("end_ms"),
                    "frames": e.get("frames", 0),
                    "beams": e.get("beams", 0),
                    "fps": e.get("fps"),
                    "pose_valid": bool(e.get("pose_valid")),
                    "note": e.get("note") or "",
                    "error": e.get("error"),
                }
                for e in self.laser_entries
            ],
        }

    def laser_payload(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for e in self.laser_entries:
            ws = e.get("start_ms")
            we = e.get("end_ms")
            rel_start = None if ws is None or self.start_ms is None else round((float(ws) - self.start_ms) / 1000.0, 3)
            rel_end = None if we is None or self.start_ms is None else round((float(we) - self.start_ms) / 1000.0, 3)
            out.append(
                {
                    "name": e["name"],
                    "rel_path": e.get("rel_path") or e["name"],
                    "size": e.get("size", 0),
                    "format": e.get("format") or "",
                    "frames": e.get("frames", 0),
                    "beams": e.get("beams", 0),
                    "fps": e.get("fps"),
                    "pose_valid": bool(e.get("pose_valid")),
                    "start_ms": ws,
                    "end_ms": we,
                    "duration_ms": e.get("duration_ms", 0.0),
                    "start_deg": e.get("start_deg", 0.0),
                    "step_deg": e.get("step_deg", 0.0),
                    "extrinsics": e.get("extrinsics"),
                    "bounds": e.get("bounds"),
                    "sensor": e.get("sensor"),
                    "rel_start": rel_start,
                    "rel_end": rel_end,
                    "note": e.get("note") or "",
                    "error": e.get("error"),
                }
            )
        return out

    def laser_entry(self, name: str) -> dict[str, Any] | None:
        for e in self.laser_entries:
            if e.get("name") == name:
                return e
        return None

    def replay_payload(self, threshold: float = DEFAULT_DIST_THRESHOLD) -> dict[str, Any]:
        sens_out: dict[str, Any] = {
            "available": False,
            "files": [],
            "obstacle_frames": 0,
            "obstacle_points": 0,
            "trajectory": [],
            "trajectory_total": 0,
        }
        if self.sens is not None:
            sb = self.sens
            traj = sb.trajectory
            if len(traj) > 1500:
                step = len(traj) / 1500
                traj = [traj[int(i * step)] for i in range(1500)]
            sens_out = {
                "available": True,
                "files": [l.file_info() for l in sb.logs],
                "obstacle_frames": len(sb.obstacle_frames),
                "obstacle_points": sb.obstacle_frame_total,
                "trajectory": [
                    {"wall_ms": int(t), "x": int(x), "y": int(y), "th": int(th)}
                    for t, x, y, th in traj
                ],
                "trajectory_total": len(sb.trajectory),
                "start_ms": sb.start_ms,
                "end_ms": sb.end_ms,
            }
        return {
            "id": self.id,
            "name": _read_meta(self.dir).get("name") or "",
            "robot_id": self.robot_id(),
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration": round(self.duration, 3),
            "lanes": self._lanes(threshold),
            "lasers": self.laser_payload(),
            "sens": sens_out,
            "stats": {
                "evt_files": len(self.evt_logs),
                "sens_files": len(self.sens_logs),
                "rcd_files": len(self.rcd_entries),
                "laser_files": len(self.laser_entries),
                "evt_events": len(self.events),
                "evt_alarms": self.evt_summary["alarms"] if self.evt_logs else 0,
            },
        }

    def laser_blob(self, name: str) -> bytes:
        entry = self.laser_entry(name)
        if entry is None:
            raise HTTPException(status_code=404, detail="激光日志不存在")
        if entry.get("error"):
            raise HTTPException(status_code=400, detail=f"激光日志解析失败：{entry['error']}")
        path = Path(entry["_path"])
        key = f"{path}:{path.stat().st_mtime_ns if path.exists() else 0}"
        with _lock:
            cached = _laser_blob_cache.get(key)
            if cached is not None:
                _laser_blob_cache.move_to_end(key)
                return cached
        try:
            _meta, blob = laser_log.load_laser_log(path)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"激光日志解析失败：{e}")
        with _lock:
            _laser_blob_cache[key] = blob
            _laser_blob_cache.move_to_end(key)
            while len(_laser_blob_cache) > _MAX_LASER_BLOBS or (
                len(_laser_blob_cache) > 1
                and sum(len(v) for v in _laser_blob_cache.values()) > _MAX_LASER_BLOB_BYTES
            ):
                _laser_blob_cache.popitem(last=False)
        return blob

    def obstacle_slice(self, start_ms: float, end_ms: float, max_points: int = 6000) -> dict[str, Any]:
        if self.sens is None:
            return {
                "available": False,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "frames": [],
                "frame_count": 0,
                "returned_points": 0,
                "total_points": 0,
                "truncated": False,
            }
        out = self.sens.obstacle_slice(start_ms, end_ms, max_points)
        out["available"] = True
        return out

    def overview(self, threshold: float = DEFAULT_DIST_THRESHOLD) -> dict[str, Any]:
        evt_sum = self.evt_summary if self.evt_logs else None
        sens_sum = self.sens.summary(threshold) if self.sens is not None else None
        dec = self.decisions if self.evt_logs else None
        tk = self.tasks if self.evt_logs else None
        return {
            "id": self.id,
            "name": _read_meta(self.dir).get("name") or "",
            "robot_id": self.robot_id(),
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration": round(self.duration, 3),
            "files": self.file_infos(),
            "evt": evt_sum,
            "alarms": self.alarms if self.evt_logs else [],
            "decisions": {
                "counts": dec.get("counts", []) if dec else [],
                "waiting_ms": dec.get("waiting_ms", 0) if dec else 0,
                "changes": dec.get("changes", 0) if dec else 0,
            },
            "tasks": {"count": len(tk["tasks"]) if tk else 0},
            "sens": sens_sum,
            "rcd": {
                "files": len(self.rcd_entries),
                "records": sum(int(e.get("record_count") or 0) for e in self.rcd_entries),
                "alerts": sum(int(e.get("alerts_total") or len(e.get("alerts") or [])) for e in self.rcd_entries),
                "groups": len(self.rcd_groups()),
                "files_detail": [
                    {
                        "name": e["name"],
                        "start_ms": e.get("wall_start_ms"),
                        "end_ms": e.get("wall_end_ms"),
                        "record_count": e.get("record_count", 0),
                        "note": e.get("note") or "",
                        "error": e.get("error"),
                    }
                    for e in self.rcd_entries
                ],
            },
            "laser": self.laser_summary(),
            "stats": {
                "evt_events": evt_sum["total"] if evt_sum else 0,
                "evt_alarms": evt_sum["alarms"] if evt_sum else 0,
                "evt_alarm_groups": len(self.alarms) if self.evt_logs else 0,
                "decision_changes": dec.get("changes", 0) if dec else 0,
                "decision_waiting_ms": dec.get("waiting_ms", 0) if dec else 0,
                "tasks": len(tk["tasks"]) if tk else 0,
                "sens_frames": sens_sum["frames"] if sens_sum else 0,
                "sens_records": sens_sum["records"] if sens_sum else 0,
                "sens_max_cost_ms": sens_sum["cost"]["max"] if sens_sum else None,
                "sens_cost_avg_ms": sens_sum["cost"]["avg"] if sens_sum else None,
                "sens_obs_max": sens_sum["obstacles"]["max"] if sens_sum else None,
                "sens_nearest_mm": (sens_sum["distance"]["nearest"] or {}).get("mm") if sens_sum else None,
                "sens_error_count": sens_sum["error_count"] if sens_sum else 0,
                "sens_warning_count": sens_sum["warning_count"] if sens_sum else 0,
                "rcd_files": len(self.rcd_entries),
                "rcd_alerts": sum(int(e.get("alerts_total") or len(e.get("alerts") or [])) for e in self.rcd_entries),
                "rcd_groups": len(self.rcd_groups()),
                "laser_files": len(self.laser_entries),
                "laser_frames": sum(int(e.get("frames") or 0) for e in self.laser_entries),
                "dist_threshold_mm": threshold,
            },
            "lanes": self._lanes(threshold),
            "bins": self._bins(),
            "findings": self._findings(threshold),
            "parse_errors": self.parse_errors,
        }

    def evt_payload(
        self,
        *,
        kind: str | None = None,
        level: str | None = None,
        mcode: int | None = None,
        scode: int | None = None,
        keyword: str | None = None,
        start_ms: int | None = None,
        end_ms: int | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> dict[str, Any]:
        filtered = evt_log.filter_events(
            self.events,
            kind=kind,
            level=level,
            mcode=mcode,
            scode=scode,
            keyword=keyword,
            start_ms=start_ms,
            end_ms=end_ms,
        )
        total = len(filtered)
        page = []
        for e in filtered[offset:offset + limit]:
            item = dict(e)
            item["rel"] = round((e["wall_ms"] - (self.start_ms or e["wall_ms"])) / 1000.0, 3)
            page.append(item)
        return {
            "wall_start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration": round(self.duration, 3),
            "summary": self.evt_summary if self.evt_logs else None,
            "alarms": self.alarms if self.evt_logs else [],
            "decisions": self.decisions if self.evt_logs else None,
            "tasks": self.tasks if self.evt_logs else None,
            "events": page,
            "events_total": total,
            "offset": offset,
            "limit": limit,
            "trajectory": evt_log.trajectory_points(self.events, max_points=2000) if self.events else [],
            "files": [l.file_info() for l in self.evt_logs],
        }

    def sens_payload(self, threshold: float = DEFAULT_DIST_THRESHOLD, max_points: int = 3000) -> dict[str, Any]:
        if self.sens is None:
            return {
                "wall_start_ms": self.start_ms,
                "bundle_start_ms": self.start_ms,
                "duration": round(self.duration, 3),
                "empty": True,
                "summary": None,
                "series": None,
                "trajectory": None,
                "obstacles": None,
                "distance_records": [],
                "distance_alerts": [],
                "distance_alert_groups": [],
                "errors": [],
                "error_groups": [],
                "warning_groups": [],
                "error_segments": [],
                "warning_segments": [],
                "proc_segments": [],
                "topics": [],
                "files": [],
            }
        payload = self.sens.detail(threshold, max_points)
        payload["bundle_start_ms"] = self.start_ms
        payload["empty"] = False
        return payload


def _get_data(bid: str, *, refresh_meta: bool = False) -> BundleData:
    _ensure_migrated()
    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    sig = _file_signature(directory)
    weight = sum(int(item[2] or 0) for item in sig)
    with _lock:
        cached = _cache.get(bid)
        if cached and cached[0] == sig:
            _cache.move_to_end(bid)
            data = cached[1]
        else:
            data = BundleData(bid, directory)
            while _cache and (
                len(_cache) >= _MAX_CACHE
                or sum(_cache_sizes.values()) + weight > _MAX_CACHE_BYTES
            ):
                old_bid, _ = _cache.popitem(last=False)
                _cache_sizes.pop(old_bid, None)
            _cache[bid] = (sig, data)
            _cache_sizes[bid] = weight
    if refresh_meta or not (directory / "meta.json").exists():
        _store_meta(data)
    return data


def _store_meta(data: BundleData) -> dict[str, Any]:
    meta = _read_meta(data.dir)
    threshold = DEFAULT_DIST_THRESHOLD
    sens_sum = data.sens.summary(threshold) if data.sens else None
    evt_sum = data.evt_summary if data.evt_logs else None
    dec = data.decisions if data.evt_logs else None
    meta.update(
        {
            "id": data.id,
            "created_ms": meta.get("created_ms") or int(time.time() * 1000),
            "updated_ms": int(time.time() * 1000),
            "robot_id": data.robot_id(),
            "start_ms": data.start_ms,
            "end_ms": data.end_ms,
            "duration": round(data.duration, 3),
            "files": [
                {
                    "name": f["name"],
                    "rel_path": f.get("rel_path"),
                    "size": f.get("size", 0),
                    "type": f.get("type", "error"),
                    "session": f.get("session"),
                    "start_ms": f.get("start_ms"),
                    "end_ms": f.get("end_ms"),
                    "duration": f.get("duration"),
                    "event_count": f.get("event_count"),
                    "alarm_count": f.get("alarm_count"),
                    "frame_count": f.get("frame_count"),
                    "record_count": f.get("record_count"),
                    "alerts_total": f.get("alerts_total"),
                    "groups_total": f.get("groups_total"),
                    "frames": f.get("frames"),
                    "beams": f.get("beams"),
                    "fps": f.get("fps"),
                    "pose_valid": f.get("pose_valid"),
                    "note": f.get("note"),
                    "error": f.get("error"),
                }
                for f in data.file_infos()
            ],
            "stats": {
                "evt_events": evt_sum["total"] if evt_sum else 0,
                "evt_alarms": evt_sum["alarms"] if evt_sum else 0,
                "evt_alarm_groups": len(data.alarms) if data.evt_logs else 0,
                "decision_waiting_ms": dec.get("waiting_ms", 0) if dec else 0,
                "sens_frames": sens_sum["frames"] if sens_sum else 0,
                "sens_max_cost_ms": sens_sum["cost"]["max"] if sens_sum else None,
                "sens_nearest_mm": (sens_sum["distance"]["nearest"] or {}).get("mm") if sens_sum else None,
                "sens_error_count": sens_sum["error_count"] if sens_sum else 0,
                "rcd_files": len(data.rcd_entries),
                "rcd_alerts": sum(int(e.get("alerts_total") or len(e.get("alerts") or [])) for e in data.rcd_entries),
                "rcd_groups": len(data.rcd_groups()),
                "laser_files": len(data.laser_entries),
                "laser_frames": sum(int(e.get("frames") or 0) for e in data.laser_entries),
            },
        }
    )
    default_name = meta.get("name") or ""
    if not default_name.strip():
        rid = data.robot_id()
        when = datetime.fromtimestamp((data.start_ms or time.time() * 1000) / 1000.0, _CST)
        meta["name"] = f"{rid + ' · ' if rid else ''}{when.strftime('%Y-%m-%d %H:%M')} 诊断"
    _write_meta(data.dir, meta)
    return meta


def _meta_summary(bid: str, directory: Path) -> dict[str, Any] | None:
    meta = _read_meta(directory)
    if meta and meta.get("files") is not None:
        meta["id"] = bid
        meta["file_count"] = len(meta.get("files") or [])
        meta["total_size"] = sum(int(f.get("size") or 0) for f in meta.get("files") or [])
        types = [f.get("type") for f in meta.get("files") or []]
        meta["evt_files"] = types.count("evt")
        meta["sens_files"] = types.count("sens")
        meta["rcd_files"] = types.count("rcd")
        meta["laser_files"] = types.count("laser")
        return meta
    return None


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _place_in_library(tmp: Path, kind: str, original: str, size: int, digest: str) -> tuple[str | None, str | None]:
    """把日志放入对应类型的可见日志目录，文件名保持不变；同内容已存在则复用。"""
    directory = LIB_DIRS.get(kind)
    if directory is None:
        return None, f"不支持的日志类型：{kind}"
    if kind == "rcd":
        try:
            from backend.api import rcd_log as rcd_api

            match = rcd_api.find_rcd_library_file(name=original, digest=digest, size=size)
            if match is None:
                match = rcd_api.find_rcd_library_file(digest=digest, size=size)
            if match is not None:
                tmp.unlink(missing_ok=True)
                return _relative_project_path(match), None
        except Exception:
            pass
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / original
    if dest.exists():
        tmp.unlink(missing_ok=True)
        try:
            same = dest.stat().st_size == size and _hash_file(dest) == digest
        except OSError:
            same = False
        if same:
            return f"{directory.name}/{original}", None
        return None, f"{directory.name}/{original} 已存在同名但内容不同的文件"
    try:
        tmp.replace(dest)
    except OSError:
        shutil.move(str(tmp), str(dest))
    return f"{directory.name}/{original}", None


def _relative_project_path(path: Path) -> str:
    path = Path(path)
    try:
        return path.resolve().relative_to(PROJECT_DIR.resolve()).as_posix()
    except ValueError:
        return path.name


def _same_file_content(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return _hash_file(a) == _hash_file(b)
    except OSError:
        return False


def _migrate_all_bundles() -> None:
    """把旧版 _store 哈希文件 / 直接放在诊断包内的文件迁到文件管理可见目录，保留原文件名。"""
    if not DATA_DIR.is_dir():
        return
    for d in list(DATA_DIR.iterdir()):
        if not d.is_dir() or not BUNDLE_ID_RE.fullmatch(d.name):
            continue
        meta = _read_meta(d)
        if not meta:
            continue
        idx = meta.get("index")
        changed = False
        if isinstance(idx, list):
            for e in idx:
                if not isinstance(e, dict):
                    continue
                store = str(e.get("store") or "")
                if not store:
                    continue
                current = PROJECT_DIR / store
                if current.is_file():
                    continue
                if store.startswith("rcd/"):
                    try:
                        from backend.api import rcd_log as rcd_api

                        fname = store.split("/", 1)[1]
                        match = rcd_api.find_rcd_library_file(name=e.get("name") or fname)
                        if match is None:
                            match = rcd_api.find_rcd_library_file(name=rcd_api._display_name(fname))
                        if match is not None:
                            e["store"] = _relative_project_path(match)
                            if not e.get("sha256"):
                                e["sha256"] = _hash_file(match)
                            changed = True
                            continue
                    except Exception:
                        pass
                legacy = _LEGACY_STORE_DIR / store
                if not legacy.is_file():
                    continue
                kind = str(e.get("type") or "")
                name = str(e.get("name") or legacy.name)
                lib_dir = LIB_DIRS.get(kind)
                if lib_dir is None:
                    continue
                lib_dir.mkdir(parents=True, exist_ok=True)
                dest = lib_dir / name
                try:
                    if not dest.exists():
                        shutil.move(str(legacy), str(dest))
                    elif _same_file_content(legacy, dest):
                        legacy.unlink(missing_ok=True)
                    else:
                        continue
                    e["store"] = f"{lib_dir.name}/{name}"
                    if not e.get("sha256"):
                        e["sha256"] = _hash_file(dest)
                    changed = True
                except OSError:
                    continue
            if changed:
                meta.pop("_sig", None)
                _write_meta(d, meta)
        else:
            files = [
                f
                for f in sorted(d.iterdir())
                if f.is_file() and f.name != "meta.json" and not f.name.endswith(".part")
            ]
            if not files:
                continue
            index: list[dict[str, Any]] = []
            for f in files:
                try:
                    kind = _classify_file(f)
                    size = f.stat().st_size
                    sha = _hash_file(f)
                except Exception:
                    kind = None
                    size = f.stat().st_size if f.exists() else 0
                    sha = ""
                store_rel = ""
                if kind in ACCEPTED_TYPES:
                    lib_dir = LIB_DIRS[kind]
                    if kind == "rcd":
                        try:
                            from backend.api import rcd_log as rcd_api

                            match = rcd_api.find_rcd_library_file(
                                name=f.name, digest=sha or None, size=size
                            )
                            if match is None and sha:
                                match = rcd_api.find_rcd_library_file(digest=sha, size=size)
                            if match is not None:
                                f.unlink(missing_ok=True)
                                store_rel = _relative_project_path(match)
                        except Exception:
                            store_rel = ""
                    if not store_rel:
                        lib_dir.mkdir(parents=True, exist_ok=True)
                        dest = lib_dir / f.name
                        try:
                            if not dest.exists():
                                shutil.move(str(f), str(dest))
                                store_rel = f"{lib_dir.name}/{f.name}"
                            elif _same_file_content(f, dest):
                                f.unlink(missing_ok=True)
                                store_rel = f"{lib_dir.name}/{f.name}"
                        except OSError:
                            store_rel = ""
                index.append(
                    {
                        "name": f.name,
                        "rel_path": f.name,
                        "type": kind,
                        "size": size,
                        "sha256": sha,
                        "store": store_rel,
                        "added_ms": int(time.time() * 1000),
                    }
                )
            meta["index"] = index
            meta.pop("_sig", None)
            _write_meta(d, meta)
    try:
        if _LEGACY_STORE_DIR.is_dir() and not any(_LEGACY_STORE_DIR.iterdir()):
            _LEGACY_STORE_DIR.rmdir()
    except OSError:
        pass


def _sanitize_rel_path(raw: str | None) -> str:
    text = str(raw or "").replace("\\", "/").strip()
    parts = [p for p in text.split("/") if p not in ("", ".", "..")]
    if not parts:
        return ""
    return "/".join(_safe_filename(p) for p in parts)


def _dir_top_name(rel_paths: list[str]) -> str | None:
    for rp in rel_paths:
        if rp and "/" in rp:
            return rp.split("/", 1)[0]
    return None


INDEX_FIELDS = ("name", "rel_path", "type", "size", "sha256", "store", "added_ms")


def _index_with_hashes(directory: Path) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    """返回可写回的索引条目、已有文件名集合、已有内容摘要集合。"""
    idx: list[dict[str, Any]] = []
    names: set[str] = set()
    hashes: set[str] = set()
    for e in _bundle_entries(directory):
        item = {k: e.get(k) for k in INDEX_FIELDS}
        if not item.get("sha256") and e.get("_path") and Path(e["_path"]).is_file():
            try:
                item["sha256"] = _hash_file(Path(e["_path"]))
            except OSError:
                item["sha256"] = ""
        if item.get("sha256"):
            hashes.add(str(item["sha256"]))
        name = str(item.get("name") or "")
        if name:
            names.add(name)
            idx.append(item)
    return idx, names, hashes




def library_files_payload() -> dict[str, Any]:
    """列出各日志目录中已有的文件，供「从现有文件创建诊断包」选择。"""
    _ensure_migrated()
    from backend.api import rcd_log as rcd_api

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()

    def add(path: Path, kind: str, display: str | None = None) -> None:
        try:
            if not path.is_file() or path.name.endswith(".part"):
                return
            st = path.stat()
        except OSError:
            return
        name = display or path.name
        marker = (name, st.st_size)
        if marker in seen:
            return
        seen.add(marker)
        out.append(
            {
                "key": _relative_project_path(path),
                "store": _relative_project_path(path),
                "type": kind,
                "name": name,
                "size": st.st_size,
                "mtime": int(st.st_mtime * 1000),
            }
        )

    for kind in ("evt", "sens"):
        directory = LIB_DIRS[kind]
        if directory.is_dir():
            for f in sorted(directory.iterdir(), key=lambda p: p.name):
                add(f, kind)
    rcd_dir = LIB_DIRS["rcd"]
    if rcd_dir.is_dir():
        for _fid, disp, f in rcd_api._iter_library_files():
            add(f, "rcd", disp)
    lidar_dir = LIB_DIRS["laser"]
    if lidar_dir.is_dir():
        for f in sorted(lidar_dir.iterdir(), key=lambda p: p.name):
            add(f, "laser")
    hk_laser_dir = PROJECT_DIR / "hk_laser"
    if hk_laser_dir.is_dir():
        for f in sorted(hk_laser_dir.iterdir(), key=lambda p: p.name):
            if not f.is_file() or f.name.endswith(".part"):
                continue
            display = f.name
            if "__" in f.name:
                prefix, _, rest = f.name.partition("__")
                if re.fullmatch(r"[0-9a-f]{12}", prefix):
                    display = rest
            add(f, "laser", display)
    type_order = {"evt": 0, "sens": 1, "rcd": 2, "laser": 3}
    out.sort(key=lambda item: (type_order.get(item["type"], 9), item["name"].lower()))
    counts = {k: sum(1 for x in out if x["type"] == k) for k in ("evt", "sens", "rcd", "laser")}
    return {"files": out, "counts": counts}


_migrated = False


def _ensure_migrated() -> None:
    global _migrated
    if _migrated:
        return
    with _lock:
        if _migrated:
            return
        try:
            _migrate_all_bundles()
        finally:
            _migrated = True


@evt_sens_router.get("/library-files")
def library_files():
    return library_files_payload()


@evt_sens_router.post("/bundles/from-existing")
def create_bundle_from_existing(payload: dict = Body(...)):
    """用各日志目录中已有的日志文件创建诊断包（或追加到现有诊断包），只记录索引。"""
    _ensure_migrated()
    from backend.api import rcd_log as rcd_api

    stores = payload.get("files") or []
    if not isinstance(stores, list) or not stores:
        raise HTTPException(status_code=400, detail="请选择要加入诊断包的现有日志文件")
    name = str(payload.get("name") or "").strip()
    bundle_id = payload.get("bundle_id")
    if bundle_id:
        directory = _bundle_dir(str(bundle_id))
        if not directory.is_dir():
            raise HTTPException(status_code=404, detail="诊断包不存在")
        index, names, hashes = _index_with_hashes(directory)
        is_new = False
        bundle_id = str(bundle_id)
    else:
        bundle_id = uuid.uuid4().hex[:12]
        directory = DATA_DIR / bundle_id
        directory.mkdir(parents=True, exist_ok=True)
        index, names, hashes = [], set(), set()
        is_new = True

    base = PROJECT_DIR.resolve()
    kind_by_dir = {"evt": "evt", "sens": "sens", "rcd_log": "rcd", "lidar": "laser", "hk_laser": "laser"}
    accepted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for raw in stores:
        store = _sanitize_rel_path(str(raw or ""))
        if not store:
            skipped.append({"store": raw, "reason": "非法文件路径"})
            continue
        try:
            path = (PROJECT_DIR / store).resolve()
            path.relative_to(base)
        except Exception:
            skipped.append({"store": store, "reason": "文件路径不在项目数据目录内"})
            continue
        if not path.is_file():
            skipped.append({"store": store, "reason": "文件不存在"})
            continue
        top = store.split("/", 1)[0] if "/" in store else ""
        kind = kind_by_dir.get(top)
        if kind is None:
            skipped.append({"store": store, "reason": "不在可选的日志目录中"})
            continue
        display = path.name
        if kind == "rcd":
            display = rcd_api._display_name(path.name)
        elif top == "hk_laser" and "__" in path.name:
            prefix, _, rest = path.name.partition("__")
            if re.fullmatch(r"[0-9a-f]{12}", prefix):
                display = rest
        if display in names:
            skipped.append({"store": store, "name": display, "reason": "诊断包中已有同名文件"})
            continue
        try:
            sha = _hash_file(path)
            size = path.stat().st_size
        except OSError as e:
            skipped.append({"store": store, "name": display, "reason": f"读取失败：{e}"})
            continue
        if sha in hashes:
            skipped.append({"store": store, "name": display, "reason": "内容已存在于诊断包中"})
            continue
        item = {
            "name": display,
            "rel_path": display,
            "type": kind,
            "size": size,
            "sha256": sha,
            "store": _relative_project_path(path),
            "added_ms": int(time.time() * 1000),
        }
        index.append(item)
        names.add(display)
        hashes.add(sha)
        accepted.append({"name": display, "size": size, "type": kind})

    if not accepted:
        if is_new:
            shutil.rmtree(directory, ignore_errors=True)
        detail = "没有新增文件"
        if skipped:
            detail += f"：{skipped[0]['reason']}"
        raise HTTPException(status_code=400, detail=detail)

    with _lock:
        meta = {} if is_new else _read_meta(directory)
        meta["index"] = index
        if is_new:
            meta["created_ms"] = int(time.time() * 1000)
            if name:
                meta["name"] = name[:80]
        elif name:
            meta["name"] = name[:80]
        _write_meta(directory, meta)
        _cache_drop(bundle_id)
        data = _get_data(bundle_id, refresh_meta=False)
        meta = _store_meta(data)
        meta["_sig"] = [list(x) for x in _file_signature(directory)]
        _write_meta(directory, meta)
    return {
        "id": bundle_id,
        "accepted": accepted,
        "skipped": skipped,
        "bundle": _meta_summary(bundle_id, directory),
    }


@evt_sens_router.get("/bundles")
def list_bundles():
    _ensure_migrated()
    items: list[dict[str, Any]] = []
    for d in DATA_DIR.iterdir():
        if not d.is_dir() or not BUNDLE_ID_RE.fullmatch(d.name):
            continue
        sig = _file_signature(d)
        meta = _read_meta(d)
        if not meta or meta.get("_sig") != [list(x) for x in sig]:
            try:
                data = _get_data(d.name, refresh_meta=True)
                meta = _read_meta(d)
                meta["_sig"] = [list(x) for x in sig]
                _write_meta(d, meta)
            except Exception:
                meta = meta or {"id": d.name, "name": d.name, "files": []}
        summary = _meta_summary(d.name, d) or {"id": d.name, "name": d.name, "files": []}
        summary.pop("_sig", None)
        items.append(summary)
    items.sort(key=lambda m: m.get("updated_ms") or m.get("created_ms") or 0, reverse=True)
    return {"bundles": items}


async def _handle_upload(
    files: list[UploadFile],
    name: str | None,
    bundle_id: str | None,
    paths: str | None = None,
) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="请选择要上传的日志目录或文件")
    rel_paths: list[str] = []
    if paths:
        try:
            parsed = json.loads(paths)
        except Exception:
            parsed = [ln for ln in str(paths).splitlines()]
        if isinstance(parsed, list):
            rel_paths = [_sanitize_rel_path(x) for x in parsed]
        elif isinstance(parsed, str):
            rel_paths = [_sanitize_rel_path(parsed)]
    if len(rel_paths) != len(files):
        rel_paths = [_sanitize_rel_path(getattr(uf, "filename", None)) for uf in files]
    if bundle_id:
        directory = _bundle_dir(bundle_id)
        if not directory.is_dir():
            raise HTTPException(status_code=404, detail="诊断包不存在")
        is_new = False
    else:
        bundle_id = uuid.uuid4().hex[:12]
        directory = DATA_DIR / bundle_id
        directory.mkdir(parents=True, exist_ok=True)
        is_new = True

    if is_new:
        index: list[dict[str, Any]] = []
        existing_names: set[str] = set()
        existing_hashes: set[str] = set()
    else:
        index, existing_names, existing_hashes = _index_with_hashes(directory)
    accepted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    try:
        for i, uf in enumerate(files):
            rel = rel_paths[i] if i < len(rel_paths) else ""
            original = _safe_filename(uf.filename or (Path(rel).name if rel else "log.hiklog"))
            if rel:
                parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
                rel = f"{parent}/{original}" if parent else original
            else:
                rel = original
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            tmp = TMP_DIR / f".{uuid.uuid4().hex[:8]}.part"
            size = 0
            digest = hashlib.sha256()
            try:
                with open(tmp, "wb") as out:
                    while True:
                        chunk = await uf.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                if size == 0:
                    skipped.append({"name": original, "rel_path": rel, "reason": "文件为空"})
                    tmp.unlink(missing_ok=True)
                    continue
                kind = _classify_file(tmp)
                if kind not in ACCEPTED_TYPES:
                    skipped.append(
                        {"name": original, "rel_path": rel, "reason": "不是 EVT / SENS / RCD / 激光日志"}
                    )
                    tmp.unlink(missing_ok=True)
                    continue
                sha = digest.hexdigest()
                if sha in existing_hashes:
                    skipped.append({"name": original, "rel_path": rel, "reason": "内容已存在于诊断包中"})
                    tmp.unlink(missing_ok=True)
                    continue
                if original in existing_names:
                    skipped.append({"name": original, "rel_path": rel, "reason": "诊断包中已有同名文件"})
                    tmp.unlink(missing_ok=True)
                    continue
                store_rel, lib_err = _place_in_library(tmp, kind, original, size, sha)
                if lib_err:
                    skipped.append({"name": original, "rel_path": rel, "reason": lib_err})
                    continue
                existing_names.add(original)
                existing_hashes.add(sha)
                item = {
                    "name": original,
                    "rel_path": rel or original,
                    "type": kind,
                    "size": size,
                    "sha256": sha,
                    "store": store_rel,
                    "added_ms": int(time.time() * 1000),
                }
                index.append(item)
                accepted.append(
                    {"name": original, "rel_path": item["rel_path"], "size": size, "type": kind}
                )
            except Exception as e:
                tmp.unlink(missing_ok=True)
                skipped.append({"name": original, "rel_path": rel, "reason": f"保存失败：{e}"})
            finally:
                await uf.close()
    except Exception:
        if is_new and not accepted:
            shutil.rmtree(directory, ignore_errors=True)
        raise
    try:
        if TMP_DIR.is_dir() and not any(TMP_DIR.iterdir()):
            TMP_DIR.rmdir()
    except OSError:
        pass

    if not accepted:
        if is_new:
            shutil.rmtree(directory, ignore_errors=True)
        detail = "未识别到可用的 EVT / SENS / RCD / 激光日志"
        if skipped:
            detail += f"：{skipped[0]['reason']}"
        raise HTTPException(status_code=400, detail=detail)

    top = _dir_top_name([a.get("rel_path") or "" for a in accepted]) or _dir_top_name(rel_paths)
    with _lock:
        meta = {} if is_new else _read_meta(directory)
        meta["index"] = index
        if is_new:
            meta["created_ms"] = int(time.time() * 1000)
            if top:
                meta["source_dir"] = top
            if name and name.strip():
                meta["name"] = name.strip()[:80]
            elif top:
                meta["name"] = f"{top} 联合诊断"
        elif name and name.strip():
            meta["name"] = name.strip()[:80]
        _write_meta(directory, meta)
        _cache_drop(bundle_id)
        data = _get_data(bundle_id, refresh_meta=False)
        meta = _store_meta(data)
        meta["_sig"] = [list(x) for x in _file_signature(directory)]
        _write_meta(directory, meta)
    return {
        "id": bundle_id,
        "accepted": accepted,
        "skipped": skipped[:200],
        "skipped_total": len(skipped),
        "bundle": _meta_summary(bundle_id, directory),
    }


@evt_sens_router.post("/bundles")
async def create_bundle(
    files: list[UploadFile] = File(...),
    name: str | None = Form(None),
    bundle_id: str | None = Form(None),
    paths: str | None = Form(None),
):
    return await _handle_upload(files, name, bundle_id, paths)


@evt_sens_router.post("/bundles/{bid}/files")
async def append_bundle_files(
    bid: str,
    files: list[UploadFile] = File(...),
    name: str | None = Form(None),
    paths: str | None = Form(None),
):
    return await _handle_upload(files, name, bid, paths)


@evt_sens_router.delete("/bundles/{bid}")
def delete_bundle(bid: str):
    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    with _lock:
        _cache_drop(bid)
        for f in directory.iterdir():
            if f.is_file():
                f.unlink(missing_ok=True)
        try:
            directory.rmdir()
        except OSError:
            pass
    return {"deleted": True, "id": bid}


@evt_sens_router.delete("/bundles/{bid}/files/{filename}")
def delete_bundle_file(bid: str, filename: str):
    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    if not filename or filename in (".", "..") or Path(filename).name != filename or filename == "meta.json":
        raise HTTPException(status_code=400, detail="非法文件名")
    target = _target_entry(directory, filename)
    if target is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    meta = _read_meta(directory)
    idx = meta.get("index")
    if isinstance(idx, list):
        remaining_idx = [
            e for e in idx if not (isinstance(e, dict) and str(e.get("name")) == filename)
        ]
        meta["index"] = remaining_idx
        _write_meta(directory, meta)
        remaining = remaining_idx
    else:
        path = target.get("_path")
        if path is not None and Path(path).is_file() and Path(path).parent == directory:
            Path(path).unlink(missing_ok=True)
        remaining = _bundle_entries(directory)
    with _lock:
        _cache_drop(bid)
        if not remaining:
            for f in directory.iterdir():
                if f.is_file():
                    f.unlink(missing_ok=True)
            try:
                directory.rmdir()
            except OSError:
                pass
            return {"deleted": True, "bundle_deleted": True, "id": bid}
        data = _get_data(bid, refresh_meta=False)
        meta = _store_meta(data)
        meta["_sig"] = [list(x) for x in _file_signature(directory)]
        _write_meta(directory, meta)
    return {"deleted": True, "bundle_deleted": False, "id": bid, "bundle": _meta_summary(bid, directory)}


@evt_sens_router.get("/bundles/{bid}/files/{filename}/download")
def download_bundle_file(bid: str, filename: str):
    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    target = _target_entry(directory, filename)
    if target is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    path = Path(target["_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path, filename=filename, media_type="application/octet-stream")


@evt_sens_router.post("/bundles/{bid}/rename")
def rename_bundle(bid: str, payload: dict = Body(...)):
    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    meta = _read_meta(directory)
    meta["name"] = name[:80]
    _write_meta(directory, meta)
    return {"id": bid, "name": meta["name"]}


@evt_sens_router.post("/bundles/{bid}/attach-rcd")
def attach_rcd_files(bid: str, payload: dict = Body(...)):
    """把统一 RCD 文件库中已有的 RCD 日志关联进诊断包索引。"""
    from backend.api.rcd_log import find_rcd_file

    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    ids = payload.get("ids") or []
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="请选择要关联的 RCD 日志")
    with _lock:
        index, names, hashes = _index_with_hashes(directory)
        added: list[str] = []
        skipped: list[dict[str, Any]] = []
        for fid in ids:
            path = find_rcd_file(str(fid))
            if path is None:
                skipped.append({"id": fid, "reason": "文件不存在"})
                continue
            try:
                sha = _hash_file(path)
                if sha in hashes:
                    skipped.append({"id": fid, "name": path.name, "reason": "诊断包中已存在相同文件"})
                    continue
                source_name = path.name.split("__", 1)[1] if "__" in path.name else path.name
                source_name = _safe_filename(source_name)
                if source_name in names:
                    skipped.append({"id": fid, "name": source_name, "reason": "诊断包中已有同名文件"})
                    continue
                store_rel = _relative_project_path(path)
                names.add(source_name)
                hashes.add(sha)
                index.append(
                    {
                        "name": source_name,
                        "rel_path": source_name,
                        "type": "rcd",
                        "size": path.stat().st_size,
                        "sha256": sha,
                        "store": store_rel,
                        "added_ms": int(time.time() * 1000),
                    }
                )
                added.append(source_name)
            except Exception as e:
                skipped.append({"id": fid, "name": path.name, "reason": str(e)})
        if not added:
            raise HTTPException(
                status_code=400,
                detail="没有新增 RCD 日志" + (f"：{skipped[0]['reason']}" if skipped else ""),
            )
        meta = _read_meta(directory)
        meta["index"] = index
        _write_meta(directory, meta)
        _cache_drop(bid)
        data = _get_data(bid, refresh_meta=False)
        meta = _store_meta(data)
        meta["_sig"] = [list(x) for x in _file_signature(directory)]
        _write_meta(directory, meta)
    return {"added": added, "skipped": skipped, "bundle": _meta_summary(bid, directory)}


@evt_sens_router.post("/bundles/{bid}/attach-laser")
def attach_laser_files(bid: str, payload: dict = Body(...)):
    """把激光日志库中已有的激光日志关联进诊断包索引。"""
    from backend.api import hk_map

    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    ids = payload.get("ids") or []
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="请选择要关联的激光日志")
    with _lock:
        index, names, hashes = _index_with_hashes(directory)
        added: list[str] = []
        skipped: list[dict[str, Any]] = []
        for fid in ids:
            path = hk_map._find_laser_file(str(fid))
            if path is None or not path.is_file():
                skipped.append({"id": fid, "reason": "文件不存在"})
                continue
            try:
                sha = _hash_file(path)
                if sha in hashes:
                    skipped.append({"id": fid, "name": path.name, "reason": "诊断包中已存在相同文件"})
                    continue
                source_name = path.name.split("__", 1)[1] if "__" in path.name else path.name
                source_name = _safe_filename(source_name)
                if _classify_file(path) != "laser":
                    skipped.append({"id": fid, "name": source_name, "reason": "不是激光日志"})
                    continue
                if source_name in names:
                    skipped.append({"id": fid, "name": source_name, "reason": "诊断包中已有同名文件"})
                    continue
                store_rel = _relative_project_path(path)
                names.add(source_name)
                hashes.add(sha)
                index.append(
                    {
                        "name": source_name,
                        "rel_path": source_name,
                        "type": "laser",
                        "size": path.stat().st_size,
                        "sha256": sha,
                        "store": store_rel,
                        "added_ms": int(time.time() * 1000),
                    }
                )
                added.append(source_name)
            except Exception as e:
                skipped.append({"id": fid, "name": path.name, "reason": str(e)})
        if not added:
            raise HTTPException(
                status_code=400,
                detail="没有新增激光日志" + (f"：{skipped[0]['reason']}" if skipped else ""),
            )
        meta = _read_meta(directory)
        meta["index"] = index
        _write_meta(directory, meta)
        _cache_drop(bid)
        data = _get_data(bid, refresh_meta=False)
        meta = _store_meta(data)
        meta["_sig"] = [list(x) for x in _file_signature(directory)]
        _write_meta(directory, meta)
    return {"added": added, "skipped": skipped, "bundle": _meta_summary(bid, directory)}


@evt_sens_router.post("/bundles/{bid}/rcd-open")
def open_rcd_in_library(bid: str, payload: dict = Body(...)):
    """把诊断包内的 RCD 日志导入统一 RCD 文件库，返回可交给 RCD 查看器的 file id。"""
    from backend.api.rcd_log import import_rcd_path

    directory = _bundle_dir(bid)
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="诊断包不存在")
    filename = str(payload.get("filename") or "")
    target = _target_entry(directory, filename)
    if target is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    path = Path(target["_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    try:
        if _classify_file(path) != "rcd":
            raise HTTPException(status_code=400, detail="该文件不是 RCD 日志")
        from backend.api import rcd_log as rcd_api

        resolved = path.resolve()
        # 文件已经位于统一 RCD 文件库目录时，直接复用统一列表里的 id
        if resolved.parent == rcd_api.DATA_DIR.resolve():
            size = path.stat().st_size
            display = rcd_api._display_name(path.name)
            for item in rcd_api.rcd_files().get("files") or []:
                if item.get("name") == display and item.get("size") == size:
                    return {
                        "id": item["id"],
                        "name": item["name"],
                        "size": size,
                        "duplicated": True,
                    }
            if "__" in path.name:
                fid, _, disp = path.name.partition("__")
                if rcd_api._ID_RE.fullmatch(fid):
                    return {"id": fid, "name": disp, "size": size, "duplicated": True}
            return {
                "id": rcd_api._download_id(path.name),
                "name": display,
                "size": size,
                "duplicated": True,
            }
        return import_rcd_path(path, name=filename)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"导入 RCD 文件失败：{e}")


@evt_sens_router.get("/bundles/{bid}/replay")
def bundle_replay(
    bid: str,
    dist_threshold: float = Query(DEFAULT_DIST_THRESHOLD, ge=100, le=9000),
):
    data = _get_data(bid)
    return data.replay_payload(dist_threshold)


@evt_sens_router.get("/bundles/{bid}/replay/obstacles")
def bundle_replay_obstacles(
    bid: str,
    start_ms: float | None = Query(None),
    end_ms: float | None = Query(None),
    max_points: int = Query(6000, ge=100, le=60000),
):
    data = _get_data(bid)
    s = data.start_ms if data.start_ms is not None else 0.0
    e = data.end_ms if data.end_ms is not None else s
    w0 = s if start_ms is None else start_ms
    w1 = e if end_ms is None else end_ms
    return data.obstacle_slice(w0, w1, max_points)


@evt_sens_router.get("/bundles/{bid}/laser/{filename}/data")
def bundle_laser_data(bid: str, filename: str):
    data = _get_data(bid)
    return Response(content=data.laser_blob(filename), media_type="application/octet-stream")


@evt_sens_router.get("/bundles/{bid}/rcd")
def bundle_rcd(bid: str):
    data = _get_data(bid)
    return data.rcd_payload()


@evt_sens_router.get("/bundles/{bid}/correlate")
def bundle_correlate(
    bid: str,
    wall_ms: float = Query(..., description="事件时间（epoch 毫秒）"),
    window_ms: int = Query(5000, ge=500, le=120000, description="前后关联窗口（毫秒）"),
    dist_threshold: float = Query(DEFAULT_DIST_THRESHOLD, ge=100, le=9000),
):
    data = _get_data(bid)
    return data.correlate(wall_ms, window_ms, dist_threshold)


@evt_sens_router.get("/bundles/{bid}/overview")
def bundle_overview(
    bid: str,
    dist_threshold: float = Query(DEFAULT_DIST_THRESHOLD, ge=100, le=9000, description="障碍距离告警阈值(mm)"),
):
    data = _get_data(bid)
    return data.overview(dist_threshold)


@evt_sens_router.get("/bundles/{bid}/evt")
def bundle_evt(
    bid: str,
    kind: str | None = Query(None, pattern="^(all|alarm|decision|task|sdk|alert)$"),
    level: str | None = Query(None, pattern="^(all|normal|alarm|error|alert)$"),
    mcode: int | None = Query(None),
    scode: int | None = Query(None),
    keyword: str | None = Query(None),
    start_ms: int | None = Query(None),
    end_ms: int | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
):
    data = _get_data(bid)
    return data.evt_payload(
        kind=kind,
        level=level,
        mcode=mcode,
        scode=scode,
        keyword=keyword,
        start_ms=start_ms,
        end_ms=end_ms,
        offset=offset,
        limit=limit,
    )


@evt_sens_router.get("/bundles/{bid}/sens")
def bundle_sens(
    bid: str,
    dist_threshold: float = Query(DEFAULT_DIST_THRESHOLD, ge=100, le=9000),
    max_points: int = Query(3000, ge=200, le=20000),
):
    data = _get_data(bid)
    return data.sens_payload(dist_threshold, max_points)