"""海康 AGV RCD 日志(.hiklog)解析。

文件容器由连续的 ``$AGV`` 记录组成::

    "$AGV" | u32 reserved | u32 compressed_len | zlib(payload)

解压后的净荷依次是：16 字节文件头、JSON 版本元数据、若干 topic schema
记录（``a5 5a 01 00``）、会话头（``a5 5a 03 00`` + 64 字节会话名）以及
连续数据流。数据流由定长小记录拼接::

    a5 5a | u16 topic_id | payload(size 由 schema 给出)

schema 记录净荷::

    u32 id | u32 size | u32 name_len | u32 layout_len | u32 fields_len
    name\\0 | layout\\0 | fields(csv)\\0

layout 为 Python struct 风格压缩表示（``i[4]``、``c[64]`` 为数组），
``Z`` 表示 C 字符串。时间轴取自 ``time`` 主题（``Q ts``，毫秒单调时钟）。
"""

from __future__ import annotations

import csv
import io
import math
import struct
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterator

import numpy as np

from util.codec.hiklog_core import (
    AGV_MAGIC,
    ChunkStream,
    HiklogError,
    Schema,
    is_laser_meta,
    read_hiklog_intro,
)

INNER_MAGIC = b"\xa5\x5a"
_DIAGNOSE_TASK_TOPICS = (
    "decs_task_sta",
    "decs_inp_tsk[0]",
    "decs_inp_tsk_attr",
    "decs_inp_tsk0_act0_path",
    "mc_out.sta",
    "cap_vmap",
)
_DIAGNOSE_MODULE_TOPICS = (
    "flc_sta",
    "mc_comm_sta",
    "plc_sta",
    "ipa_sta",
    "cap_vmap_sta",
    "decs_alg_exec",
)


class RcdLogError(HiklogError):
    """日志无法解析或不是 RCD 日志。"""


def detect_type(path: str | Path) -> str:
    """识别日志类型：RCD 日志返回 ``rcd``，激光日志返回 ``laser``，其余报错。"""
    p = Path(path)
    try:
        with open(p, "rb") as fh:
            if fh.read(4) != AGV_MAGIC:
                raise RcdLogError("不是有效的 .hiklog 文件：缺少 $AGV 记录头")
            fh.seek(0)
            stream = ChunkStream(fh, allow_tail_truncation=True)
            _header, meta, _schemas, _session = read_hiklog_intro(stream)
    except RcdLogError:
        raise
    except HiklogError as e:
        raise RcdLogError(f"不是有效的 .hiklog 文件：{e}")
    except OSError as e:
        raise RcdLogError(f"读取文件失败：{e}")
    return "laser" if is_laser_meta(meta) else "rcd"


# --------------------------------------------------------------------------- #
# 解析结果
# --------------------------------------------------------------------------- #

class RcdLog:
    def __init__(self, path: Path):
        self.path = path
        self.file_size = 0
        self.meta: dict = {}
        self.session = ""
        self.schemas: dict[int, Schema] = {}
        self.agv_records = 0
        self.data_chunks = 0
        self.stream_len = 0
        self.stream_unused = 0
        self.truncated_tail = False
        self.tail_incomplete_record = False

        self._stream = b""
        self._rec_ids = np.empty(0, dtype=np.uint16)
        self._rec_offsets = np.empty(0, dtype=np.int64)
        self._times = np.empty(0, dtype=np.float64)
        self._topic_idx: dict[int, np.ndarray] = {}
        self._schema_counts: np.ndarray | None = None

        self.duration = 0.0
        self.time_start_ms: int | None = None
        self.time_end_ms: int | None = None
        self.wall_start_ms: float | None = None
        self.date_start: str | None = None
        self.date_end: str | None = None
        self._diagnose_cache: dict | None = None

    # ---- 基础访问 ---------------------------------------------------------
    def schema(self, sid: int) -> Schema:
        s = self.schemas.get(sid)
        if s is None:
            raise KeyError(f"未知 topic id: {sid}")
        return s

    def schemas_by_name(self, name: str) -> list[Schema]:
        return [s for s in self.schemas.values() if s.name == name]

    def topic_count(self, sid: int) -> int:
        if self._schema_counts is None:
            self._schema_counts = np.bincount(self._rec_ids, minlength=65536)
        return int(self._schema_counts[sid]) if sid < len(self._schema_counts) else 0

    def topic_indices(self, sid: int) -> np.ndarray:
        idx = self._topic_idx.get(sid)
        if idx is None:
            idx = np.flatnonzero(self._rec_ids == sid)
            self._topic_idx[sid] = idx
        return idx

    def payload_at(self, i: int, schema: Schema) -> memoryview:
        off = int(self._rec_offsets[i])
        return memoryview(self._stream)[off:off + schema.size]

    def time_at(self, i: int) -> float | None:
        t = float(self._times[i])
        return None if math.isnan(t) else t

    def iter_topic(self, sid: int) -> Iterator[tuple[int, float | None, list[object]]]:
        s = self.schema(sid)
        for i in self.topic_indices(sid):
            gi = int(i)
            yield gi, self.time_at(gi), s.decode(self.payload_at(gi, s))

    def decode_row(self, i: int, schema: Schema) -> list[object]:
        return schema.decode(self.payload_at(i, schema))

    # ---- 汇总信息 ---------------------------------------------------------
    def info(self) -> dict:
        return {
            "session": self.session,
            "duration": round(self.duration, 3),
            "record_count": int(len(self._rec_ids)),
            "schema_count": len(self.schemas),
            "agv_records": self.agv_records,
            "data_chunks": self.data_chunks,
            "stream_len": self.stream_len,
            "stream_unused": self.stream_unused,
            "truncated_tail": self.truncated_tail,
            "tail_incomplete_record": self.tail_incomplete_record,
            "meta": self.meta,
            "wall_start_ms": self.wall_start_ms,
            "time_start_ms": self.time_start_ms,
            "time_end_ms": self.time_end_ms,
            "date_start": self.date_start,
            "date_end": self.date_end,
        }

    def topics(self) -> list[dict]:
        if self._schema_counts is None:
            self._schema_counts = np.bincount(self._rec_ids, minlength=65536)
        items = []
        for s in self.schemas.values():
            meta = s.meta()
            meta["count"] = self.topic_count(s.id)
            items.append(meta)
        items.sort(key=lambda x: (-x["count"], x["id"]))
        return items

    def topic_meta(self, sid: int) -> dict:
        s = self.schema(sid)
        meta = s.meta()
        meta["count"] = self.topic_count(sid)
        return meta

    # ---- 数据分页 / 导出 --------------------------------------------------
    def rows_page(
        self, sid: int, offset: int = 0, limit: int = 100, order: str = "asc"
    ) -> dict:
        s = self.schema(sid)
        idx = self.topic_indices(sid)
        total = int(len(idx))
        if order == "desc":
            idx = idx[::-1]
        offset = max(0, offset)
        limit = max(1, min(1000, limit))
        page = idx[offset:offset + limit]
        rows = []
        for raw_i in page:
            i = int(raw_i)
            vals = [_json_safe(v) for v in self.decode_row(i, s)]
            rows.append({"index": i, "t": self.time_at(i), "values": vals})
        return {
            "topic": self.topic_meta(sid),
            "columns": s.labels,
            "total": total,
            "offset": offset,
            "limit": limit,
            "order": order,
            "rows": rows,
        }

    def iter_csv(self, sid: int) -> Iterator[str]:
        s = self.schema(sid)
        yield "﻿"
        yield _csv_line(["index", "t_s", *s.labels])
        for i in self.topic_indices(sid):
            gi = int(i)
            t = self.time_at(gi)
            vals = [_csv_value(v) for v in self.decode_row(gi, s)]
            yield _csv_line([str(gi), "" if t is None else f"{t:.3f}", *vals])

    # ---- 诊断摘要 ---------------------------------------------------------
    def diagnose(self) -> dict:
        if self._diagnose_cache is None:
            self._diagnose_cache = self._build_diagnose()
        return self._diagnose_cache

    def _build_diagnose(self) -> dict:
        by_name: dict[str, list[Schema]] = defaultdict(list)
        for s in self.schemas.values():
            by_name[s.name].append(s)

        out: dict = {
            "status": [],
            "alarms": [],
            "observations": [],
            "tasks": [],
            "motion": [],
            "modules": [],
        }

        # 1a. decs_oup_sta 状态/原因字符串
        for s in sorted(by_name.get("decs_oup_sta", []), key=lambda x: x.id):
            labels = s.labels
            if "sta_str" not in labels:
                continue
            counts: Counter = Counter()
            durations: Counter = Counter()
            entries: list[tuple[float | None, tuple]] = []
            for _i, t, vals in self.iter_topic(s.id):
                d = dict(zip(labels, vals))
                sta_codes = tuple(
                    d[f"sta_cod[{k}]"] for k in range(4) if f"sta_cod[{k}]" in d
                )
                rsn_codes = tuple(
                    d[f"rsn_cod[{k}]"] for k in range(4) if f"rsn_cod[{k}]" in d
                )
                key = (d.get("sta_str", ""), sta_codes, d.get("rsn_str", ""), rsn_codes)
                counts[key] += 1
                entries.append((t, key))
            for j, (t, key) in enumerate(entries):
                if t is None:
                    continue
                t_next = entries[j + 1][0] if j + 1 < len(entries) else self.duration
                if t_next is None:
                    t_next = self.duration
                if t_next > t:
                    durations[key] += t_next - t
            out["status"].append(
                {
                    "topic": s.meta(),
                    "total": len(entries),
                    "states": [
                        {
                            "count": n,
                            "duration_s": round(durations.get(k, 0.0), 3),
                            "sta_cod": list(k[1]),
                            "sta_str": k[0],
                            "rsn_cod": list(k[3]),
                            "rsn_str": k[2],
                        }
                        for k, n in counts.most_common()
                    ],
                }
            )

        # 1b. flc_out 告警与残差
        for s in sorted(by_name.get("flc_out", []), key=lambda x: x.id):
            labels = s.labels
            if "alarm0" not in labels or "alarm1" not in labels:
                continue
            alarms: Counter = Counter()
            stats: dict[str, list[float]] = {
                k: [float("inf"), float("-inf"), 0.0, 0] for k in ("gsigm.x", "gsigm.y", "gsigm.theta")
            }
            total = 0
            for _i, _t, vals in self.iter_topic(s.id):
                total += 1
                d = dict(zip(labels, vals))
                alarms[(d.get("alarm0", 0), d.get("alarm1", 0))] += 1
                for k, acc in stats.items():
                    v = d.get(k, 0.0)
                    if not isinstance(v, (int, float)) or not math.isfinite(v):
                        continue
                    if v < acc[0]:
                        acc[0] = v
                    if v > acc[1]:
                        acc[1] = v
                    acc[2] += v
                    acc[3] += 1
            gsigm = {}
            for k, acc in stats.items():
                if acc[3]:
                    gsigm[k] = {
                        "min": round(acc[0], 4),
                        "max": round(acc[1], 4),
                        "mean": round(acc[2] / acc[3], 4),
                    }
                else:
                    gsigm[k] = None
            out["alarms"].append(
                {
                    "topic": s.meta(),
                    "total": total,
                    "alarms": [
                        {"alarm0": a0, "alarm1": a1, "count": n}
                        for (a0, a1), n in alarms.most_common(10)
                    ],
                    "gsigm": gsigm,
                }
            )

        # 2. 定位观测输入 flc_in_obv*
        for s in sorted(self.schemas.values(), key=lambda x: x.id):
            if not s.name.startswith("flc_in_obv"):
                continue
            labels = s.labels
            valid = 0
            invalid = 0
            tags: Counter = Counter()
            poses: Counter = Counter()
            last: dict | None = None
            for _i, _t, vals in self.iter_topic(s.id):
                d = dict(zip(labels, vals))
                if bool(d.get("vlid.x")):
                    valid += 1
                    tags[(d.get("tag"), d.get("gorl"), d.get("porv"))] += 1
                    poses[
                        (
                            round(float(d.get("obvd.x", 0.0)), 1),
                            round(float(d.get("obvd.y", 0.0)), 1),
                            round(float(d.get("obvd.theta", 0.0)), 1),
                        )
                    ] += 1
                    last = d
                else:
                    invalid += 1
            item: dict = {
                "topic": s.meta(),
                "total": valid + invalid,
                "valid": valid,
                "invalid": invalid,
                "tags": [
                    {"tag": tag, "gorl": gorl, "porv": porv, "count": n}
                    for (tag, gorl, porv), n in tags.most_common(5)
                ],
                "pose_unique": len(poses),
                "top_poses": [
                    {"x": p[0], "y": p[1], "theta": p[2], "count": n}
                    for p, n in poses.most_common(3)
                ],
                "last": None,
            }
            if last is not None:
                item["last"] = {
                    k: _json_safe(last.get(k))
                    for k in (
                        "obvd.x",
                        "obvd.y",
                        "obvd.theta",
                        "nois.x",
                        "sigm.x",
                        "sigm.theta",
                        "delay_time",
                    )
                    if k in last
                }
            out["observations"].append(item)

        # 3. 任务/决策快照
        for nm in _DIAGNOSE_TASK_TOPICS:
            for s in sorted(by_name.get(nm, []), key=lambda x: x.id):
                labels = s.labels
                uniq: dict[tuple, list] = {}
                total = 0
                for _i, _t, vals in self.iter_topic(s.id):
                    total += 1
                    key = tuple(vals)
                    try:
                        entry = uniq.get(key)
                    except TypeError:
                        key = tuple(map(str, vals))
                        entry = uniq.get(key)
                    if entry is None:
                        uniq[key] = [vals, 1]
                    else:
                        entry[1] += 1
                samples = []
                for vals, n in list(uniq.values())[:3]:
                    columns = [
                        {"name": nm2, "value": _json_safe(v)}
                        for nm2, v in zip(labels, vals)
                        if v not in (0, 0.0, "", "0")
                    ][:40]
                    samples.append({"count": n, "columns": columns})
                out["tasks"].append(
                    {
                        "topic": s.meta(),
                        "total": total,
                        "unique": len(uniq),
                        "samples": samples,
                    }
                )

        # 4. 运动/执行机构
        for s in sorted(by_name.get("car_odom", []), key=lambda x: x.id):
            idx = self.topic_indices(s.id)
            if not len(idx):
                continue
            labels = s.labels
            first_vals = self.decode_row(int(idx[0]), s)
            last_vals = self.decode_row(int(idx[-1]), s)
            keys = [k for k in ("rbt.x", "rbt.y", "rbt.theta", "vel", "vel_x", "vel_y", "omg") if k in labels]
            out["motion"].append(
                {
                    "kind": "odom",
                    "topic": s.meta(),
                    "total": int(len(idx)),
                    "first": {k: _json_safe(dict(zip(labels, first_vals)).get(k)) for k in keys},
                    "last": {k: _json_safe(dict(zip(labels, last_vals)).get(k)) for k in keys},
                }
            )
        for name in ("wheel_0", "wheel_1"):
            for s in sorted(by_name.get(name, []), key=lambda x: x.id):
                labels = s.labels
                actual_keys = [k for k in labels if k.endswith("actual_velocity")]
                if not actual_keys:
                    continue
                idx = self.topic_indices(s.id)
                if not len(idx):
                    continue
                d = dict(zip(labels, self.decode_row(int(idx[-1]), s)))
                ctrl = next((v for k, v in d.items() if k.endswith("b_under_ctrl")), None)
                motors = []
                for ak in actual_keys:
                    tk = ak.replace("actual", "target")
                    motors.append(
                        {
                            "actual_velocity": _json_safe(d.get(ak)),
                            "target_velocity": _json_safe(d.get(tk)),
                            "b_under_ctrl": _json_safe(ctrl),
                        }
                    )
                out["motion"].append(
                    {
                        "kind": "wheel",
                        "topic": s.meta(),
                        "total": int(len(idx)),
                        "motors": motors,
                    }
                )

        # 5. 各模块运行态/错误码
        for nm in _DIAGNOSE_MODULE_TOPICS:
            for s in sorted(by_name.get(nm, []), key=lambda x: x.id):
                labels = s.labels
                state_key = "running_sm" if "running_sm" in labels else (
                    "sm_state" if "sm_state" in labels else None
                )
                err_key = "err_code" if "err_code" in labels else (
                    "sts_code" if "sts_code" in labels else None
                )
                if state_key is None and err_key is None:
                    continue
                states: Counter = Counter()
                errors: Counter = Counter()
                total = 0
                for _i, _t, vals in self.iter_topic(s.id):
                    total += 1
                    d = dict(zip(labels, vals))
                    if state_key is not None:
                        states[_json_safe(d.get(state_key))] += 1
                    if err_key is not None:
                        errors[_json_safe(d.get(err_key))] += 1
                out["modules"].append(
                    {
                        "topic": s.meta(),
                        "total": total,
                        "state_field": state_key,
                        "error_field": err_key,
                        "states": [{"value": v, "count": n} for v, n in states.most_common(4)],
                        "errors": [{"value": v, "count": n} for v, n in errors.most_common(4)],
                    }
                )
        return out


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #

def _json_safe(v: object) -> object:
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _csv_value(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        if not math.isfinite(v):
            return ""
        return repr(v)
    return str(v)


def _csv_line(row: list) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerow(row)
    return buf.getvalue()


def _parse_session_epoch(session: str) -> float | None:
    try:
        return datetime.strptime(session, "%Y_%m_%d_%H_%M_%S").timestamp() * 1000.0
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# 加载入口
# --------------------------------------------------------------------------- #

def load(path: str | Path) -> RcdLog:
    path = Path(path)
    try:
        fh = open(path, "rb")
    except OSError as e:
        raise RcdLogError(f"读取文件失败：{e}")
    with fh:
        stream = ChunkStream(fh, allow_tail_truncation=True)
        try:
            _header, meta, schemas, session = read_hiklog_intro(stream)
        except HiklogError as e:
            raise RcdLogError(f"不是有效的 RCD 日志：{e}")
        intro_blocks = stream.blocks_read
        data = stream.read_remaining()
        truncated_tail = stream.truncated_tail
        total_blocks = stream.blocks_read

    log = RcdLog(path)
    try:
        log.file_size = path.stat().st_size
    except OSError:
        log.file_size = 0
    log.meta = meta
    log.schemas = schemas
    log.session = session
    log.agv_records = total_blocks
    log.truncated_tail = truncated_tail
    log.data_chunks = max(0, total_blocks - intro_blocks)
    log.stream_len = len(data)
    log._stream = data

    # 解析连续数据流：a5 5a | u16 topic_id | payload
    ids: list[int] = []
    offsets: list[int] = []
    view = memoryview(log._stream)
    pos = 0
    n_stream = len(log._stream)
    while pos + 4 <= n_stream:
        if view[pos:pos + 2] != INNER_MAGIC:
            break
        rid = struct.unpack_from("<H", view, pos + 2)[0]
        schema = log.schemas.get(rid)
        if schema is None:
            break
        if pos + 4 + schema.size > n_stream:
            log.tail_incomplete_record = True
            break
        ids.append(rid)
        offsets.append(pos + 4)
        pos += 4 + schema.size
    log.stream_unused = n_stream - pos
    log._rec_ids = np.asarray(ids, dtype=np.uint16)
    log._rec_offsets = np.asarray(offsets, dtype=np.int64)

    # 时间轴：time topic (Q ts, 毫秒)
    time_schema = next(
        (s for s in log.schemas.values() if s.name == "time" and s.layout == "Q"), None
    )
    n = len(ids)
    if time_schema is not None and n:
        ts_raw = np.full(n, -1, dtype=np.int64)
        for i in log.topic_indices(time_schema.id):
            ii = int(i)
            pl = log.payload_at(ii, time_schema)
            if len(pl) >= 8:
                ts_raw[ii] = struct.unpack_from("<Q", pl, 0)[0]
        filled = np.maximum.accumulate(ts_raw)
        first = next((int(v) for v in filled if v >= 0), None)
        if first is not None:
            times = np.full(n, np.nan, dtype=np.float64)
            valid = filled >= 0
            times[valid] = (filled[valid] - first) / 1000.0
            log._times = times
            stamps = ts_raw[ts_raw >= 0]
            log.time_start_ms = int(stamps[0]) if len(stamps) else None
            log.time_end_ms = int(stamps[-1]) if len(stamps) else None
            tvalid = times[~np.isnan(times)]
            log.duration = float(tvalid.max() - tvalid.min()) if len(tvalid) else 0.0
    else:
        log._times = np.full(n, np.nan, dtype=np.float64)

    # 墙钟时间：date topic 提供 YYYY_MM_DD_HH_MM_SS 字符串
    date_schema = next(
        (s for s in log.schemas.values() if s.name == "date" and s.layout == "Z"), None
    )
    if date_schema is not None:
        date_idx = log.topic_indices(date_schema.id)
        if len(date_idx):
            first_i = int(date_idx[0])
            last_i = int(date_idx[-1])
            log.date_start = str(log.decode_row(first_i, date_schema)[0]).strip() or None
            log.date_end = str(log.decode_row(last_i, date_schema)[0]).strip() or None
            if log.date_start:
                epoch = _parse_session_epoch(log.date_start)
                if epoch is not None:
                    t0 = log.time_at(first_i)
                    log.wall_start_ms = epoch - (t0 * 1000.0 if t0 is not None else 0.0)
    if log.wall_start_ms is None:
        epoch = _parse_session_epoch(log.session)
        if epoch is not None:
            log.wall_start_ms = epoch
    if log.wall_start_ms is not None:
        log.wall_start_ms = round(log.wall_start_ms, 3)
    return log