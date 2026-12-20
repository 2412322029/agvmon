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

import ast
import csv
import io
import json
import math
import struct
import threading
from array import array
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
from util.codec.rcd_doc import run_doc_checks
from util.codec.rcd_mapping import (
    TRANSLATED_EVENT_TYPES,
    algorithm_alarm_advice,
    decision_state_level,
    decision_state_name,
    digit_mean_table_for,
    digit_mean_table_tip,
    get_app_config,
    get_control_chart,
    get_mapping,
    get_title_translations,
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

        self._stream: bytes | bytearray = b""
        self._rec_ids = np.empty(0, dtype=np.uint16)
        self._rec_offsets = np.empty(0, dtype=np.uint32)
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
        self._field_info_cache: dict[int, list[dict]] = {}
        self._title_index: dict[str, list[tuple[int, int]]] | None = None
        self._timeline_cache: tuple[list[dict], Counter, Counter] | None = None
        self._timeline_lock = threading.Lock()
        self._obv_cache: dict[tuple, list] = {}
        self._obv_tags_cache: set[tuple[str, str, str]] | None = None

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

    # ---- 字段映射（中文说明 / 状态翻译） ----------------------------------
    @staticmethod
    def _field_title(schema: Schema, label: str) -> str:
        """原始 topic 字段对应的解码宽表列名。

        解码工具按 ``<topic>_<label>`` 拼接列名；线性机构（``linearN_servo``）
        在宽表中省略 ``_servo`` 后缀，这里同时兼容两种写法。
        """
        mapping = get_mapping()
        direct = f"{schema.name}_{label}"
        if direct in mapping.fields:
            return direct
        if schema.name.endswith("_servo"):
            alt = f"{schema.name[:-6]}_{label}"
            if alt in mapping.fields:
                return alt
        return direct

    def field_info(self, sid: int) -> list[dict]:
        """返回 topic 各字段的映射信息（与 ``schema.labels`` 一一对应）。"""
        cached = self._field_info_cache.get(sid)
        if cached is not None:
            return cached
        s = self.schema(sid)
        mapping = get_mapping()
        titles = get_title_translations()
        out: list[dict] = []
        for label in s.labels:
            title = self._field_title(s, label)
            raw_title = f"{s.name}_{label}"
            spec = mapping.fields.get(title)
            mapped = spec is not None
            digit_table = digit_mean_table_for(title)
            if spec is not None:
                tip = spec.display_tip
                tip_source = "doc" if (spec.item or {}).get("doc_source") == "doc" else "analysis"
            else:
                tip = titles.field_title(raw_title, title)
                tip_source = "title_configure" if tip else None
                if not tip and digit_table:
                    tip = digit_mean_table_tip(digit_table)
                    tip_source = "digit_mean" if tip else None
            has_translation = bool(
                digit_table
                or (
                    spec
                    and (
                        spec.state_map_path
                        or spec.bit_map_path
                        or spec.special_state_type
                        or spec.type in TRANSLATED_EVENT_TYPES
                        or bool((spec.item or {}).get("special_values"))
                    )
                )
            )
            out.append(
                {
                    "label": label,
                    "title": title,
                    "tip": tip,
                    "tip_source": tip_source,
                    "labeled": tip is not None,
                    "raw_tip": spec.raw_tip if spec else None,
                    "module": spec.module if spec else None,
                    "type": spec.type if spec else None,
                    "unit": (spec.item or {}).get("unit") if spec else None,
                    "mapped": mapped,
                    "event": bool(
                        spec
                        and spec.type not in ("tip_tr", "", "key")
                        and not (spec.item or {}).get("no_event")
                    ),
                    "state_map_path": spec.state_map_path if spec else None,
                    "bit_map_path": spec.bit_map_path if spec else None,
                    "special_state_type": spec.special_state_type if spec else None,
                    "digit_mean_table": digit_table,
                    "has_translation": has_translation,
                }
            )
        self._field_info_cache[sid] = out
        return out

    def _label_types(self, schema: Schema) -> list[str]:
        cols = schema.columns
        types: list[str] = []
        if schema.layout == "Z":
            return ["Z"]
        i = 0
        while i < len(cols):
            nm, _sub, ch = cols[i]
            if ch == "c":
                while i < len(cols) and cols[i][0] == nm and cols[i][2] == "c":
                    i += 1
                types.append("c")
            else:
                types.append(ch)
                i += 1
        return types

    def _ensure_title_index(self) -> dict[str, list[tuple[int, int]]]:
        if self._title_index is None:
            index: dict[str, list[tuple[int, int]]] = defaultdict(list)
            for s in sorted(self.schemas.values(), key=lambda x: x.id):
                for ci, label in enumerate(s.labels):
                    raw = f"{s.name}_{label}"
                    mapped = self._field_title(s, label)
                    for title in {raw, mapped}:
                        index[title].append((s.id, ci))
                    if s.name.endswith("_servo"):
                        alt = f"{s.name[:-6]}_{label}"
                        index[alt].append((s.id, ci))
            self._title_index = dict(index)
        return self._title_index

    def resolve_field(
        self,
        *,
        title: str | None = None,
        topic_id: int | None = None,
        label: str | None = None,
    ) -> tuple[Schema, int, str]:
        """定位字段，返回 (schema, 列下标, 宽表标题)。"""
        if topic_id is not None and label is not None:
            s = self.schema(int(topic_id))
            if label not in s.labels:
                raise ValueError(f"topic {s.name} 中不存在字段：{label}")
            ci = s.labels.index(label)
            return s, ci, self._field_title(s, label)
        if title:
            key = title.strip()
            matches = self._ensure_title_index().get(key)
            if not matches:
                raise ValueError(f"日志中不存在字段：{title}")
            sid, ci = matches[0]
            s = self.schema(sid)
            return s, ci, self._field_title(s, s.labels[ci])
        raise ValueError("需要指定字段（title 或 topic_id + label）")

    # ---- 观测过滤（flc_in_obv* 按 tag/gorl/porv 过滤） ----------------------
    @staticmethod
    def _obv_token(value: object) -> str:
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).split(b"\x00", 1)[0].decode("utf-8", "ignore").strip()
        if value is None:
            return ""
        return str(value).split("\x00", 1)[0].strip()

    @staticmethod
    def normalize_obv(obv: object) -> dict[str, str] | None:
        if not isinstance(obv, dict):
            return None
        out: dict[str, str] = {}
        for key in ("tag", "gorl", "porv"):
            value = obv.get(key)
            if value is not None:
                out[key] = str(value).strip()
        return out or None

    @staticmethod
    def obv_key(obv: dict[str, str], field: str) -> str:
        return f"obv:{obv.get('tag', '')}:{obv.get('gorl', '')}:{obv.get('porv', '')}:{field}"

    def _obv_schemas(self, fields: list[str]) -> list[Schema]:
        need = {"tag", "gorl", "porv", *fields}
        out: list[Schema] = []
        for s in sorted(self.schemas.values(), key=lambda x: x.id):
            if not s.name.startswith("flc_in_obv") or not need.issubset(s.labels):
                continue
            ltypes = self._label_types(s)
            ok = True
            for f in fields:
                ci = s.labels.index(f)
                ch = ltypes[ci] if ci < len(ltypes) else ""
                if ch in ("c", "Z", ""):
                    ok = False
                    break
            if ok:
                out.append(s)
        return out

    def _obv_present_tags(self) -> set[tuple[str, str, str]]:
        if self._obv_tags_cache is None:
            tags: set[tuple[str, str, str]] = set()
            for s in sorted(self.schemas.values(), key=lambda x: x.id):
                labels = s.labels
                if not s.name.startswith("flc_in_obv") or not {
                    "tag",
                    "gorl",
                    "porv",
                }.issubset(labels):
                    continue
                ti = labels.index("tag")
                gi_ = labels.index("gorl")
                pi = labels.index("porv")
                for raw_i in self.topic_indices(s.id):
                    row = self.decode_row(int(raw_i), s)
                    tags.add(
                        (
                            self._obv_token(row[ti]),
                            self._obv_token(row[gi_]),
                            self._obv_token(row[pi]),
                        )
                    )
            self._obv_tags_cache = tags
        return self._obv_tags_cache

    def obv_available(self, obv: object, fields: list[str]) -> bool:
        norm = self.normalize_obv(obv)
        if not norm or not fields or not self._obv_schemas(fields):
            return False
        present = self._obv_present_tags()
        if not present:
            return True
        keys = ("tag", "gorl", "porv")
        for combo in present:
            if all(
                not norm.get(key) or combo[i] == norm[key]
                for i, key in enumerate(keys)
            ):
                return True
        return False

    def _obv_rows(
        self, obv: object, fields: list[str]
    ) -> list[tuple[int, float | None, tuple[float, ...]]]:
        norm = self.normalize_obv(obv)
        if not norm or not fields:
            return []
        cache_key = (tuple(sorted(norm.items())), tuple(fields))
        cached = self._obv_cache.get(cache_key)
        if cached is not None:
            return cached
        rows: list[tuple[int, float | None, tuple[float, ...]]] = []
        for s in self._obv_schemas(fields):
            labels = s.labels
            ti = labels.index("tag")
            go = labels.index("gorl")
            po = labels.index("porv")
            fis = [labels.index(f) for f in fields]
            for raw_i in self.topic_indices(s.id):
                gi = int(raw_i)
                row = self.decode_row(gi, s)
                if not all(
                    not norm.get(key) or self._obv_token(row[idx]) == norm[key]
                    for key, idx in (("tag", ti), ("gorl", go), ("porv", po))
                ):
                    continue
                vals: list[float] = []
                ok = True
                for fi in fis:
                    v = row[fi]
                    if isinstance(v, bool) or not isinstance(v, (int, float)):
                        ok = False
                        break
                    fv = float(v)
                    if not math.isfinite(fv):
                        ok = False
                        break
                    vals.append(fv)
                if ok:
                    rows.append((gi, self.time_at(gi), tuple(vals)))
        if len(self._obv_cache) > 48:
            self._obv_cache.clear()
        self._obv_cache[cache_key] = rows
        return rows

    def obv_field_series(
        self, obv: object, field: str
    ) -> list[tuple[int, float | None, float]]:
        return [(gi, t, vals[0]) for gi, t, vals in self._obv_rows(obv, [field])]

    def obv_pose_series(
        self, obv: object, x_field: str, y_field: str
    ) -> list[tuple[int, float | None, float, float]]:
        return [
            (gi, t, vals[0], vals[1])
            for gi, t, vals in self._obv_rows(obv, [x_field, y_field])
        ]

    def field_catalog(self, *, keyword: str | None = None, numeric_only: bool = True) -> dict:
        """当前日志可用字段及映射信息、数据分析预设。"""
        mapping = get_mapping()
        kw = [k.lower() for k in (keyword or "").split() if k]
        fields: list[dict] = []
        modules: list[str] = []
        seen_modules: set[str] = set()
        for s in sorted(self.schemas.values(), key=lambda x: x.id):
            info = self.field_info(s.id)
            ltypes = self._label_types(s)
            for ci, item in enumerate(info):
                ch = ltypes[ci] if ci < len(ltypes) else ""
                numeric = ch not in ("c", "Z", "")
                if numeric_only and not numeric:
                    continue
                tip = item.get("tip") or ""
                title = item["title"]
                if kw:
                    hay = " ".join(
                        [
                            s.name,
                            item["label"],
                            title,
                            f"{s.name}_{item['label']}",
                            tip,
                            item["module"] or "",
                        ]
                    ).lower()
                    if not all(k in hay for k in kw):
                        continue
                fields.append(
                    {
                        "topic_id": s.id,
                        "topic_id_hex": f"0x{s.id:04x}",
                        "topic_name": s.name,
                        "label": item["label"],
                        "title": title,
                        "tip": item["tip"],
                        "tip_source": item.get("tip_source"),
                        "digit_mean_table": item.get("digit_mean_table"),
                        "module": item["module"],
                        "type": item["type"],
                        "unit": item.get("unit"),
                        "mapped": item["mapped"],
                        "has_translation": item["has_translation"],
                        "numeric": numeric,
                        "count": self.topic_count(s.id),
                    }
                )
                if item["module"] and item["module"] not in seen_modules:
                    seen_modules.add(item["module"])
                    modules.append(item["module"])

        presets: list[dict] = []
        cfg = get_app_config()
        for name, entries in (cfg.get("data_analysis") or {}).items():
            kwargs = _parse_preset_kwargs(entries)
            data_name = kwargs.get("data_name")
            available = False
            topic_id = label = title = None
            if data_name:
                matches = self._ensure_title_index().get(str(data_name))
                if matches:
                    sid, ci = matches[0]
                    s = self.schema(sid)
                    available = True
                    topic_id = sid
                    label = s.labels[ci]
                    title = self._field_title(s, label)
            presets.append(
                {
                    "name": name,
                    "data_name": data_name,
                    "title": title,
                    "topic_id": topic_id,
                    "label": label,
                    "kwargs": {k: v for k, v in kwargs.items() if k != "data_name"},
                    "default_func": "过载检测" if "threshold" in kwargs else "数据统计",
                    "available": available,
                }
            )
        chart_groups: list[dict] = []
        for gname, gcfg in (cfg.get("draw_group") or {}).items():
            if not isinstance(gcfg, dict):
                continue

            def _resolve_refs(refs: object) -> list[dict]:
                out: list[dict] = []
                for ref in refs or []:
                    key = str(ref)
                    matches = self._ensure_title_index().get(key)
                    if matches:
                        sid, ci = matches[0]
                        s = self.schema(sid)
                        fi = self.field_info(sid)[ci]
                        out.append(
                            {
                                "ref": key,
                                "title": self._field_title(s, s.labels[ci]),
                                "topic_id": sid,
                                "label": s.labels[ci],
                                "tip": fi.get("tip"),
                                "available": True,
                            }
                        )
                    else:
                        out.append(
                            {
                                "ref": key,
                                "title": key,
                                "topic_id": None,
                                "label": None,
                                "tip": None,
                                "available": False,
                            }
                        )
                return out

            major = _resolve_refs(gcfg.get("major"))
            vice = _resolve_refs(gcfg.get("vice"))
            hide = _resolve_refs(gcfg.get("hide"))
            missing = [item["ref"] for item in [*major, *vice] if not item["available"]]
            available = any(item["available"] for item in [*major, *vice])
            chart_groups.append(
                {
                    "name": gname,
                    "ver": gcfg.get("ver") or [],
                    "major": major,
                    "vice": vice,
                    "hide": hide,
                    "missing": missing,
                    "available": available,
                }
            )
        control_charts: list[dict] = []
        for cidx, group in enumerate(get_control_chart().get("chart_info") or []):
            if not isinstance(group, dict):
                continue
            series_list: list[dict] = []
            for item in group.get("series") or []:
                if not isinstance(item, dict):
                    continue
                tx = str(item.get("titleX") or "time_ts").strip()
                ty = str(item.get("titleY") or "").strip()
                time_axis = tx in ("", "time_ts", "time", "date_time", "timeStamp")
                obv = self.normalize_obv(item.get("obv"))

                def _resolve_one(ref: str) -> dict:
                    if obv is not None:
                        tag = f"{obv.get('tag', '')}/{obv.get('gorl', '')}/{obv.get('porv', '')}"
                        return {
                            "ref": self.obv_key(obv, ref),
                            "title": f"观测[{tag}].{ref}",
                            "topic_id": None,
                            "label": ref,
                            "tip": None,
                            "obv": obv,
                            "available": self.obv_available(obv, [ref]),
                        }
                    matches_y = self._ensure_title_index().get(ref)
                    if matches_y:
                        sid_y, ci_y = matches_y[0]
                        s_y = self.schema(sid_y)
                        fi_y = self.field_info(sid_y)[ci_y]
                        return {
                            "ref": ref,
                            "title": self._field_title(s_y, s_y.labels[ci_y]),
                            "topic_id": sid_y,
                            "label": s_y.labels[ci_y],
                            "tip": fi_y.get("tip"),
                            "obv": None,
                            "available": True,
                        }
                    return {
                        "ref": ref,
                        "title": ref,
                        "topic_id": None,
                        "label": None,
                        "tip": None,
                        "obv": None,
                        "available": False,
                    }

                y_info = _resolve_one(ty)
                x_info = (
                    {
                        "ref": tx,
                        "time_axis": True,
                        "available": True,
                        "obv": None,
                    }
                    if time_axis
                    else {**_resolve_one(tx), "time_axis": False}
                )
                if obv is not None:
                    s_key = self.obv_key(obv, ty if time_axis else f"{tx}->{ty}")
                elif y_info.get("topic_id") is not None:
                    s_key = f"{y_info['topic_id']}:{y_info['label']}"
                else:
                    s_key = ty
                try:
                    zoom = float(item.get("zoomY", 1))
                except (TypeError, ValueError):
                    zoom = 1.0
                try:
                    trans = float(item.get("translationY", 0))
                except (TypeError, ValueError):
                    trans = 0.0
                series_list.append(
                    {
                        "key": s_key,
                        "titleX": tx,
                        "titleY": ty,
                        "topic_id": y_info["topic_id"],
                        "label": y_info["label"],
                        "title": y_info["title"],
                        "tip": y_info.get("tip"),
                        "x_topic_id": x_info.get("topic_id"),
                        "x_label": x_info.get("label"),
                        "x_title": x_info.get("title"),
                        "x_obv": x_info.get("obv") if not time_axis else None,
                        "x_field": tx if (obv and not time_axis) else None,
                        "y_obv": obv,
                        "y_field": ty if obv else None,
                        "time_axis": time_axis,
                        "meaningY": item.get("meaningY") or None,
                        "unitX": item.get("unitX") or None,
                        "unitY": item.get("unitY") or None,
                        "zoomY": zoom,
                        "translationY": trans,
                        "type": item.get("type"),
                        "penWidth": item.get("penWidth"),
                        "available": bool(y_info["available"] and x_info["available"]),
                    }
                )
            available = any(s["available"] for s in series_list)
            xy = any(not s["time_axis"] for s in series_list)
            control_charts.append(
                {
                    "name": group.get("name") or f"图表 {cidx + 1}",
                    "description": str(group.get("description") or "").strip(),
                    "series": series_list,
                    "available": available,
                    "xy": xy,
                    "empty": not series_list,
                }
            )
        return {
            "fields": fields,
            "modules": modules,
            "presets": presets,
            "chart_groups": chart_groups,
            "control_charts": control_charts,
        }

    def chart_data(
        self,
        fields_req: list[object],
        *,
        start: float | None = None,
        end: float | None = None,
        max_points: int = 3000,
    ) -> dict:
        """按字段提取曲线数据；大序列按 M4（首/末/极值）降采样保留形状。"""
        if not isinstance(fields_req, list) or not fields_req:
            raise ValueError("请至少选择一个图表字段")
        if len(fields_req) > 12:
            raise ValueError("单次最多绘制 12 条曲线")
        max_points = max(100, min(20000, int(max_points)))
        mapping = get_mapping()
        series_out: list[dict] = []
        seen: set[str] = set()
        for req in fields_req:
            obv: dict[str, str] | None = None
            obv_field = ""
            req_key: str | None = None
            if isinstance(req, str):
                schema, ci, field_title = self.resolve_field(title=req)
            elif isinstance(req, dict) and isinstance(req.get("obv"), dict):
                obv = self.normalize_obv(req.get("obv"))
                obv_field = str(
                    req.get("label") or req.get("field") or req.get("title") or ""
                ).strip()
                if not obv or not obv_field:
                    raise ValueError("图表观测字段参数格式错误")
                tag = f"{obv.get('tag', '')}/{obv.get('gorl', '')}/{obv.get('porv', '')}"
                field_title = str(req.get("title") or f"观测[{tag}].{obv_field}")
                req_key = str(req.get("key") or self.obv_key(obv, obv_field))
                schema = None  # type: ignore[assignment]
                ci = -1
            elif isinstance(req, dict):
                schema, ci, field_title = self.resolve_field(
                    title=req.get("title"),
                    topic_id=req.get("topic_id"),
                    label=req.get("label"),
                )
            else:
                raise ValueError("图表字段参数格式错误")
            dedupe_key = req_key if obv is not None else field_title
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            if obv is not None:
                raw_points = self.obv_field_series(obv, obv_field)
                if not raw_points and not self._obv_schemas([obv_field]):
                    raise ValueError(f"日志中不存在观测字段：{field_title}")
            else:
                ltypes = self._label_types(schema)
                ch = ltypes[ci] if ci < len(ltypes) else ""
                if ch in ("c", "Z", ""):
                    raise ValueError(f"字段 {field_title} 不是数值类型，无法绘制曲线")
                raw_points = self.field_series(schema, ci)
            points: list[tuple[float, float]] = []
            for _gi, t, v in raw_points:
                if t is None:
                    continue
                if start is not None and t < start:
                    continue
                if end is not None and t > end:
                    continue
                points.append((t, v))
            total = len(points)
            shown = _downsample_m4(points, max_points)
            if obv is not None:
                info = {
                    "tip": req.get("tip") if isinstance(req, dict) else None,
                    "module": "融合定位库",
                    "type": None,
                    "unit": req.get("unit") if isinstance(req, dict) else None,
                }
                spec = None
                value_labels = None
                step = False
                raw_title = field_title
                key_field = req_key
            else:
                info = self.field_info(schema.id)[ci]
                spec = mapping.fields.get(field_title)
                value_labels = None
                if info.get("has_translation"):
                    labels: dict[str, str] = {}
                    for _t, v in points:
                        label_key = _label_key(v)
                        if label_key in labels:
                            continue
                        if len(labels) >= 128:
                            break
                        text = mapping.translate_value(field_title, v)
                        if text is not None:
                            labels[label_key] = text
                    value_labels = labels or None
                step = bool(
                    spec
                    and (
                        spec.special_state_type
                        or spec.type in TRANSLATED_EVENT_TYPES
                    )
                )
                raw_title = f"{schema.name}_{schema.labels[ci]}"
                key_field = f"{schema.id}:{schema.labels[ci]}"
            vals = [v for _, v in points]
            series_out.append(
                {
                    "key": key_field,
                    "title": field_title,
                    "raw_title": raw_title,
                    "topic_id": None if obv is not None else schema.id,
                    "topic_id_hex": None if obv is not None else f"0x{schema.id:04x}",
                    "topic_name": "flc_in_obv" if obv is not None else schema.name,
                    "label": obv_field if obv is not None else schema.labels[ci],
                    "obv": obv,
                    "tip": info.get("tip"),
                    "module": info.get("module"),
                    "type": info.get("type"),
                    "unit": info.get("unit"),
                    "step": step,
                    "points": [[round(t, 4), _json_safe(v)] for t, v in shown],
                    "total": total,
                    "downsampled": len(shown) < total,
                    "min": min(vals) if vals else None,
                    "max": max(vals) if vals else None,
                    "value_labels": value_labels,
                }
            )
        return {
            "duration": round(self.duration, 3),
            "wall_start_ms": self.wall_start_ms,
            "range": {"start": start, "end": end},
            "max_points": max_points,
            "series": series_out,
        }

    @staticmethod
    def _match_xy_time(
        xs: list[tuple[float, float]], ys: list[tuple[float, float]]
    ) -> list[tuple[float, float, float]]:
        raw_pts: list[tuple[float, float, float]] = []
        j = 0
        for tx, vx in xs:
            while j + 1 < len(ys) and abs(ys[j + 1][0] - tx) <= abs(ys[j][0] - tx):
                j += 1
            if ys and abs(ys[j][0] - tx) <= 0.05:
                raw_pts.append((vx, ys[j][1], tx))
        return raw_pts

    def _xy_time_series(
        self, req: dict, *, fallback_title: str
    ) -> tuple[list[tuple[float, float]], str, str | None]:
        """提取一个 XY 轴的时间序列；支持普通字段或带 obv 过滤的观测字段。"""
        obv = self.normalize_obv(req.get("obv")) if req.get("obv") is not None else None
        if obv is not None:
            field = str(req.get("label") or req.get("field") or req.get("title") or "").strip()
            if not field or not self._obv_schemas([field]):
                raise ValueError(f"日志中不存在观测字段：{field or fallback_title}")
            tag = f"{obv.get('tag', '')}/{obv.get('gorl', '')}/{obv.get('porv', '')}"
            title = str(req.get("title") or f"观测[{tag}].{field}")
            series = [
                (t, v)
                for _gi, t, v in self.obv_field_series(obv, field)
                if t is not None
            ]
            return series, title, None
        sx, cix, x_title = self.resolve_field(
            title=req.get("title"),
            topic_id=req.get("topic_id"),
            label=req.get("label"),
        )
        xt = self._label_types(sx)
        if (xt[cix] if cix < len(xt) else "") in ("c", "Z", ""):
            raise ValueError("XY 轨迹字段必须是数值类型")
        series = [
            (t, v)
            for _i, t, v in self.field_series(sx, cix)
            if t is not None
        ]
        return series, x_title, sx.id

    def xy_chart_data(
        self,
        pairs: list[object],
        *,
        max_points: int = 3000,
    ) -> dict:
        """按 X/Y 字段对提取轨迹曲线（用于 RCU 控制图表中的 XY 图）。"""
        if not isinstance(pairs, list) or not pairs:
            raise ValueError("请至少选择一个 XY 轨迹")
        if len(pairs) > 6:
            raise ValueError("单次最多绘制 6 条 XY 轨迹")
        max_points = max(100, min(20000, int(max_points)))
        out: list[dict] = []
        for idx, req in enumerate(pairs):
            if not isinstance(req, dict):
                raise ValueError("XY 轨迹参数格式错误")
            xreq = req.get("x") if isinstance(req.get("x"), dict) else {}
            yreq = req.get("y") if isinstance(req.get("y"), dict) else {}
            if not (xreq or yreq):
                xreq, yreq = req, req
            x_obv = self.normalize_obv(xreq.get("obv")) if xreq.get("obv") is not None else None
            y_obv = self.normalize_obv(yreq.get("obv")) if yreq.get("obv") is not None else None
            tip: str | None = None
            if x_obv is not None or y_obv is not None:
                x_field = str(
                    xreq.get("label") or xreq.get("field") or xreq.get("title") or ""
                ).strip()
                y_field = str(
                    yreq.get("label") or yreq.get("field") or yreq.get("title") or ""
                ).strip()
                if x_obv is not None and y_obv is not None and x_obv == y_obv:
                    if not x_field or not y_field or not self._obv_schemas([x_field, y_field]):
                        raise ValueError("日志中不存在该观测轨迹字段")
                    tag = f"{x_obv.get('tag', '')}/{x_obv.get('gorl', '')}/{x_obv.get('porv', '')}"
                    x_title = str(xreq.get("title") or f"观测[{tag}].{x_field}")
                    y_title = str(yreq.get("title") or f"观测[{tag}].{y_field}")
                    raw_pts = [
                        (fx, fy, t)
                        for _gi, t, fx, fy in self.obv_pose_series(
                            x_obv, x_field, y_field
                        )
                    ]
                else:
                    xs, x_title, _ = self._xy_time_series(xreq, fallback_title=req.get("x_title") or "X")
                    ys, y_title, _ = self._xy_time_series(yreq, fallback_title=req.get("y_title") or "Y")
                    raw_pts = self._match_xy_time(xs, ys)
                tip = str(req.get("tip") or "").strip() or None
            else:
                sx, cix, x_title = self.resolve_field(
                    title=xreq.get("title"),
                    topic_id=xreq.get("topic_id"),
                    label=xreq.get("label"),
                )
                sy, ciy, y_title = self.resolve_field(
                    title=yreq.get("title"),
                    topic_id=yreq.get("topic_id"),
                    label=yreq.get("label"),
                )
                xt = self._label_types(sx)
                yt = self._label_types(sy)
                if (xt[cix] if cix < len(xt) else "") in ("c", "Z", "") or (
                    yt[ciy] if ciy < len(yt) else ""
                ) in ("c", "Z", ""):
                    raise ValueError("XY 轨迹字段必须是数值类型")
                raw_pts: list[tuple[float, float, float | None]] = []
                if sx.id == sy.id:
                    labels = sx.labels
                    lix = labels[cix]
                    liy = labels[ciy]
                    for raw_i in self.topic_indices(sx.id):
                        gi = int(raw_i)
                        row = dict(zip(labels, self.decode_row(gi, sx)))
                        xv, yv = row.get(lix), row.get(liy)
                        if isinstance(xv, bool) or isinstance(yv, bool):
                            continue
                        if not isinstance(xv, (int, float)) or not isinstance(yv, (int, float)):
                            continue
                        fx, fy = float(xv), float(yv)
                        if not (math.isfinite(fx) and math.isfinite(fy)):
                            continue
                        raw_pts.append((fx, fy, self.time_at(gi)))
                else:
                    xs = [
                        (t, v)
                        for _i, t, v in self.field_series(sx, cix)
                        if t is not None
                    ]
                    ys = [
                        (t, v)
                        for _i, t, v in self.field_series(sy, ciy)
                        if t is not None
                    ]
                    raw_pts = self._match_xy_time(xs, ys)
                fi = self.field_info(sy.id)[ciy]
                tip = fi.get("tip")
            total = len(raw_pts)
            if total > max_points:
                step = max(1, math.ceil(total / max_points))
                shown = raw_pts[::step]
                if shown and shown[-1] is not raw_pts[-1]:
                    shown.append(raw_pts[-1])
            else:
                shown = raw_pts
            name = req.get("name") or tip or y_title
            out.append(
                {
                    "title": f"{x_title} / {y_title}",
                    "x_title": x_title,
                    "y_title": y_title,
                    "name": name,
                    "tip": tip,
                    "unit": req.get("unit") or "",
                    "unit_x": req.get("unit_x") or "",
                    "unit_y": req.get("unit_y") or "",
                    "points": [
                        [round(x, 4), round(y, 4)] + ([] if t is None else [round(t, 4)])
                        for x, y, t in shown
                    ],
                    "total": total,
                    "downsampled": len(shown) < total,
                    "x_min": min((p[0] for p in shown), default=None),
                    "x_max": max((p[0] for p in shown), default=None),
                    "y_min": min((p[1] for p in shown), default=None),
                    "y_max": max((p[1] for p in shown), default=None),
                }
            )
        return {
            "mode": "xy",
            "duration": round(self.duration, 3),
            "wall_start_ms": self.wall_start_ms,
            "max_points": max_points,
            "series": out,
        }

    # ---- 时间线（值变化事件） ---------------------------------------------
    def _ensure_timeline(self) -> tuple[list[dict], Counter, Counter]:
        if self._timeline_cache is not None:
            return self._timeline_cache
        with self._timeline_lock:
            if self._timeline_cache is not None:
                return self._timeline_cache
            mapping = get_mapping()
            events: list[dict] = []
            for s in sorted(self.schemas.values(), key=lambda x: x.id):
                labels = s.labels
                if s.name == "decs_oup_sta" and "sta_cod[0]" in labels and "rsn_str" in labels:
                    prev_key: tuple | None = None
                    for raw_i in self.topic_indices(s.id):
                        gi = int(raw_i)
                        d = dict(zip(labels, self.decode_row(gi, s)))
                        main = d.get("sta_cod[0]")
                        sub = d.get("sta_cod[1]")
                        rsn_code = d.get("rsn_cod[2]")
                        rsn_str = str(d.get("rsn_str") or "").strip()
                        state_name = decision_state_name(main, sub) or str(d.get("sta_str") or "").strip()
                        if not state_name:
                            state_name = str(main)
                        display = f"{state_name} · {rsn_str}" if rsn_str else state_name
                        level = decision_state_level(main, rsn_str, rsn_code)
                        key = (main, sub, display, level)
                        if key == prev_key:
                            continue
                        prev_key = key
                        t = self.time_at(gi)
                        wall_ms = None
                        if self.wall_start_ms is not None and t is not None:
                            wall_ms = round(self.wall_start_ms + t * 1000.0, 3)
                        advice = None
                        try:
                            rc = int(float(rsn_code)) if rsn_code not in (None, "") else None
                        except (TypeError, ValueError):
                            rc = None
                        if rc in (1301, -1301, 1402):
                            advice = algorithm_alarm_advice(rc, "DAP")
                        events.append(
                            {
                                "t": None if t is None else round(t, 3),
                                "wall_ms": wall_ms,
                                "module": "决策",
                                "title": "decs_oup_sta_decision",
                                "topic": s.name,
                                "topic_id": s.id,
                                "label": "sta_cod[0]",
                                "tip": "决策状态",
                                "type": "decision_state",
                                "level": level,
                                "value": _json_safe(main),
                                "sta_str": display,
                                "advice": advice,
                            }
                        )
                    continue
                mapped_cols: list[tuple[int, str, object]] = []
                for ci, label in enumerate(labels):
                    title = self._field_title(s, label)
                    spec = mapping.fields.get(title)
                    if (
                        spec is None
                        or spec.type in ("tip_tr", "", "key")
                        or (spec.item or {}).get("no_event")
                        or title == "flc_out_alarm0"
                        or title.endswith(".last_error_code")
                    ):
                        continue
                    mapped_cols.append((ci, title, spec))
                if not mapped_cols:
                    continue
                prev: dict[int, object] = {}
                for raw_i in self.topic_indices(s.id):
                    gi = int(raw_i)
                    vals = self.decode_row(gi, s)
                    t = self.time_at(gi)
                    for ci, title, spec in mapped_cols:
                        v = vals[ci]
                        if ci in prev and _same_value(prev[ci], v):
                            continue
                        prev[ci] = v
                        resolved = mapping.resolve_event(spec, v)
                        tip = resolved.tip or mapping.get_title_tip(title) or spec.raw_tip
                        level = resolved.level or "normal"
                        text = resolved.sta_str
                        if not text:
                            if level == "normal":
                                continue
                            text = f"{tip or title}：{_json_safe(v)}"
                        wall_ms = None
                        if self.wall_start_ms is not None and t is not None:
                            wall_ms = round(self.wall_start_ms + t * 1000.0, 3)
                        events.append(
                            {
                                "t": None if t is None else round(t, 3),
                                "wall_ms": wall_ms,
                                "module": spec.module,
                                "title": title,
                                "topic": s.name,
                                "topic_id": s.id,
                                "label": labels[ci],
                                "tip": tip,
                                "type": spec.type,
                                "level": level,
                                "value": _json_safe(v),
                                "sta_str": text,
                                "advice": resolved.advice,
                            }
                        )
            events.sort(key=lambda e: (e["t"] is None, e["t"] if e["t"] is not None else 0.0))
            for i, ev in enumerate(events):
                ev["seq"] = i
            modules = Counter(ev["module"] for ev in events)
            levels = Counter(ev["level"] for ev in events)
            self._timeline_cache = (events, modules, levels)
            return self._timeline_cache

    @staticmethod
    def _timeline_display_tip(module: object, tip: object, fallback: object) -> str:
        """状态时间线泳道短名称：去掉模块前缀和说明书括号说明。"""
        text = str(tip or "").strip()
        prefix = f"{module}-" if module else ""
        if prefix and text.startswith(prefix):
            text = text[len(prefix):].strip()
        for mark in ("（", "("):
            pos = text.find(mark)
            if pos > 0:
                text = text[:pos].rstrip()
                break
        return text or str(fallback or module or "").strip()

    def _build_timeline_lanes(self, events: list[dict]) -> tuple[list[dict], int]:
        grouped: "dict[str, dict]" = {}
        order: list[str] = []
        for ev in events:
            key = f"{ev['topic_id']}:{ev['label']}:{ev['title']}"
            lane = grouped.get(key)
            if lane is None:
                lane = {
                    "key": key,
                    "module": ev.get("module") or "其他",
                    "tip": self._timeline_display_tip(
                        ev.get("module"), ev.get("tip"), ev.get("title")
                    ),
                    "tip_full": ev.get("tip") or ev.get("title"),
                    "title": ev.get("title"),
                    "topic_id": ev.get("topic_id"),
                    "topic": ev.get("topic"),
                    "label": ev.get("label"),
                    "type": ev.get("type"),
                    "_evs": [],
                }
                grouped[key] = lane
                order.append(key)
            lane["_evs"].append(ev)
        duration = max(0.0, float(self.duration or 0.0))
        lanes: list[dict] = []
        for key in order:
            lane = grouped[key]
            evs = lane.pop("_evs")
            segments: list[dict] = []
            for i, ev in enumerate(evs):
                start = 0.0 if ev["t"] is None else float(ev["t"])
                end = duration
                if i + 1 < len(evs) and evs[i + 1]["t"] is not None:
                    end = float(evs[i + 1]["t"])
                if end <= start:
                    continue
                level = ev.get("level") or "normal"
                segments.append(
                    {
                        "start": round(start, 3),
                        "end": round(end, 3),
                        "value": ev.get("value"),
                        "text": ev.get("sta_str") or ev.get("tip") or str(ev.get("value")),
                        "level": level,
                        "advice": ev.get("advice"),
                        "initial": i == 0 and start <= 0.001,
                    }
                )
            if not segments:
                continue
            alert_count = sum(1 for seg in segments if seg["level"] in ("alarm", "error"))
            lane["segments"] = segments
            lane["alert_count"] = alert_count
            lane["has_alert"] = alert_count > 0
            lanes.append(lane)
        lanes.sort(
            key=lambda l: (
                0 if l["has_alert"] else 1,
                l["module"],
                l["tip"] or "",
            )
        )
        total = len(lanes)
        if len(lanes) > 120:
            lanes = lanes[:120]
        return lanes, total

    def _build_timeline_alerts(self, lanes: list[dict], level: str | None = None) -> list[dict]:
        alerts: list[dict] = []
        seen: set[tuple] = set()
        for lane in lanes:
            for seg in lane["segments"]:
                lv = seg["level"]
                if lv not in ("alarm", "error"):
                    continue
                if level and lv != level:
                    continue
                if seg["end"] <= seg["start"]:
                    continue
                dedupe_key = (
                    lane["key"],
                    seg["start"],
                    seg["end"],
                    lv,
                    seg["text"],
                )
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                alerts.append(
                    {
                        "t": seg["start"],
                        "end": seg["end"],
                        "duration": round(seg["end"] - seg["start"], 3),
                        "level": lv,
                        "module": lane["module"],
                        "tip": lane["tip"],
                        "title": lane["title"],
                        "topic_id": lane["topic_id"],
                        "topic": lane["topic"],
                        "label": lane["label"],
                        "type": lane["type"],
                        "value": seg["value"],
                        "text": seg["text"],
                        "advice": seg.get("advice"),
                        "initial": bool(seg.get("initial")),
                        "lane_key": lane["key"],
                        "start": seg["start"],
                    }
                )
        alerts.sort(key=lambda a: (a["t"], 0 if a["level"] == "error" else 1))
        return alerts

    @staticmethod
    def _group_timeline_alerts(alerts: list[dict]) -> list[dict]:
        groups: dict[tuple, dict] = {}
        for a in alerts:
            key = (a["module"], a["tip"], a["text"], a["level"])
            g = groups.get(key)
            if g is None:
                g = {
                    "module": a["module"],
                    "tip": a["tip"],
                    "title": a["title"],
                    "topic_id": a["topic_id"],
                    "topic": a["topic"],
                    "text": a["text"],
                    "level": a["level"],
                    "advice": a.get("advice"),
                    "count": 0,
                    "total_duration": 0.0,
                    "t": a["t"],
                    "first_t": a["t"],
                    "last_end": a["end"],
                    "last_t": a["t"],
                    "initial": False,
                    "lane_key": a.get("lane_key"),
                    "occurrences": [],
                    "_occurrence_count": 0,
                }
                groups[key] = g
            g["count"] += 1
            g["total_duration"] += a["duration"]
            g["last_end"] = max(g["last_end"], a["end"])
            g["last_t"] = max(g["last_t"], a["t"])
            g["initial"] = g["initial"] or bool(a.get("initial"))
            if not g.get("advice") and a.get("advice"):
                g["advice"] = a["advice"]
            g["_occurrence_count"] += 1
            if len(g["occurrences"]) < 30:
                g["occurrences"].append(
                    {
                        "t": a["t"],
                        "end": a["end"],
                        "duration": a["duration"],
                        "initial": a["initial"],
                    }
                )
        out = list(groups.values())
        for g in out:
            g["total_duration"] = round(g["total_duration"], 3)
            g["occurrences_truncated"] = g["_occurrence_count"] > len(g["occurrences"])
            g.pop("_occurrence_count", None)
        out.sort(key=lambda g: (g["first_t"], 0 if g["level"] == "error" else 1))
        return out

    def timeline_page(
        self,
        *,
        module: str | None = None,
        level: str | None = None,
        keyword: str | None = None,
        topic_id: int | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> dict:
        events, modules, levels = self._ensure_timeline()
        filtered = events
        if module:
            filtered = [e for e in filtered if e["module"] == module]
        if topic_id is not None:
            filtered = [e for e in filtered if e["topic_id"] == int(topic_id)]
        kws = [k.lower() for k in (keyword or "").split() if k]
        if kws:
            def _match(e: dict) -> bool:
                hay = " ".join(
                    str(x)
                    for x in (
                        e.get("module"),
                        e.get("title"),
                        e.get("topic"),
                        e.get("label"),
                        e.get("tip"),
                        e.get("sta_str"),
                        e.get("level"),
                        e.get("value"),
                        e.get("advice"),
                    )
                    if x is not None
                ).lower()
                return all(k in hay for k in kws)

            filtered = [e for e in filtered if _match(e)]
        lanes, lanes_total = self._build_timeline_lanes(filtered)
        alerts = self._build_timeline_alerts(lanes, level)
        if level:
            lanes = [
                lane
                for lane in lanes
                if any(seg["level"] == level for seg in lane["segments"])
            ]
        mod_stats: dict[str, dict] = {}
        for lane in lanes:
            st = mod_stats.setdefault(
                lane["module"], {"module": lane["module"], "count": 0, "lanes": 0, "alerts": 0}
            )
            st["lanes"] += 1
            st["count"] += len(lane["segments"])
            st["alerts"] += lane.get("alert_count", 0)
        module_list = sorted(mod_stats.values(), key=lambda m: (-m["alerts"], -m["lanes"], m["module"]))
        events_filtered = filtered
        if level:
            events_filtered = [e for e in events_filtered if e["level"] == level]
        offset = max(0, offset)
        limit = max(1, min(1000, limit))
        error_count = sum(1 for a in alerts if a["level"] == "error")
        alarm_count = sum(1 for a in alerts if a["level"] == "alarm")
        alert_groups = self._group_timeline_alerts(alerts)
        alerts_out = alerts[:1000]
        return {
            "total": len(events_filtered),
            "all_total": len(events),
            "offset": offset,
            "limit": limit,
            "events": events_filtered[offset:offset + limit],
            "modules": module_list,
            "event_modules": [{"module": m, "count": n} for m, n in modules.most_common()],
            "levels": [{"level": lv, "count": n} for lv, n in levels.most_common()],
            "alert_summary": {
                "total": len(alerts),
                "error": error_count,
                "alarm": alarm_count,
            },
            "lanes": lanes,
            "lanes_total": lanes_total,
            "alerts": alerts_out,
            "alerts_total": len(alerts),
            "alerts_truncated": len(alerts) > len(alerts_out),
            "alert_groups": alert_groups,
            "alert_groups_total": len(alert_groups),
            "duration": round(self.duration, 3),
            "wall_start_ms": self.wall_start_ms,
        }

    # ---- 数据分析 ---------------------------------------------------------
    def field_series(self, schema: Schema, col_idx: int) -> list[tuple[int, float | None, float]]:
        ltypes = self._label_types(schema)
        ch = ltypes[col_idx] if col_idx < len(ltypes) else ""
        if ch in ("c", "Z", ""):
            raise ValueError("该字段不是数值类型，无法进行数据分析")
        out: list[tuple[int, float | None, float]] = []
        for raw_i in self.topic_indices(schema.id):
            gi = int(raw_i)
            v = self.decode_row(gi, schema)[col_idx]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            fv = float(v)
            if not math.isfinite(fv):
                continue
            out.append((gi, self.time_at(gi), fv))
        return out

    def presets(self) -> list[dict]:
        return self.field_catalog(numeric_only=True)["presets"]

    def analyze_field(
        self,
        *,
        func: str = "数据统计",
        title: str | None = None,
        topic_id: int | None = None,
        label: str | None = None,
        threshold: float | None = None,
        interval: float | None = None,
        preset: str | None = None,
    ) -> dict:
        preset_info: dict | None = None
        if preset:
            matches = [p for p in self.presets() if p["name"] == preset]
            if not matches:
                raise ValueError(f"未知分析预设：{preset}")
            preset_info = matches[0]
            if not preset_info["available"]:
                raise ValueError(f"当前日志中不存在预设字段：{preset_info.get('data_name')}")
            topic_id = preset_info["topic_id"]
            label = preset_info["label"]
            kwargs = preset_info.get("kwargs") or {}
            if threshold is None and "threshold" in kwargs:
                threshold = kwargs["threshold"]
            if interval is None and "sample_interval" in kwargs:
                interval = kwargs["sample_interval"]
            if func in ("", None):
                func = preset_info.get("default_func") or "数据统计"
        schema, ci, field_title = self.resolve_field(
            title=title, topic_id=topic_id, label=label
        )
        series = self.field_series(schema, ci)
        norm_func = _FUNC_ALIASES.get(func)
        if norm_func is None:
            raise ValueError(f"不支持的分析函数：{func}")
        values = [v for _, _, v in series]
        stats = _series_stats(values)

        result: dict
        params: dict
        if norm_func == "stats":
            params = {}
            result = dict(stats)
        elif norm_func == "over":
            th = 2000.0 if threshold is None else float(threshold)
            params = {"threshold": th}
            over_idx = next((i for i, v in enumerate(values) if v >= th), -1)
            matches = [
                _series_point(i, series[i], self.wall_start_ms)
                for i, v in enumerate(values)
                if v >= th
            ]
            max_point = None
            if series:
                mi = max(range(len(series)), key=lambda i: series[i][2])
                max_point = _series_point(mi, series[mi], self.wall_start_ms)
            result = {
                "index": over_idx,
                "count": len(matches),
                "first": matches[0] if matches else None,
                "samples": matches[:50],
                "max": max_point,
                "threshold": th,
            }
        else:
            th = 2000.0 if threshold is None else float(threshold)
            dt = 0.01 if interval is None else float(interval)
            if dt <= 0:
                raise ValueError("采样间隔必须大于 0")
            params = {"threshold": th, "sample_interval": dt}
            acc = 0.0
            cross_idx = -1
            for i, v in enumerate(values):
                acc += v * dt
                if acc > th:
                    cross_idx = i
                    break
            total_acc = sum(values) * dt
            result = {
                "index": cross_idx,
                "first": (
                    _series_point(cross_idx, series[cross_idx], self.wall_start_ms, integral=acc)
                    if cross_idx >= 0
                    else None
                ),
                "integral_total": total_acc,
                "threshold": th,
                "sample_interval": dt,
            }
        info = self.field_info(schema.id)[ci]
        return {
            "field": {
                "topic_id": schema.id,
                "topic_id_hex": f"0x{schema.id:04x}",
                "topic_name": schema.name,
                "label": schema.labels[ci],
                "title": field_title,
                "tip": info.get("tip"),
                "module": info.get("module"),
                "type": info.get("type"),
                "unit": info.get("unit"),
                "count": len(series),
            },
            "func": func,
            "func_norm": norm_func,
            "params": params,
            "stats": stats,
            "result": result,
            "preset": preset_info["name"] if preset_info else None,
        }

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
            items.append(self.topic_meta(s.id))
        items.sort(key=lambda x: (-x["count"], x["id"]))
        return items

    def topic_meta(self, sid: int) -> dict:
        s = self.schema(sid)
        meta = s.meta()
        meta["count"] = self.topic_count(sid)
        meta["topic_title"] = get_title_translations().topic_title(s.name)
        info = self.field_info(sid)
        meta["field_info"] = info
        meta["mapped_count"] = sum(1 for f in info if f["mapped"])
        meta["labeled_count"] = sum(1 for f in info if f["labeled"])
        meta["event_field_count"] = sum(1 for f in info if f["event"])
        return meta

    # ---- 数据分页 / 导出 --------------------------------------------------
    def rows_page(
        self,
        sid: int,
        offset: int = 0,
        limit: int = 100,
        order: str = "asc",
        translate: bool = False,
    ) -> dict:
        s = self.schema(sid)
        idx = self.topic_indices(sid)
        total = int(len(idx))
        if order == "desc":
            idx = idx[::-1]
        offset = max(0, offset)
        limit = max(1, min(1000, limit))
        page = idx[offset:offset + limit]
        info = self.topic_meta(sid)
        mapping = get_mapping() if translate else None
        rows = []
        for raw_i in page:
            i = int(raw_i)
            raw_vals = self.decode_row(i, s)
            vals = [_json_safe(v) for v in raw_vals]
            row = {"index": i, "t": self.time_at(i), "values": vals}
            if translate:
                translated: list[str | None] = []
                for ci, fi in enumerate(info["field_info"]):
                    if fi["has_translation"]:
                        translated.append(mapping.translate_value(fi["title"], raw_vals[ci]))
                    else:
                        translated.append(None)
                row["translated"] = translated
            rows.append(row)
        return {
            "topic": info,
            "columns": s.labels,
            "column_info": info["field_info"],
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
            "manual": {},
            "manual_findings": [],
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

        manual = run_doc_checks(self)
        out["manual"] = manual
        out["manual_findings"] = manual.get("findings") or []
        return out

    def manual_checks(self) -> dict:
        """按《RCD 日志解析说明书》返回设备自检结果。"""
        return run_doc_checks(self)


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #

def _json_safe(v: object) -> object:
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _label_key(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return str(value)


def _downsample_m4(
    points: list[tuple[float, float]], max_points: int
) -> list[tuple[float, float]]:
    """M4 降采样：每个分桶保留首、末、最小、最大点，保留尖峰形状。"""
    n = len(points)
    if n <= max_points:
        return points
    buckets = max(1, max_points // 4)
    out: list[tuple[float, float]] = []
    for b in range(buckets):
        s = b * n // buckets
        e = (b + 1) * n // buckets
        if s >= e:
            continue
        seg = points[s:e]
        imin = min(range(len(seg)), key=lambda i: seg[i][1])
        imax = max(range(len(seg)), key=lambda i: seg[i][1])
        for i in sorted({0, imin, imax, len(seg) - 1}):
            out.append(seg[i])
    return out


def _same_value(a: object, b: object) -> bool:
    if a == b:
        return True
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return False


_FUNC_ALIASES = {
    "数据统计": "stats",
    "统计": "stats",
    "stats": "stats",
    "data_stats": "stats",
    "过载检测": "over",
    "过载": "over",
    "over_check": "over",
    "over": "over",
    "积分过流": "integral",
    "integral_overcurrent": "integral",
    "integral": "integral",
}


def _parse_preset_kwargs(entries: object) -> dict:
    kwargs: dict = {}
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, (list, tuple)):
        return kwargs
    for entry in entries:
        if isinstance(entry, dict):
            kwargs.update(entry)
            continue
        text = str(entry).strip()
        try:
            value = ast.literal_eval(text)
        except (ValueError, SyntaxError):
            try:
                value = json.loads(text)
            except Exception:
                continue
        if isinstance(value, dict):
            kwargs.update(value)
    return kwargs


def _series_stats(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "total": 0.0, "minimum": None, "maximum": None, "average": None}
    total = sum(values)
    return {
        "count": len(values),
        "total": total,
        "minimum": min(values),
        "maximum": max(values),
        "average": total / len(values),
    }


def _series_point(
    index: int,
    point: tuple[int, float | None, float],
    wall_start_ms: float | None,
    *,
    integral: float | None = None,
) -> dict:
    record_index, t, value = point
    wall_ms = None
    if wall_start_ms is not None and t is not None:
        wall_ms = round(wall_start_ms + t * 1000.0, 3)
    out = {
        "index": index,
        "record_index": record_index,
        "t": None if t is None else round(t, 3),
        "wall_ms": wall_ms,
        "value": value,
    }
    if integral is not None:
        out["integral"] = integral
    return out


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
    # 用紧凑 array 累积，避免几十万条记录各占一个 Python int 造成内存峰值
    view = memoryview(log._stream)
    n_stream = len(log._stream)
    use_u32 = n_stream <= 0xFFFFFFFF
    ids = array("H")
    offsets = array("I" if use_u32 else "Q")
    pos = 0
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
    log._rec_ids = np.frombuffer(ids, dtype=np.uint16)
    log._rec_offsets = np.frombuffer(offsets, dtype=np.uint32 if use_u32 else np.uint64)

    # 时间轴：time topic (Q ts, 毫秒)
    time_schema = next(
        (s for s in log.schemas.values() if s.name == "time" and s.layout == "Q"), None
    )
    n = len(ids)
    log._times = np.full(n, np.nan, dtype=np.float64)
    if time_schema is not None and n:
        ts_raw = np.full(n, -1, dtype=np.int64)
        for i in log.topic_indices(time_schema.id):
            ii = int(i)
            pl = log.payload_at(ii, time_schema)
            if len(pl) >= 8:
                ts_raw[ii] = struct.unpack_from("<Q", pl, 0)[0]
        np.maximum.accumulate(ts_raw, out=ts_raw)
        first = next((int(v) for v in ts_raw if v >= 0), None)
        if first is not None:
            times = np.zeros(n, dtype=np.float64)
            valid = ts_raw >= 0
            times[valid] = (ts_raw[valid] - first) / 1000.0
            log._times = times
            stamps = ts_raw[ts_raw >= 0]
            log.time_start_ms = int(stamps[0]) if len(stamps) else None
            log.time_end_ms = int(stamps[-1]) if len(stamps) else None
            tvalid = times[~np.isnan(times)]
            log.duration = float(tvalid.max() - tvalid.min()) if len(tvalid) else 0.0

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