"""RCD 字段映射与状态翻译（移植自 rcd_analyzer）。

数据来源：
- ``rcd_data/analysis_info.json``：按 ``level1 x level2`` 展开的字段模板（标题、中文说明、翻译类型）；
- ``rcd_data/state_map.json``：状态 / 错误码 / 位图的文本含义；
- ``rcd_data/config.json``：数据分析预设（``data_analysis``）。

与 rcd_analyzer 保持一致的行为：``key_map`` / ``key_err`` / ``key`` / ``key_err_map`` /
``stu_gantry_err_map_v1`` 事件翻译、``stu_gantry`` 打包状态、掩码查询与动作名替换。
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Callable, Iterable

from util.codec.rcd_doc import (
    DOC_EXTRA_ITEMS,
    resolve_doc_bits as _resolve_doc_bits,
    resolve_doc_enum as _resolve_doc_enum,
)

DATA_DIR = Path(__file__).resolve().parent / "rcd_data"
DEFAULT_ANALYSIS_INFO_PATH = DATA_DIR / "analysis_info.json"
DEFAULT_STATE_MAP_PATH = DATA_DIR / "state_map.json"
DEFAULT_CONFIG_PATH = DATA_DIR / "config.json"
DEFAULT_TITLE_TRANSLATIONS_PATH = DATA_DIR / "title_translations.json"
DEFAULT_CONTROL_CHART_PATH = DATA_DIR / "control_chart.json"
DEFAULT_DIGIT_MEAN_PATH = DATA_DIR / "digit_mean.json"
DEFAULT_WARNINGS_PATH = DATA_DIR / "warnings.json"


def _key_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a) == str(b)


class StateMap:
    """state_map.json 的只读包装，提供路径解析与列表条目查询。"""

    def __init__(self, data: dict[str, Any] | None = None):
        self.data: dict[str, Any] = data or {}

    @classmethod
    def load(cls, path: str | Path | None = None) -> "StateMap":
        p = Path(path) if path is not None else DEFAULT_STATE_MAP_PATH
        with open(p, encoding="utf-8") as f:
            return cls(json.load(f))

    def resolve(self, path: str) -> Any:
        if not isinstance(path, str) or not path.startswith("$"):
            raise ValueError(f"unsupported state path: {path!r}")
        cur: Any = self.data
        for part in [p for p in path[1:].split(".") if p]:
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list):
                try:
                    cur = cur[int(part)]
                except (ValueError, IndexError):
                    return None
            else:
                return None
        return cur

    def query(self, path: str, key: Any, field: str = "str") -> list[Any]:
        node = self.resolve(path)
        if not isinstance(node, list):
            return []
        out: list[Any] = []
        for entry in node:
            if isinstance(entry, dict) and "key" in entry and _key_equal(entry["key"], key):
                if field in entry:
                    out.append(entry[field])
        return out

    def lookup(self, path: str, key: Any, field: str = "str") -> Any:
        res = self.query(path, key, field)
        return res[0] if res else None

    def lookup_str(self, path: str, key: Any, field: str = "str", default: str = "") -> str:
        res = self.query(path, key, field)
        if not res:
            return default
        value = res[0]
        return default if value is None else str(value)


@dataclass
class FieldSpec:
    module: str
    title: str
    type: str
    tip: str | None = None
    raw_tip: str | None = None
    org_tip: str | None = None
    level1: Any = "0"
    level2: Any = "0"
    title_by_index: str | None = None
    state_map_path: str | None = None
    bit_map_path: str | None = None
    state_map_mask: Any = None
    special_state_type: str | None = None
    stu_gantry_com_map_path: str | None = None
    stu_gantry_stc_map_path: str | None = None
    new_tip: str | None = None
    item: dict[str, Any] = dc_field(default_factory=dict, repr=False)

    @property
    def display_tip(self) -> str | None:
        return self.new_tip if self.new_tip is not None else self.tip


@dataclass
class ResolvedEvent:
    level: str | None = None
    sta_str: str | None = None
    tip: str | None = None
    advice: str | None = None


def _fmt_hex(value: Any) -> str:
    try:
        if hasattr(value, "is_integer") and value.is_integer():
            value = int(value)
        return "{:#X}".format(value)
    except (ValueError, TypeError):
        return str(value)


def _to_int(value: Any) -> int:
    return int(value)


def _mask_int(mask: Any) -> int:
    if isinstance(mask, int):
        return mask
    return int(str(mask), 0)


def _resolve_key_map(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    path = spec.state_map_path
    if not path:
        return ResolvedEvent()
    level = mapping.state_map.lookup(path, value, "level")
    text = mapping.state_map.lookup(path, value, "str")
    return ResolvedEvent(level=level, sta_str=None if text is None else str(text))


def _resolve_key_err(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    level = "error" if value else "normal"
    if not value:
        return ResolvedEvent(level=level)
    if spec.state_map_path:
        info = mapping.state_map.lookup_str(spec.state_map_path, value, "str")
        if info:
            return ResolvedEvent(level=level, sta_str=info)
    return ResolvedEvent(level=level, sta_str=_fmt_hex(value))


def _resolve_key(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    return ResolvedEvent(level="normal", sta_str="{}".format(value))


def _resolve_key_err_map(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    level = "error" if value else "normal"
    path = spec.state_map_path
    mask = _mask_int(spec.state_map_mask) if spec.state_map_mask is not None else 0xFFFFFFFF
    map_val = _to_int(value) & mask
    info = mapping.state_map.lookup_str(path, map_val, "str") if path else ""
    return ResolvedEvent(level=level, sta_str="{}{}".format(info, _fmt_hex(value)))


def _resolve_stu_gantry_err_map_v1(
    mapping: "RcdMapping", spec: FieldSpec, value: Any
) -> ResolvedEvent:
    v = _to_int(value)
    map_val = v & 0xFFFF
    mod = (v >> 24) & 0xFF
    level = "error" if value else "normal"
    text: str | None = None
    if mod == 96:
        info = mapping.state_map.lookup_str(spec.stu_gantry_com_map_path or "", map_val, "str")
        text = "管理模块{}:{:#X}".format(info, v)
    elif mod == 97:
        info = mapping.state_map.lookup_str(spec.stu_gantry_com_map_path or "", map_val, "str")
        text = "轨道部分{}:{:#X}".format(info, v)
    elif mod == 98:
        info = mapping.state_map.lookup_str(spec.stu_gantry_com_map_path or "", map_val, "str")
        text = "举升部分{}:{:#X}".format(info, v)
    elif mod == 99:
        info = mapping.state_map.lookup_str(spec.stu_gantry_stc_map_path or "", map_val, "str")
        text = "STC算法{}:{:#X}".format(info, v)
    return ResolvedEvent(level=level, sta_str=text)


def _special_stu_gantry(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> str | None:
    v = _to_int(value)
    mod = (v >> 24) & 0xFF
    map_val = v & 0xFFFF
    if mod in (96, 97, 98):
        suffix = {96: "管理模块", 97: "轨道", 98: "举升"}[mod]
        res = mapping.process_jsonpath(map_val, spec.stu_gantry_com_map_path, suffix)
    elif mod == 99:
        res = mapping.process_jsonpath(map_val, spec.stu_gantry_stc_map_path, "STC算法")
    else:
        return None
    return res[0] if res else None


def _resolve_algorithm_alarm(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    try:
        nonzero = int(value) != 0
    except (TypeError, ValueError):
        nonzero = bool(value)
    component = (spec.item or {}).get("warning_component") if isinstance(spec.item, dict) else None
    entry = lookup_algorithm_alarm(value, component)
    if not nonzero:
        return ResolvedEvent(level="normal")
    if entry is None:
        return ResolvedEvent(level="alarm", sta_str=_fmt_hex(value))
    return ResolvedEvent(
        level="alarm",
        sta_str=entry.get("name") or entry.get("meaning"),
        advice=entry.get("advice") or None,
    )


def _resolve_flc_alarm_mask(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    try:
        nonzero = int(value) != 0
    except (TypeError, ValueError):
        nonzero = bool(value)
    if not nonzero:
        return ResolvedEvent(level="normal")
    text = flc_alarm_mask_text(value)
    return ResolvedEvent(level="alarm", sta_str=text or _fmt_hex(value))


def _resolve_decision_state(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    name = decision_state_name(value)
    level = decision_state_level(value)
    if name:
        return ResolvedEvent(level=level, sta_str=name)
    if level == "normal":
        return ResolvedEvent(level=level)
    return ResolvedEvent(level=level, sta_str=str(value))


def _resolve_perception_code(mapping: "RcdMapping", spec: FieldSpec, value: Any) -> ResolvedEvent:
    try:
        nonzero = int(value) != 0
    except (TypeError, ValueError):
        nonzero = bool(value)
    if not nonzero:
        return ResolvedEvent(level="normal")
    entry = lookup_perception_code(value)
    if entry is None:
        return ResolvedEvent(level="error", sta_str=_fmt_hex(value))
    return ResolvedEvent(
        level="error",
        sta_str=entry.get("name") or entry.get("meaning"),
        advice=entry.get("advice") or None,
    )


BUILTIN_EVENT_RESOLVERS: dict[str, Callable[["RcdMapping", FieldSpec, Any], ResolvedEvent]] = {
    "key_map": _resolve_key_map,
    "key_err": _resolve_key_err,
    "key": _resolve_key,
    "key_err_map": _resolve_key_err_map,
    "stu_gantry_err_map_v1": _resolve_stu_gantry_err_map_v1,
    "algorithm_alarm": _resolve_algorithm_alarm,
    "flc_alarm_mask": _resolve_flc_alarm_mask,
    "decision_state": _resolve_decision_state,
    "perception_code": _resolve_perception_code,
    "doc_enum": _resolve_doc_enum,
    "doc_bits": _resolve_doc_bits,
}

_TRANSLATED_EVENT_TYPES = (
    "key_map",
    "key_err_map",
    "key_err",
    "stu_gantry_err_map_v1",
    "algorithm_alarm",
    "flc_alarm_mask",
    "decision_state",
    "perception_code",
    "doc_enum",
    "doc_bits",
)

TRANSLATED_EVENT_TYPES = frozenset(_TRANSLATED_EVENT_TYPES)

BUILTIN_STATE_RESOLVERS: dict[str, Callable[["RcdMapping", FieldSpec, Any], str | None]] = {
    "stu_gantry": _special_stu_gantry,
}


class RcdMapping:
    """字段映射注册表，等价并扩展 rcd_analyzer 的 ``RcdMapping``。"""

    def __init__(
        self,
        analysis_info: dict[str, Any] | None = None,
        state_map: StateMap | dict[str, Any] | None = None,
        *,
        analysis_info_path: str | Path | None = None,
        state_map_path: str | Path | None = None,
    ):
        if analysis_info is None:
            p = (
                Path(analysis_info_path)
                if analysis_info_path is not None
                else DEFAULT_ANALYSIS_INFO_PATH
            )
            with open(p, encoding="utf-8") as f:
                analysis_info = json.load(f)
        if isinstance(state_map, StateMap):
            self.state_map = state_map
        elif isinstance(state_map, dict):
            self.state_map = StateMap(state_map)
        else:
            self.state_map = StateMap.load(state_map_path)
        self.analysis_info: dict[str, Any] = analysis_info
        self.modules: dict[str, list[FieldSpec]] = {}
        self.fields: dict[str, FieldSpec] = {}
        self.event_resolvers = dict(BUILTIN_EVENT_RESOLVERS)
        self._state_resolvers = dict(BUILTIN_STATE_RESOLVERS)
        for module, items in self.analysis_info.get("rcd", {}).items():
            for item in items:
                self._register_item(module, item)

    def _register_item(self, module: str, item: dict[str, Any]) -> list[FieldSpec]:
        specs = self._expand_item(module, item)
        self.modules.setdefault(module, []).extend(specs)
        for spec in specs:
            if spec.tip is not None:
                self.fields[spec.title] = spec
                for alias in item.get("aliases") or []:
                    self.fields.setdefault(str(alias), spec)
        return specs

    @staticmethod
    def _expand_item(module: str, item: dict[str, Any]) -> list[FieldSpec]:
        level1_list = item.get("level1", ["0"])
        level2_list = item.get("level2", ["0"])
        idx1_list = item.get("level1_idx", list(range(50)))
        idx2_list = item.get("level2_idx", list(range(50)))
        specs: list[FieldSpec] = []
        for i1, l1 in enumerate(level1_list):
            for i2, l2 in enumerate(level2_list):
                args = [l1, l2]
                title = item["rcd_title"].format(args)
                raw_tip = item["tip"].format(args) if "tip" in item else None
                spec = FieldSpec(
                    module=module,
                    title=title,
                    type=item.get("type", ""),
                    tip=f"{module}-{raw_tip}" if raw_tip is not None else None,
                    raw_tip=raw_tip,
                    org_tip=item["org_tip"].format(args) if "org_tip" in item else None,
                    level1=l1,
                    level2=l2,
                    title_by_index=item["rcd_title"].format([idx1_list[i1], idx2_list[i2]]),
                    state_map_path=item.get("state_map_path"),
                    bit_map_path=item.get("bit_map_path"),
                    state_map_mask=item.get("state_map_mask"),
                    special_state_type=item.get("special_state_type"),
                    stu_gantry_com_map_path=item.get("stu_gantry_com_map_path"),
                    stu_gantry_stc_map_path=item.get("stu_gantry_stc_map_path"),
                    item=item,
                )
                specs.append(spec)
        return specs

    def add_items(self, module: str, items: Iterable[dict[str, Any]]) -> list[FieldSpec]:
        items = list(items)
        self.analysis_info.setdefault("rcd", {}).setdefault(module, []).extend(items)
        added: list[FieldSpec] = []
        for item in items:
            added.extend(self._register_item(module, item))
        return added

    def register_type_resolver(
        self, type_name: str, resolver: Callable[["RcdMapping", FieldSpec, Any], ResolvedEvent]
    ) -> None:
        self.event_resolvers[type_name] = resolver

    def register_state_resolver(
        self, special_state_type: str, resolver: Callable[["RcdMapping", FieldSpec, Any], str | None]
    ) -> None:
        self._state_resolvers[special_state_type] = resolver

    # -- 标题/说明 ----------------------------------------------------------

    def get_title_tip(self, title: str) -> str | None:
        spec = self.fields.get(title)
        if spec is None:
            return None
        return spec.new_tip if spec.new_tip is not None else spec.tip

    def get_field(self, title: str) -> FieldSpec | None:
        return self.fields.get(title)

    # -- 状态/位图翻译 -------------------------------------------------------

    def process_jsonpath(self, map_val: Any, path: str | None, suffix: Any) -> list[str]:
        if not path:
            return []
        res = self.state_map.query(path, map_val, "str")
        if not res:
            return []
        return [f"{suffix}{r}" for r in res]

    def get_state_enum(self, label: str, value: Any) -> str | None:
        spec = self.fields.get(label)
        if spec is None:
            return None
        if spec.special_state_type is None:
            if not spec.state_map_path:
                return None
            v = value
            if spec.state_map_mask is not None:
                try:
                    v = _to_int(v) & _mask_int(spec.state_map_mask)
                except (TypeError, ValueError):
                    return None
            res = self.state_map.query(spec.state_map_path, v, "str")
            return None if not res else str(res[0])
        resolver = self._state_resolvers.get(spec.special_state_type)
        if resolver is None:
            return None
        try:
            return resolver(self, spec, value)
        except (TypeError, ValueError):
            return None

    def get_bit_value(self, title: str, value: Any) -> str | None:
        spec = self.fields.get(title)
        if spec is None or not spec.bit_map_path:
            return None
        try:
            iv = _to_int(value)
        except (TypeError, ValueError):
            return None
        if iv < 0:
            return None
        out: list[str] = []
        bit = 0
        while (1 << bit) <= iv or iv == 0:
            if iv & (1 << bit):
                res = self.state_map.query(spec.bit_map_path, bit, "str")
                if res:
                    out.append(str(res[0]))
            bit += 1
            if bit > 64:
                break
        return ",".join(out) if out else None

    def resolve_event(self, spec: FieldSpec, value: Any) -> ResolvedEvent:
        resolver = self.event_resolvers.get(spec.type)
        if resolver is None:
            return ResolvedEvent()
        try:
            return resolver(self, spec, value)
        except (TypeError, ValueError):
            return ResolvedEvent()

    def translate_value(self, title: str, value: Any) -> str | None:
        """把字段的原始值翻译成可读文本；无翻译规则时返回 None。"""
        spec = self.fields.get(title)
        if spec is not None:
            special = (spec.item or {}).get("special_values")
            if isinstance(special, dict):
                if isinstance(value, bool):
                    key = str(int(value))
                elif isinstance(value, float):
                    key = str(int(value)) if math.isfinite(value) and value.is_integer() else str(value)
                else:
                    key = str(value)
                if key in special:
                    return str(special[key])
            if spec.state_map_path or spec.special_state_type or spec.type in _TRANSLATED_EVENT_TYPES:
                resolved = self.resolve_event(spec, value)
                if resolved.sta_str:
                    return resolved.sta_str
            if spec.type == "key_err":
                try:
                    if _to_int(value) != 0:
                        return _fmt_hex(value)
                except (TypeError, ValueError):
                    pass
            if spec.bit_map_path:
                bits = self.get_bit_value(title, value)
                if bits:
                    return bits
        return digit_mean_lookup(title, value)

    # -- 动作名替换 ---------------------------------------------------------

    def set_act_name_map(self, act_name_map: list[dict[str, str]] | None) -> None:
        for spec in self.fields.values():
            spec.new_tip = None
            if spec.org_tip is None or act_name_map is None:
                continue
            for act_item in act_name_map:
                act_type = act_item.get("act_type", "")
                if act_type in spec.org_tip:
                    spec.new_tip = spec.org_tip.replace(act_type, act_item.get("act_name", ""))
                    break

    def act_name_analysis(self, folder_path: str | Path) -> None:
        act_name_map: list[dict[str, str]] = []
        json_file: str | None = None
        for root, _dirs, files in os.walk(folder_path):
            for file in files:
                if ".json" in file:
                    json_file = os.path.join(root, file)
        if json_file:
            try:
                with open(json_file, encoding="utf-8") as f:
                    rcd_json = json.load(f)
            except Exception:
                rcd_json = None
            if isinstance(rcd_json, dict) and "rcu_info" in rcd_json:
                for key, info in rcd_json["rcu_info"].items():
                    if isinstance(info, dict) and "act_name" in info and info["act_name"] != "":
                        act_name_map.append(
                            {"act_type": key, "act_name": info["act_name"]}
                        )
        self.set_act_name_map(act_name_map or None)

    def ctu_act_name_analysis(self) -> None:
        self.set_act_name_map(
            [
                {"act_type": "linear0", "act_name": "举升"},
                {"act_type": "linear1", "act_name": "伸缩"},
            ]
        )


def load_app_config(path: str | Path | None = None) -> dict[str, Any]:
    """读取 config.json（数据分析预设等界面配置）。"""
    p = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with open(p, encoding="utf-8") as f:
        return json.load(f)


class TitleTranslations:
    """MapStudioPro/TitleConfigure 提供的 topic / 字段中文翻译。"""

    def __init__(self, data: dict[str, Any] | None = None):
        data = data or {}
        self.topics: dict[str, str] = {
            str(k).strip(): str(v).strip()
            for k, v in (data.get("topics") or {}).items()
            if str(v).strip()
        }
        self.fields: dict[str, str] = {
            str(k).strip(): str(v).strip()
            for k, v in (data.get("fields") or {}).items()
            if str(v).strip()
        }
        self._topic_keys = sorted(self.topics, key=len, reverse=True)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "TitleTranslations":
        p = Path(path) if path is not None else DEFAULT_TITLE_TRANSLATIONS_PATH
        with open(p, encoding="utf-8") as f:
            return cls(json.load(f))

    def field_title(self, *titles: object) -> str | None:
        for title in titles:
            if not title:
                continue
            value = self.fields.get(str(title).strip())
            if value:
                return value
        return None

    def topic_title(self, name: object) -> str | None:
        key = str(name or "").strip()
        if not key:
            return None
        if key in self.topics:
            value = self.topics[key]
            return None if value == key else value
        for prefix in self._topic_keys:
            if key.startswith(prefix):
                value = self.topics[prefix]
                return None if value == prefix else value
        return None


def load_control_chart(path: str | Path | None = None) -> dict[str, Any]:
    """读取 MapStudioPro/ChartConfigure/Control_Chart.json。"""
    p = Path(path) if path is not None else DEFAULT_CONTROL_CHART_PATH
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def load_digit_mean(path: str | Path | None = None) -> dict[str, Any]:
    """读取 MapStudioPro/DigitMean 合并后的状态码中文含义表。"""
    p = Path(path) if path is not None else DEFAULT_DIGIT_MEAN_PATH
    with open(p, encoding="utf-8") as f:
        return json.load(f)


_DIGIT_MEAN_TABLE_RULES = (
    (re.compile(r"^mc_comm_sta_err_code$"), "Rcd_Control_Alarm"),
    (re.compile(r"^cam\d+_vl_algo_sts$"), "Rcd_Texture_code"),
    (re.compile(r"^cam\d+_vl_alg_inner_sts$"), "Rcd_Texture_code"),
    (re.compile(r"^cam\d+_tl_algo_sts$"), "Rcd_Texture_code"),
    (re.compile(r"^cam\d+_tl_map_sts$"), "Rcd_Texture_code"),
    (re.compile(r"^sens[_-].*_(func|func_mask|funcs)$"), "Sens_Func"),
    (re.compile(r"^sens[_-].*_(sub_type|subtype|sensor_type)$"), "Sens_Sub_Type"),
)

_DIGIT_MEAN_TABLE_TIPS = {
    "Rcd_Control_Alarm": "控制告警码",
    "Rcd_Texture_code": "纹理算法状态码",
    "Sens_Func": "传感器功能",
    "Sens_Sub_Type": "传感器子类型",
}


def digit_mean_table_for(title: object) -> str | None:
    key = str(title or "").strip()
    for pattern, table in _DIGIT_MEAN_TABLE_RULES:
        if pattern.match(key):
            return table
    return None


def digit_mean_table_tip(table: str | None) -> str | None:
    return _DIGIT_MEAN_TABLE_TIPS.get(table or "")


def digit_mean_lookup(title: object, value: Any) -> str | None:
    table_name = digit_mean_table_for(title)
    if not table_name:
        return None
    table = get_digit_mean().get(table_name)
    if not table:
        return None
    if isinstance(value, bool):
        key = str(int(value))
    elif isinstance(value, int):
        key = str(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        key = str(int(value)) if value.is_integer() else str(value)
    else:
        key = str(value).strip()
    return table.get(key)


def load_warnings(path: str | Path | None = None) -> dict[str, Any]:
    """读取 MapStudioPro 告警/状态码中文含义表。"""
    p = Path(path) if path is not None else DEFAULT_WARNINGS_PATH
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _code_str(value: Any) -> str:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        return str(int(value)) if value.is_integer() else str(value)
    return str(value).strip()


def _warning_component_key(text: Any) -> str:
    s = str(text or "").strip()
    m = re.match(r"[A-Za-z]+", s)
    return m.group(0).upper() if m else s


def lookup_algorithm_alarm(value: Any, component: str | None = None) -> dict[str, Any] | None:
    """按告警码（兼容正负号）查找算法告警，可指定组件（FLC/DAP/SENSE 等）。"""
    code = _code_str(value)
    if not code or code == "0":
        return None
    try:
        iv = int(float(code))
    except (TypeError, ValueError):
        return None
    if iv == 0:
        return None
    table = get_warnings().get("algorithm_alarms") or {}
    entries: list[dict[str, Any]] = []
    for key in dict.fromkeys([str(iv), str(-iv)]):
        entries.extend(table.get(key) or [])
    if not entries:
        return None
    if component:
        want = _warning_component_key(component)
        for entry in entries:
            if _warning_component_key(entry.get("component")) == want:
                return entry
    return entries[0]


def algorithm_alarm_text(value: Any, component: str | None = None) -> str | None:
    entry = lookup_algorithm_alarm(value, component)
    if entry is None:
        return None
    return entry.get("name") or entry.get("meaning") or None


def algorithm_alarm_advice(value: Any, component: str | None = None) -> str | None:
    entry = lookup_algorithm_alarm(value, component)
    return (entry.get("advice") or None) if entry else None


def flc_alarm_mask_text(value: Any) -> str | None:
    """flc_out_alarm0 是告警位掩码：bit N 对应告警码 1000+N。"""
    try:
        iv = int(float(_code_str(value) or "0"))
    except (TypeError, ValueError):
        return None
    if iv <= 0:
        return None
    names: list[str] = []
    bit = 0
    while (1 << bit) <= iv and bit < 64:
        if iv & (1 << bit):
            code = 1000 + bit
            entry = lookup_algorithm_alarm(code, "FLC")
            if entry:
                text = entry.get("name") or entry.get("meaning")
                if text and text not in names:
                    names.append(text)
            elif 1000 + bit <= 1031:
                names.append(f"未知告警位({code})")
        bit += 1
    return "、".join(names) if names else None


def decision_state_name(main: Any, sub: Any = None) -> str | None:
    states = get_warnings().get("decision_states") or {}
    main_map = states.get("main") or {}
    mk = _code_str(main)
    name = main_map.get(mk)
    if not name:
        return None
    sk = _code_str(sub)
    if sk and sk != "0":
        for pair in states.get("pairs") or []:
            if _code_str(pair.get("main")) == mk and _code_str(pair.get("sub")) == sk:
                sub_name = str(pair.get("sub_name") or "").strip().lstrip("—-").strip()
                if sub_name:
                    return f"{name} · {sub_name}"
                break
    return name


def decision_state_level(main: Any, reason_text: str | None = None, reason_code: Any = None) -> str:
    try:
        mv = int(float(_code_str(main)))
    except (TypeError, ValueError):
        mv = None
    if mv == -4:
        return "error"
    if mv in (-3, -2, -1, 5, 12):
        return "alarm"
    if reason_text and any(k in reason_text for k in ("不可信", "失去", "遇障", "错误", "异常", "打滑", "失败")):
        return "alarm"
    try:
        rc = int(float(_code_str(reason_code))) if reason_code not in (None, "") else None
    except (TypeError, ValueError):
        rc = None
    if rc in (-1301, 1301, 1312, 1402):
        return "alarm"
    return "normal"


def lookup_perception_code(value: Any) -> dict[str, Any] | None:
    code = _code_str(value)
    if not code or code == "0":
        return None
    try:
        iv = int(float(code))
    except (TypeError, ValueError):
        return None
    if iv == 0:
        return None
    table = get_warnings().get("perception_codes") or {}
    for key in dict.fromkeys([str(iv), str(-iv)]):
        entry = table.get(key)
        if entry:
            return entry
    return None


_MAPPING: RcdMapping | None = None
_APP_CONFIG: dict[str, Any] | None = None
_TITLE_TRANSLATIONS: TitleTranslations | None = None
_CONTROL_CHART: dict[str, Any] | None = None
_DIGIT_MEAN: dict[str, dict[str, str]] | None = None
_WARNINGS: dict[str, Any] | None = None


def get_mapping() -> RcdMapping:
    global _MAPPING
    if _MAPPING is None:
        _MAPPING = RcdMapping()
        _register_extra_fields(_MAPPING)
    return _MAPPING


_EXTRA_MAPPING_ITEMS: dict[str, list[dict[str, Any]]] = {
    "定位": [
        {"rcd_title": "flc_out_alarm0", "tip": "异常标志", "type": "flc_alarm_mask"},
        {
            "rcd_title": "flc_out_alarm1",
            "tip": "告警",
            "type": "algorithm_alarm",
            "warning_component": "FLC",
        },
        {
            "rcd_title": "flc_out_alarm2",
            "tip": "告警2",
            "type": "algorithm_alarm",
            "warning_component": "FLC",
        },
        {
            "rcd_title": "flc_out_alarm3",
            "tip": "告警3",
            "type": "algorithm_alarm",
            "warning_component": "FLC",
        },
    ],
    "避障": [
        {"rcd_title": "decs_sens_inp_mrasens_error", "tip": "感知错误码", "type": "perception_code"},
        {"rcd_title": "decs_sens_inp_mrasens_warning", "tip": "感知告警码", "type": "perception_code"},
    ],
    "整车": [
        {"rcd_title": "mc_out.sta_task_sta", "tip": "任务状态", "type": "decision_state"},
        {"rcd_title": "mc_out.sta_rbt_sta", "tip": "机器人状态", "type": "decision_state"},
    ],
}


def _register_extra_fields(mapping: RcdMapping) -> None:
    for module, items in _EXTRA_MAPPING_ITEMS.items():
        pending = [item for item in items if item["rcd_title"] not in mapping.fields]
        if pending:
            mapping.add_items(module, pending)
    for module, items in DOC_EXTRA_ITEMS.items():
        pending = [item for item in items if item["rcd_title"] not in mapping.fields]
        if pending:
            mapping.add_items(module, pending)
    _enrich_doc_fields(mapping)


def _enrich_doc_fields(mapping: RcdMapping) -> None:
    """把说明书的单位/位掩码语义补充到已有字段上，不覆盖已有中文标题。"""
    doc_by_title: dict[str, dict[str, Any]] = {}
    doc_by_alias: dict[str, dict[str, Any]] = {}
    for items in DOC_EXTRA_ITEMS.values():
        for item in items:
            doc_by_title.setdefault(str(item["rcd_title"]), item)
            for alias in item.get("aliases") or []:
                doc_by_alias.setdefault(str(alias), item)
    for title, spec in mapping.fields.items():
        doc_item = doc_by_title.get(title) or doc_by_alias.get(title)
        if doc_item is None:
            continue
        if doc_item.get("unit") and not spec.item.get("unit"):
            spec.item["unit"] = doc_item["unit"]
        if doc_item.get("source") == "doc":
            spec.item.setdefault("doc_source", "doc")
        if title.startswith("rot_") and title.endswith("_sens_val") and doc_item.get("bits_key"):
            spec.type = "doc_bits"
            spec.item["bits_key"] = doc_item["bits_key"]


def get_app_config() -> dict[str, Any]:
    global _APP_CONFIG
    if _APP_CONFIG is None:
        _APP_CONFIG = load_app_config()
    return _APP_CONFIG


def get_title_translations() -> TitleTranslations:
    global _TITLE_TRANSLATIONS
    if _TITLE_TRANSLATIONS is None:
        try:
            _TITLE_TRANSLATIONS = TitleTranslations.load()
        except Exception:
            _TITLE_TRANSLATIONS = TitleTranslations()
    return _TITLE_TRANSLATIONS


def get_control_chart() -> dict[str, Any]:
    global _CONTROL_CHART
    if _CONTROL_CHART is None:
        try:
            _CONTROL_CHART = load_control_chart()
        except Exception:
            _CONTROL_CHART = {}
    return _CONTROL_CHART


def get_warnings() -> dict[str, Any]:
    global _WARNINGS
    if _WARNINGS is None:
        try:
            _WARNINGS = load_warnings()
        except Exception:
            _WARNINGS = {}
    return _WARNINGS


def get_digit_mean() -> dict[str, dict[str, str]]:
    global _DIGIT_MEAN
    if _DIGIT_MEAN is None:
        try:
            raw = load_digit_mean()
            tables = raw.get("tables") if isinstance(raw.get("tables"), dict) else raw
            _DIGIT_MEAN = {
                str(name): {
                    str(k): str(v).strip()
                    for k, v in (entries or {}).items()
                    if v is not None and str(v).strip()
                }
                for name, entries in tables.items()
                if isinstance(entries, dict)
            }
        except Exception:
            _DIGIT_MEAN = {}
    return _DIGIT_MEAN