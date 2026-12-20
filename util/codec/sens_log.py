"""海康 SENS 感知库日志(.hiklog)解析。

SENS 日志记录感知库逐帧输入输出：``sens_outp`` 系列（错误码 / 告警码 /
处理耗时 / 处理状态）、``sens_outp_extra_info``（四向最近障碍距离）、
``outp_obs`` 与 ``outp_obs_num``（障碍物观测）、``tag_outp`` / ``tag_input``
（车体与货架位姿）、``pod``（货架/载具状态）等。

本模块将分散的多个 SENS 文件合并成一个可查询的感知会话：时间轴统一换算为
墙钟 epoch 毫秒（用文件内 ``date`` 与 ``time`` topic 对齐，精确到毫秒），
并提供耗时统计、障碍距离告警、轨迹与障碍点抽样、错误/告警码中文翻译。
"""

from __future__ import annotations

import datetime
import re
import statistics
import struct
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from util.codec import rcd_mapping
from util.codec.hiklog_core import ChunkStream, HiklogError, read_hiklog_intro

_CST = datetime.timezone(datetime.timedelta(hours=8))
_DATE_FMT = "%Y_%m_%d_%H_%M_%S"
_SESSION_FMT = "%Y_%m_%d_%H_%M_%S"
_SENTINEL_MM = 9999.0
_DIST_NAMES = {"left": "左侧", "top": "前方", "right": "右侧", "bottom": "后方"}


class SensLogError(ValueError):
    """不是可解析的 SENS 日志。"""


def _parse_epoch_ms(text: str, fmt: str) -> float | None:
    try:
        return datetime.datetime.strptime(text.strip(), fmt).replace(tzinfo=_CST).timestamp() * 1000.0
    except (ValueError, TypeError):
        return None


def detect_sens(path: str | Path) -> bool:
    try:
        with open(path, "rb") as fh:
            cs = ChunkStream(fh, allow_tail_truncation=True)
            _hdr, meta, schemas, _session = read_hiklog_intro(cs)
    except Exception:
        return False
    if meta.get("sens_info"):
        return True
    names = {s.name for s in schemas.values()}
    return bool(names & {"sens_outp", "sens_outp_extra_info", "outp_obs", "rbt_stat", "tag_outp"})


def _safe_sample(values: list[Any], limit: int = 8) -> list[Any]:
    out: list[Any] = []
    for v in values[:limit]:
        if isinstance(v, float):
            out.append(round(v, 4))
        elif isinstance(v, (int, str, bool)) or v is None:
            out.append(v)
        else:
            out.append(str(v))
    return out


class SensLog:
    def __init__(self, path: str | Path, name: str | None = None):
        self.path = Path(path)
        self.name = name or self.path.name
        self.file_size = self.path.stat().st_size if self.path.exists() else 0
        self.meta: dict[str, Any] = {}
        self.session = ""
        self.record_count = 0
        self.frame_count = 0
        self.truncated_tail = False
        self.stream_unused = 0
        self.t0: int | None = None
        self.t1: int | None = None
        self.wall_offset_ms = 0.0
        self.topics: dict[tuple[int, str], dict[str, Any]] = {}

        self.cost: list[tuple[int, int]] = []
        self.obs_counts: list[tuple[int, int]] = []
        self.distances: list[tuple[int, float, float, float, float, int, int]] = []
        self.errors: list[tuple[int, int]] = []
        self.warnings: list[tuple[int, int]] = []
        self.proc: list[tuple[int, int]] = []
        self.pod: list[tuple[int, int]] = []
        self.lift: list[tuple[int, int]] = []
        self.trajectory: list[tuple[int, int, int, int]] = []
        self.obstacle_points: list[list[float]] = []
        self.obstacle_by_time: dict[int, list[list[float]]] = {}
        self._obstacle_time_cap = 400000
        self._obstacle_time_points = 0
        self.obstacle_total = 0
        self.obstacle_types: Counter[str] = Counter()
        self.obstacle_sensor_types: Counter[str] = Counter()
        self.obstacle_grid: set[tuple[int, int]] = set()
        self._obstacle_cap = 1600
        self._load()

    def _load(self) -> None:
        try:
            fh = open(self.path, "rb")
        except OSError as e:
            raise SensLogError(f"读取文件失败：{e}")
        with fh:
            cs = ChunkStream(fh, allow_tail_truncation=True)
            try:
                _header, meta, schemas, session = read_hiklog_intro(cs)
            except HiklogError as e:
                raise SensLogError(f"不是有效的 SENS 日志：{e}")
            self.meta = meta
            self.session = session
            try:
                stream = cs.read_remaining()
            except Exception as e:
                raise SensLogError(f"读取 SENS 日志失败：{e}")
        self.truncated_tail = cs.truncated_tail

        offsets: list[float] = []
        last_time: int | None = None
        pos = 0
        n = len(stream)
        sample_done: set[int] = set()
        while pos + 4 <= n:
            if stream[pos:pos + 2] != b"\xa5\x5a":
                break
            sid = struct.unpack_from("<H", stream, pos + 2)[0]
            sch = schemas.get(sid)
            if sch is None or pos + 4 + sch.size > n:
                break
            payload = stream[pos + 4:pos + 4 + sch.size]
            pos += 4 + sch.size
            self.record_count += 1
            name = sch.name

            key = (sid, name)
            tinfo = self.topics.get(key)
            if tinfo is None:
                tinfo = {
                    "id": sid,
                    "id_hex": f"0x{sid:04x}",
                    "name": name,
                    "size": sch.size,
                    "fields": list(sch.fields),
                    "count": 0,
                    "sample": None,
                }
                self.topics[key] = tinfo
            tinfo["count"] += 1
            if sid not in sample_done:
                sample_done.add(sid)
                try:
                    vals = sch.decode(payload)
                    tinfo["sample"] = _safe_sample(vals, 10)
                except Exception:
                    tinfo["sample"] = None

            if name == "time" and len(payload) >= 8:
                last_time = struct.unpack_from("<Q", payload, 0)[0]
                if self.t0 is None:
                    self.t0 = last_time
                self.t1 = last_time
                self.frame_count += 1
                continue
            if name == "date":
                text = payload.split(b"\x00", 1)[0].decode("ascii", "replace")
                epoch = _parse_epoch_ms(text, _DATE_FMT)
                if epoch is not None and last_time is not None:
                    offsets.append(epoch - last_time)
                continue
            if last_time is None:
                continue
            t = last_time

            if name == "sens_outp":
                field = sch.fields[0] if sch.fields else ""
                if len(payload) < 4:
                    continue
                if field == "cost_ms":
                    self.cost.append((t, struct.unpack_from("<i", payload, 0)[0]))
                elif field == "mrasens_error":
                    self.errors.append((t, struct.unpack_from("<i", payload, 0)[0]))
                elif field == "mrasens_warning":
                    self.warnings.append((t, struct.unpack_from("<i", payload, 0)[0]))
                elif field == "proc_sta":
                    self.proc.append((t, struct.unpack_from("<i", payload, 0)[0]))
            elif name == "sens_outp_extra_info":
                try:
                    v = sch.decode(payload)
                except Exception:
                    continue
                if len(v) >= 6:
                    self.distances.append(
                        (t, float(v[0]), float(v[1]), float(v[2]), float(v[3]), int(v[4]), int(v[5]))
                    )
            elif name == "outp_obs_num" and len(payload) >= 4:
                self.obs_counts.append((t, struct.unpack_from("<i", payload, 0)[0]))
            elif name == "outp_obs":
                self.obstacle_total += 1
                try:
                    v = sch.decode(payload)
                except Exception:
                    continue
                if len(v) >= 26:
                    gx = (float(v[10]) + float(v[12]) + float(v[14]) + float(v[16])) / 4.0
                    gy = (float(v[11]) + float(v[13]) + float(v[15]) + float(v[17])) / 4.0
                    self.obstacle_types[str(v[3])] += 1
                    self.obstacle_sensor_types[str(v[1])] += 1
                    cell = (round(gx / 80.0), round(gy / 80.0))
                    if cell not in self.obstacle_grid and len(self.obstacle_points) < self._obstacle_cap:
                        self.obstacle_grid.add(cell)
                        self.obstacle_points.append([round(gx, 1), round(gy, 1)])
                    if self._obstacle_time_points < self._obstacle_time_cap:
                        bucket = self.obstacle_by_time.get(t)
                        if bucket is None:
                            bucket = []
                            self.obstacle_by_time[t] = bucket
                        kcell = (round(gx / 100.0), round(gy / 100.0))
                        if all(
                            (round(p[0] / 100.0), round(p[1] / 100.0)) != kcell
                            for p in bucket
                        ):
                            bucket.append([round(gx, 1), round(gy, 1)])
                            self._obstacle_time_points += 1
            elif name == "tag_outp":
                try:
                    v = sch.decode(payload)
                except Exception:
                    continue
                if len(v) >= 4:
                    self.trajectory.append((t, int(v[1]), int(v[2]), int(v[3])))
            elif name == "tag_input":
                try:
                    v = sch.decode(payload)
                except Exception:
                    continue
                if len(v) >= 12:
                    self.lift.append((t, int(v[11])))
            elif name == "pod" and len(payload) >= 1:
                self.pod.append((t, int(payload[0])))

        self.stream_unused = max(0, n - pos)
        if offsets:
            self.wall_offset_ms = float(round(statistics.median(offsets)))
        else:
            epoch = _parse_epoch_ms(self.session, _SESSION_FMT)
            if epoch is not None and self.t0 is not None:
                self.wall_offset_ms = epoch - self.t0
            else:
                try:
                    self.wall_offset_ms = self.path.stat().st_mtime * 1000.0 - (self.t0 or 0)
                except OSError:
                    self.wall_offset_ms = 0.0

    def wall_ms(self, t: int) -> float:
        return self.wall_offset_ms + t

    @property
    def wall_start_ms(self) -> float | None:
        return None if self.t0 is None else self.wall_ms(self.t0)

    @property
    def wall_end_ms(self) -> float | None:
        return None if self.t1 is None else self.wall_ms(self.t1)

    @property
    def duration(self) -> float:
        if self.t0 is None or self.t1 is None:
            return 0.0
        return max(0.0, (self.t1 - self.t0) / 1000.0)

    def file_info(self, start_ms: float | None = None, end_ms: float | None = None) -> dict[str, Any]:
        ws = self.wall_start_ms if start_ms is None else self.wall_ms(self.t0 or 0) - start_ms
        we = self.wall_end_ms if end_ms is None else self.wall_ms(self.t1 or 0) - end_ms
        costs = [v for _, v in self.cost]
        return {
            "name": self.name,
            "size": self.file_size,
            "type": "sens",
            "session": self.session,
            "record_count": self.record_count,
            "frame_count": self.frame_count,
            "cost_count": len(costs),
            "cost_max": max(costs) if costs else None,
            "start_ms": self.wall_start_ms,
            "end_ms": self.wall_end_ms,
            "rel_start": None if ws is None else round(ws, 3),
            "rel_end": None if we is None else round(we, 3),
            "duration": round(self.duration, 3),
            "truncated_tail": self.truncated_tail,
            "stream_unused": self.stream_unused,
        }


def _downsample(
    points: list[tuple[float, float]],
    max_points: int,
    mode: str = "avg",
) -> list[list[float]]:
    if not points:
        return []
    if len(points) <= max_points:
        return [[round(t, 3), round(v, 3)] for t, v in points]
    buckets: dict[int, list[tuple[float, float]]] = defaultdict(list)
    t0, t1 = points[0][0], points[-1][0]
    span = max(t1 - t0, 1e-6)
    for t, v in points:
        idx = min(max_points - 1, int((t - t0) / span * max_points))
        buckets[idx].append((t, v))
    out: list[list[float]] = []
    for idx in sorted(buckets):
        vals = buckets[idx]
        ts = [t for t, _ in vals]
        vs = [v for _, v in vals]
        if mode == "max":
            val = max(vs)
        elif mode == "min":
            val = min(vs)
        else:
            val = sum(vs) / len(vs)
        out.append([round((ts[0] + ts[-1]) / 2, 3), round(val, 3)])
    return out


def _path_length_m(points: list[tuple[int, int, int, int]]) -> float:
    total = 0.0
    prev = None
    for _t, x, y, _th in points:
        if prev is not None:
            total += ((x - prev[0]) ** 2 + (y - prev[1]) ** 2) ** 0.5
        prev = (x, y)
    return total / 1000.0


class SensBundle:
    """合并多个 SENS 文件，所有时间线统一为墙钟 epoch ms。"""

    def __init__(self, logs: list[SensLog]):
        self.logs = sorted(logs, key=lambda l: (l.wall_start_ms if l.wall_start_ms is not None else 0))
        self.start_ms = min((l.wall_start_ms for l in self.logs if l.wall_start_ms is not None), default=None)
        self.end_ms = max((l.wall_end_ms for l in self.logs if l.wall_end_ms is not None), default=None)

        def merge_dict(getter):
            d: dict[int, Any] = {}
            for log in self.logs:
                for item in getter(log):
                    d[int(log.wall_ms(item[0]))] = item[1:]
            return [((k, *v) if isinstance(v, tuple) else (k, v)) for k, v in sorted(d.items())]

        self.cost = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.cost)]
        self.obs_counts = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.obs_counts)]
        self.errors = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.errors)]
        self.warnings = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.warnings)]
        self.proc = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.proc)]
        self.pod = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.pod)]
        self.lift = [(row[0], int(row[1])) for row in merge_dict(lambda l: l.lift)]
        self.distances = [
            (row[0], *row[1:])
            for row in merge_dict(lambda l: l.distances)
        ]
        self.trajectory = [
            (row[0], int(row[1]), int(row[2]), int(row[3]))
            for row in merge_dict(lambda l: l.trajectory)
        ]

        self.obstacle_points: list[list[float]] = []
        self.obstacle_total = 0
        self.obstacle_types: Counter[str] = Counter()
        self.obstacle_sensor_types: Counter[str] = Counter()
        seen_cells: set[tuple[int, int]] = set()
        for log in self.logs:
            self.obstacle_total += log.obstacle_total
            self.obstacle_types.update(log.obstacle_types)
            self.obstacle_sensor_types.update(log.obstacle_sensor_types)
            for pt in log.obstacle_points:
                cell = (round(pt[0] / 80.0), round(pt[1] / 80.0))
                if cell in seen_cells:
                    continue
                seen_cells.add(cell)
                self.obstacle_points.append(pt)
                if len(self.obstacle_points) >= 1600:
                    break
            if len(self.obstacle_points) >= 1600:
                break

        self.obstacle_frames: list[tuple[int, list[list[float]]]] = []
        merged_obs: dict[int, list[list[float]]] = {}
        obs_seen: dict[int, set[tuple[int, int]]] = {}
        obs_time_total = 0
        for log in self.logs:
            for t_raw, pts in log.obstacle_by_time.items():
                if obs_time_total >= 500000:
                    break
                w = int(log.wall_ms(t_raw))
                bucket = merged_obs.get(w)
                if bucket is None:
                    bucket = []
                    merged_obs[w] = bucket
                    obs_seen[w] = set()
                cells = obs_seen[w]
                for pt in pts:
                    key = (round(pt[0] / 100.0), round(pt[1] / 100.0))
                    if key in cells:
                        continue
                    cells.add(key)
                    bucket.append(pt)
                    obs_time_total += 1
                    if obs_time_total >= 500000:
                        break
        self.obstacle_frames = [(t, merged_obs[t]) for t in sorted(merged_obs) if merged_obs[t]]
        self.obstacle_frame_total = sum(len(pts) for _t, pts in self.obstacle_frames)
        self._obstacle_times = [t for t, _pts in self.obstacle_frames]

        def norm_fields(fields: list[str]) -> tuple[str, ...]:
            return tuple(re.sub(r"\[\d+\]", "[*]", str(f)) for f in fields)

        merged_topics: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
        for log in self.logs:
            for info in log.topics.values():
                key = (info["name"], norm_fields(info["fields"]))
                cur = merged_topics.get(key)
                if cur is None:
                    cur = {
                        "id": info["id"],
                        "id_hex": info["id_hex"],
                        "name": info["name"],
                        "size": info["size"],
                        "fields": info["fields"],
                        "count": 0,
                        "variants": 0,
                        "sample": info["sample"],
                    }
                    merged_topics[key] = cur
                cur["count"] += info["count"]
                cur["variants"] += 1
                if cur["sample"] is None and info["sample"] is not None:
                    cur["sample"] = info["sample"]
        self.topics = sorted(merged_topics.values(), key=lambda t: -t["count"])
        self._cache: dict[str, Any] = {}

    @property
    def duration(self) -> float:
        if self.start_ms is None or self.end_ms is None:
            return 0.0
        return max(0.0, (self.end_ms - self.start_ms) / 1000.0)

    def rel(self, wall_ms: float) -> float:
        return round((wall_ms - (self.start_ms or wall_ms)) / 1000.0, 3)

    def _iter_points(self, pairs: list[tuple[int, int]], mode: str, max_points: int):
        pts = [(self.rel(t), float(v)) for t, v in pairs]
        return _downsample(pts, max_points, mode)

    def _distance_stats(self) -> dict[str, Any]:
        vals = {k: [] for k in ("left", "top", "right", "bottom")}
        under = 0
        fork = 0
        for _t, left, top, right, bottom, u, f in self.distances:
            for k, v in zip(("left", "top", "right", "bottom"), (left, top, right, bottom)):
                if v < _SENTINEL_MM:
                    vals[k].append(v)
            if u:
                under += 1
            if f:
                fork += 1
        per: dict[str, Any] = {}
        nearest: dict[str, Any] | None = None
        for k, arr in vals.items():
            if arr:
                mn = min(arr)
                per[k] = {
                    "name": _DIST_NAMES[k],
                    "count": len(arr),
                    "min_mm": round(mn, 1),
                    "avg_mm": round(sum(arr) / len(arr), 1),
                    "lt_500": sum(1 for v in arr if v < 500),
                    "lt_1000": sum(1 for v in arr if v < 1000),
                    "lt_2000": sum(1 for v in arr if v < 2000),
                    "_min": mn,
                }
                if nearest is None or mn < nearest["mm"]:
                    nearest = {"direction": k, "name": _DIST_NAMES[k], "mm": round(mn, 1), "_raw": mn}
            else:
                per[k] = {
                    "name": _DIST_NAMES[k],
                    "count": 0,
                    "min_mm": None,
                    "avg_mm": None,
                    "lt_500": 0,
                    "lt_1000": 0,
                    "lt_2000": 0,
                }
        if nearest:
            # 找到最近距离出现的时刻
            target = nearest.pop("_raw")
            for t, left, top, right, bottom, _u, _f in self.distances:
                if min(left, top, right, bottom) == target or any(
                    abs(v - target) < 0.01 for v in (left, top, right, bottom)
                ):
                    nearest["wall_ms"] = int(t)
                    nearest["rel"] = self.rel(t)
                    break
        return {
            "nearest": nearest,
            "directions": per,
            "underfork_count": under,
            "forktop_count": fork,
            "records": len(self.distances),
        }

    def _cost_stats(self) -> dict[str, Any]:
        vals = sorted(v for _, v in self.cost)
        if not vals:
            return {"count": 0, "avg": None, "p50": None, "p95": None, "p99": None, "max": None, "slow_count": 0}
        n = len(vals)
        max_v = vals[-1]
        max_t = next((t for t, v in self.cost if v == max_v), None)
        return {
            "count": n,
            "min": vals[0],
            "avg": round(sum(vals) / n, 2),
            "p50": round(float(statistics.median(vals)), 2),
            "p95": vals[min(n - 1, int(n * 0.95))],
            "p99": vals[min(n - 1, int(n * 0.99))],
            "max": max_v,
            "slow_count": sum(1 for v in vals if v >= 10),
            "max_wall_ms": max_t,
            "max_rel": None if max_t is None else self.rel(max_t),
        }

    def _obs_stats(self) -> dict[str, Any]:
        counts = [v for _, v in self.obs_counts]
        if not counts:
            return {"frames": 0, "max": None, "avg": None, "max_wall_ms": None}
        max_v = max(counts)
        max_t = next((t for t, v in self.obs_counts if v == max_v), None)
        return {
            "frames": len(counts),
            "max": max_v,
            "avg": round(sum(counts) / len(counts), 1),
            "max_wall_ms": max_t,
            "max_rel": None if max_t is None else self.rel(max_t),
            "total_observations": self.obstacle_total,
            "sample_points": len(self.obstacle_points),
        }

    def error_groups(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for kind, records, level in (
            ("error", self.errors, "error"),
            ("warning", self.warnings, "alarm"),
        ):
            by_val: dict[int, list[int]] = defaultdict(list)
            for t, v in records:
                if v:
                    by_val[v].append(t)
            for v, ts in sorted(by_val.items()):
                entry = rcd_mapping.lookup_perception_code(v)
                out.append(
                    {
                        "kind": kind,
                        "title": "感知错误码" if kind == "error" else "感知告警码",
                        "value": v,
                        "name": (entry or {}).get("name") or f"未识别码 {v}",
                        "meaning": (entry or {}).get("meaning") or "",
                        "advice": (entry or {}).get("advice") or "",
                        "level": level,
                        "count": len(ts),
                        "first_ms": min(ts),
                        "last_ms": max(ts),
                        "first_rel": self.rel(min(ts)),
                    }
                )
        out.sort(key=lambda g: (0 if g["level"] == "error" else 1, -g["count"]))
        return out

    def state_segments(self) -> dict[str, list[dict[str, Any]]]:
        def build(records: list[tuple[int, int]], names: dict[int, str] | None = None, level_fn=None):
            if not records:
                return []

            def label(val: int) -> str:
                if callable(names):
                    return names(val)
                return (names or {}).get(val) or str(val)

            segs: list[dict[str, Any]] = []
            start, cur = records[0]
            cur_val = cur
            prev = cur
            for t, v in records[1:]:
                if v != prev:
                    segs.append(
                        {
                            "start_ms": start,
                            "end_ms": t,
                            "value": cur_val,
                            "text": label(cur_val),
                            "level": level_fn(cur_val) if level_fn else "normal",
                        }
                    )
                    start = t
                    cur_val = v
                    prev = v
                else:
                    prev = v
            end = (max(self.end_ms or 0, start) if self.end_ms else start) or start
            segs.append(
                {
                    "start_ms": start,
                    "end_ms": end,
                    "value": cur_val,
                    "text": label(cur_val),
                    "level": level_fn(cur_val) if level_fn else "normal",
                }
            )
            return segs

        def err_text(v):
            entry = rcd_mapping.lookup_perception_code(v)
            return (entry or {}).get("name") or (f"未知码 {v}" if v else "正常")

        return {
            "error": build(
                self.errors,
                err_text,
                lambda v: "normal" if not v else "error",
            ),
            "warning": build(
                self.warnings,
                err_text,
                lambda v: "normal" if not v else "alarm",
            ),
            "proc": build(
                self.proc,
                {0: "感知处理正常"},
                lambda v: "normal" if not v else "error",
            ),
        }

    def distance_alerts(self, threshold: float = 1000.0) -> list[dict[str, Any]]:
        if not self.distances:
            return []
        th = max(1.0, float(threshold))
        alerts: list[dict[str, Any]] = []
        active: dict[str, dict[str, Any]] = {}
        prev_t: int | None = None
        for t, left, top, right, bottom, under, fork in self.distances:
            wall = int(t)
            vals = {"left": left, "top": top, "right": right, "bottom": bottom}
            for k, v in vals.items():
                hit = v < th and v < _SENTINEL_MM
                cur = active.get(k)
                if hit:
                    if cur is None:
                        cur = {
                            "direction": k,
                            "direction_name": _DIST_NAMES[k],
                            "start_ms": wall,
                            "end_ms": wall,
                            "min_mm": v,
                            "count": 1,
                        }
                        active[k] = cur
                    else:
                        cur["end_ms"] = wall
                        cur["min_mm"] = min(cur["min_mm"], v)
                        cur["count"] += 1
                elif cur is not None:
                    alerts.append(cur)
                    active.pop(k, None)
            if prev_t is not None and wall - prev_t > 2000:
                for k in list(active):
                    alerts.append(active.pop(k))
            prev_t = wall
            if under:
                cur = active.get("underfork")
                if cur is None:
                    active["underfork"] = {
                        "direction": "underfork",
                        "direction_name": "货叉下方",
                        "start_ms": wall,
                        "end_ms": wall,
                        "min_mm": 0,
                        "count": 1,
                    }
                else:
                    cur["end_ms"] = wall
                    cur["count"] += 1
            elif "underfork" in active:
                alerts.append(active.pop("underfork"))
            if fork:
                cur = active.get("forktop")
                if cur is None:
                    active["forktop"] = {
                        "direction": "forktop",
                        "direction_name": "货叉上方",
                        "start_ms": wall,
                        "end_ms": wall,
                        "min_mm": 0,
                        "count": 1,
                    }
                else:
                    cur["end_ms"] = wall
                    cur["count"] += 1
            elif "forktop" in active:
                alerts.append(active.pop("forktop"))
        for k in list(active):
            alerts.append(active.pop(k))
        end_ms = self.end_ms or 0
        out: list[dict[str, Any]] = []
        for a in sorted(alerts, key=lambda x: x["start_ms"]):
            end = max(a["end_ms"], end_ms) if a["end_ms"] == a["start_ms"] and end_ms >= a["end_ms"] else a["end_ms"]
            dur = max(0, end - a["start_ms"])
            min_mm = a["min_mm"]
            is_fork = a["direction"] in ("underfork", "forktop")
            level = "error" if is_fork or min_mm < max(300.0, th * 0.4) else "alarm"
            out.append(
                {
                    "direction": a["direction"],
                    "direction_name": a["direction_name"],
                    "start_ms": a["start_ms"],
                    "end_ms": end,
                    "duration_ms": dur,
                    "min_mm": round(min_mm, 1),
                    "level": level,
                    "title": f"{a['direction_name']}障碍距离过近",
                    "text": f"{a['direction_name']}最近 {min_mm:.0f} mm（阈值 {th:.0f} mm）",
                    "advice": "检查周边障碍物/货架间隙，确认是否误检测或路径过近",
                }
            )
        return out

    def distance_alert_groups(self, threshold: float = 1000.0) -> list[dict[str, Any]]:
        alerts = self.distance_alerts(threshold)
        groups: dict[str, dict[str, Any]] = {}
        for a in alerts:
            g = groups.setdefault(
                a["direction"],
                {
                    "direction": a["direction"],
                    "direction_name": a["direction_name"],
                    "title": a["title"],
                    "level": a["level"],
                    "count": 0,
                    "total_duration_ms": 0,
                    "min_mm": a["min_mm"],
                    "first_ms": a["start_ms"],
                    "last_ms": a["end_ms"],
                    "advice": a["advice"],
                    "threshold": threshold,
                },
            )
            g["count"] += 1
            g["total_duration_ms"] += a["duration_ms"]
            g["min_mm"] = min(g["min_mm"], a["min_mm"])
            g["first_ms"] = min(g["first_ms"], a["start_ms"])
            g["last_ms"] = max(g["last_ms"], a["end_ms"])
            if a["level"] == "error":
                g["level"] = "error"
        return sorted(groups.values(), key=lambda g: (0 if g["level"] == "error" else 1, g["min_mm"]))

    def summary(self, threshold: float = 1000.0) -> dict[str, Any]:
        key = f"summary:{threshold}"
        if key in self._cache:
            return self._cache[key]
        cost = self._cost_stats()
        dist = self._distance_stats()
        obs = self._obs_stats()
        errors = [g for g in self.error_groups() if g["kind"] == "error"]
        warnings_g = [g for g in self.error_groups() if g["kind"] == "warning"]
        alerts = self.distance_alerts(threshold)
        out = {
            "files": len(self.logs),
            "frames": sum(l.frame_count for l in self.logs),
            "records": sum(l.record_count for l in self.logs),
            "duration": round(self.duration, 3),
            "cost": cost,
            "obstacles": obs,
            "distance": dist,
            "errors": errors,
            "warnings": warnings_g,
            "error_count": sum(g["count"] for g in errors),
            "warning_count": sum(g["count"] for g in warnings_g),
            "distance_alert_count": len(alerts),
            "distance_alert_groups": self.distance_alert_groups(threshold),
            "trajectory_points": len(self.trajectory),
            "travel_m": round(_path_length_m(self.trajectory), 1),
        }
        self._cache[key] = out
        return out

    def overview(self, threshold: float = 1000.0) -> dict[str, Any]:
        return {
            "summary": self.summary(threshold),
            "errors": self.error_groups(),
            "error_segments": self.state_segments()["error"],
            "warning_segments": self.state_segments()["warning"],
            "proc_segments": self.state_segments()["proc"],
            "distance_alerts": self.distance_alerts(threshold),
            "distance_alert_groups": self.distance_alert_groups(threshold),
        }

    def obstacle_slice(self, start_ms: float, end_ms: float, max_points: int = 6000) -> dict[str, Any]:
        """返回墙钟时间窗内逐帧的感知障碍物位置（世界坐标 mm）。"""
        import bisect

        w0 = float(start_ms)
        w1 = float(end_ms)
        lo = bisect.bisect_left(self._obstacle_times, w0)
        hi = bisect.bisect_right(self._obstacle_times, w1)
        raw = self.obstacle_frames[lo:hi]
        total = sum(len(pts) for _t, pts in raw)
        truncated = False
        if total > max_points and total > 0:
            truncated = True
            stride = max(1, (total + max_points - 1) // max_points)
            thinned = []
            idx = 0
            for t, pts in raw:
                keep = []
                for pt in pts:
                    if idx % stride == 0:
                        keep.append(pt)
                    idx += 1
                if keep:
                    thinned.append((t, keep))
            raw = thinned
        frames = [{"wall_ms": int(t), "points": pts} for t, pts in raw]
        return {
            "start_ms": w0,
            "end_ms": w1,
            "frames": frames,
            "frame_count": len(frames),
            "returned_points": sum(len(f["points"]) for f in frames),
            "total_points": self.obstacle_frame_total,
            "truncated": truncated,
        }

    def detail(self, threshold: float = 1000.0, max_points: int = 3000) -> dict[str, Any]:
        start = self.start_ms or 0.0
        end = self.end_ms or start
        cost_pts = [(self.rel(t), float(v)) for t, v in self.cost]
        cost_downsampled = len(cost_pts) > max_points
        cost_avg = _downsample(cost_pts, max_points, "avg")
        cost_max = _downsample(cost_pts, max_points, "max") if cost_downsampled else []

        dist_series: dict[str, list[list[float]]] = {}
        idx = {"left": 1, "top": 2, "right": 3, "bottom": 4}
        for k, i in idx.items():
            pts = [(self.rel(row[0]), float(row[i])) for row in self.distances]
            dist_series[k] = _downsample(pts, max_points, "min")

        dist_records = []
        raw_dist_rows = self.distances
        if len(raw_dist_rows) > 8000:
            step = len(raw_dist_rows) / 8000
            raw_dist_rows = [raw_dist_rows[int(i * step)] for i in range(8000)]
        for row in raw_dist_rows:
            t, left, top, right, bottom, under, fork = row
            dist_records.append(
                [
                    self.rel(t),
                    round(left, 1),
                    round(top, 1),
                    round(right, 1),
                    round(bottom, 1),
                    int(under),
                    int(fork),
                ]
            )

        traj_pts = [(self.rel(t), x, y, th) for t, x, y, th in self.trajectory]
        if len(traj_pts) > 2500:
            step = len(traj_pts) / 2500
            traj_pts = [traj_pts[int(i * step)] for i in range(2500)]
        traj_points = [[x, y] for _t, x, y, _th in traj_pts]
        heading = _downsample([(t, th / 1000.0) for t, _x, _y, th in traj_pts], 1500, "avg")

        state = self.state_segments()
        errors = self.error_groups()
        alerts = self.distance_alerts(threshold)
        summary = self.summary(threshold)
        out = {
            "wall_start_ms": start,
            "end_ms": end,
            "duration": round(self.duration, 3),
            "summary": summary,
            "errors": errors,
            "error_groups": [g for g in errors if g["kind"] == "error"],
            "warning_groups": [g for g in errors if g["kind"] == "warning"],
            "error_segments": state["error"],
            "warning_segments": state["warning"],
            "proc_segments": state["proc"],
            "distance_alerts": alerts,
            "distance_alert_groups": self.distance_alert_groups(threshold),
            "distance_records": dist_records,
            "series": {
                "wall_start_ms": start,
                "cost": cost_avg,
                "cost_max": cost_max,
                "cost_downsampled": cost_downsampled,
                "obs_count": self._iter_points(self.obs_counts, "max", max_points),
                "distances": dist_series,
                "heading": heading,
            },
            "trajectory": {
                "points": traj_points,
                "total_points": len(self.trajectory),
                "travel_m": summary["travel_m"],
            },
            "obstacles": {
                "points": self.obstacle_points,
                "sample_points": len(self.obstacle_points),
                "total_observations": self.obstacle_total,
                "types": [
                    {"type": k, "count": v} for k, v in self.obstacle_types.most_common(10)
                ],
                "sensor_types": [
                    {"type": k, "count": v} for k, v in self.obstacle_sensor_types.most_common(10)
                ],
            },
            "pod_changes": [
                {"rel": self.rel(t), "wall_ms": int(t), "value": v}
                for i, (t, v) in enumerate(self.pod)
                if i == 0 or v != self.pod[i - 1][1]
            ],
            "lift_changes": [
                {"rel": self.rel(t), "wall_ms": int(t), "value": v}
                for i, (t, v) in enumerate(self.lift)
                if i == 0 or v != self.lift[i - 1][1]
            ],
            "topics": self.topics,
            "files": [l.file_info() for l in self.logs],
        }
        return out