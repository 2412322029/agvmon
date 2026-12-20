"""读取《移动机器人告警信息表》导入的参考数据。

数据由 ``script/import_robot_alarm_reference.py`` 生成到
``util/data/agv_robot_reference.json``，解析 AGV 日志时按需懒加载。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

from util.core.paths import DATA_DIR

REFERENCE_PATH = os.path.join(DATA_DIR, "agv_robot_reference.json")


def _source_score(rec: dict) -> int:
    label = rec.get("source_label") or ""
    if "2.9" in label:
        score = 1
    elif "4.x" in label:
        score = 3
    elif "修订" in label:
        score = 2
    else:
        score = 1
    if (rec.get("description") or "").strip() == "未使用":
        score -= 3
    return score


@lru_cache(maxsize=1)
def _load() -> dict:
    empty = {
        "alarms": {1: {}, 2: {}},
        "main": {},
        "status_v1": {},
        "status_v2": {},
        "meta": {},
    }
    if not os.path.exists(REFERENCE_PATH):
        return empty
    try:
        with open(REFERENCE_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return empty

    main_names = {}
    for item in data.get("alarm_main_types") or []:
        main_names[(item.get("module"), item.get("code"))] = item.get("name")

    alarms = {1: {}, 2: {}}
    scores: dict[tuple, int] = {}
    aliases = []
    for rec in data.get("alarm_sub_types") or []:
        module = rec.get("module")
        if module not in alarms:
            continue
        info = {
            "main_type_name": rec.get("main_type_name"),
            "sub_type_name": rec.get("name") or None,
            "category": rec.get("category"),
            "category_label": rec.get("category_label"),
            "description": rec.get("description") or None,
            "solution": rec.get("solution") or None,
            "grade": rec.get("grade"),
            "hardware_fault": bool(rec.get("hardware_fault")),
            "filter_seconds": rec.get("filter_seconds"),
            "end_seconds": rec.get("end_seconds"),
            "manual_recover": bool(rec.get("manual_recover")),
            "maintenance": bool(rec.get("maintenance")),
            "lcd": bool(rec.get("lcd")),
        }
        main_codes = rec.get("main_codes") or [rec.get("main_type")]
        sub_type = rec.get("sub_type")
        if sub_type is not None:
            score = _source_score(rec)
            for main_code in main_codes:
                key = (main_code, sub_type)
                if key not in scores or score > scores[key]:
                    alarms[module][key] = info
                    scores[key] = score
        else:
            alias_codes = [c for c in (rec.get("sub_type_aliases") or []) if isinstance(c, int)]
            for main_code in main_codes:
                for code in alias_codes:
                    aliases.append((module, (main_code, code), info))

    for module, key, info in aliases:
        alarms[module].setdefault(key, info)

    status_v1 = {}
    for item in data.get("robot_status_v1") or []:
        name = item.get("name")
        if name and item.get("status") is not None:
            status_v1[item["status"]] = name

    status_v2 = {}
    for item in data.get("robot_status_v2") or []:
        name = item.get("name")
        code = item.get("v2_status")
        if name and code is not None:
            status_v2[code] = name

    return {
        "alarms": alarms,
        "main": main_names,
        "status_v1": status_v1,
        "status_v2": status_v2,
        "meta": data.get("meta") or {},
    }


def alarm_info(m_type, s_type, module: int = 1) -> dict | None:
    """按主/子类型编号查询告警目录（默认设备端 module=1）。"""
    if m_type is None or s_type is None:
        return None
    try:
        return _load()["alarms"].get(module, {}).get((int(m_type), int(s_type)))
    except (TypeError, ValueError):
        return None


def main_type_name(m_type, module: int = 1) -> str | None:
    if m_type is None:
        return None
    try:
        return _load()["main"].get((module, int(m_type)))
    except (TypeError, ValueError):
        return None


def status_name(status, raw: str | None = None) -> str | None:
    """机器人状态中文名。

    日志里 status 常以十六进制输出（如 0x82），对应 V2 状态协议；
    十进制值优先按 V1 状态协议解释，找不到再回落到 V2。
    """
    if not isinstance(status, int):
        return None
    cat = _load()
    if isinstance(raw, str) and raw.lower().startswith("0x"):
        return cat["status_v2"].get(status) or cat["status_v1"].get(status)
    return cat["status_v1"].get(status) or cat["status_v2"].get(status)
