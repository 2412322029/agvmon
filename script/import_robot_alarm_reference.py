"""把《移动机器人告警信息表》Excel 导入为 AGV 解析可用的 JSON 参考资料。

用法：
    uv run python script/import_robot_alarm_reference.py \
        "D:/24123/Downloads/【0201001】移动机器人告警信息表V8.0_20251203.xlsx"

默认输出 util/data/agv_robot_reference.json。仅依赖 Python 标准库，
不要求安装 openpyxl。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

MODULES = {1: "设备端", 2: "平台端"}
CATEGORY_LABELS = {0: "故障", 1: "日志", 2: "告警"}

DEFAULT_OUT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "util",
    "data",
    "agv_robot_reference.json",
)


# ── xlsx 读取 ──────────────────────────────────────────────────────────

def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _cell_ref(ref: str):
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return _col_index(m.group(1)), int(m.group(2)) - 1


def _read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    out = []
    for si in root.findall(f"{{{NS}}}si"):
        out.append("".join(t.text or "" for t in si.iter(f"{{{NS}}}t")))
    return out


def read_workbook(path: str) -> list[dict]:
    with zipfile.ZipFile(path) as zf:
        shared = _read_shared_strings(zf)
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        relmap = {r.attrib["Id"]: r.attrib["Target"] for r in rels_root}
        sheets = []
        for sh in wb.find(f"{{{NS}}}sheets"):
            rid = sh.attrib[f"{{{REL_NS}}}id"]
            target = relmap[rid]
            if not target.startswith("xl/"):
                target = "xl/" + target.lstrip("/")
            root = ET.fromstring(zf.read(target))
            cells: dict[tuple[int, int], object] = {}
            max_c = -1
            max_r = -1
            for c in root.iter(f"{{{NS}}}c"):
                ref = c.attrib.get("r")
                if not ref:
                    continue
                t = c.attrib.get("t")
                if t == "inlineStr":
                    is_ = c.find(f"{{{NS}}}is")
                    if is_ is None:
                        continue
                    val = "".join(x.text or "" for x in is_.iter(f"{{{NS}}}t"))
                else:
                    v = c.find(f"{{{NS}}}v")
                    if v is None or v.text is None:
                        continue
                    raw = v.text
                    if t == "s":
                        val = shared[int(raw)]
                    elif t == "b":
                        val = "1" if raw == "1" else "0"
                    else:
                        val = raw
                ci, ri = _cell_ref(ref)
                if str(val).strip() == "":
                    continue
                cells[(ri, ci)] = val
                max_c = max(max_c, ci)
                max_r = max(max_r, ri)
            grid = [[cells.get((r, c), "") for c in range(max_c + 1)] for r in range(max_r + 1)]

            merges = []
            for mc in root.iter(f"{{{NS}}}mergeCell"):
                ref = mc.attrib.get("ref", "")
                if ":" not in ref:
                    continue
                a, b = ref.split(":")
                c1, r1 = _cell_ref(a)
                c2, r2 = _cell_ref(b)
                merges.append((r1, c1, r2, c2))
            sheets.append({
                "name": sh.attrib.get("name", ""),
                "state": sh.attrib.get("state", "visible") or "visible",
                "rows": grid,
                "merges": merges,
            })
        return sheets


def expand_merges(sheet: dict) -> list[list[str]]:
    rows = [list(r) for r in sheet["rows"]]
    for r1, c1, r2, c2 in sheet["merges"]:
        if r1 >= len(rows):
            continue
        val = rows[r1][c1] if c1 < len(rows[r1]) else ""
        for r in range(r1, min(r2 + 1, len(rows))):
            for c in range(c1, min(c2 + 1, len(rows[r]))):
                if (r, c) != (r1, c1) and str(rows[r][c]).strip() == "":
                    rows[r][c] = val
    return rows


def _pad(rows: list[list[str]], width: int) -> list[list[str]]:
    return [list(r) + [""] * (width - len(r)) for r in rows]


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _one_line(v) -> str:
    return re.sub(r"\s+", " ", _s(v)).strip()


def _multi(v) -> str:
    text = _s(v).replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def _int(v):
    s = _s(v)
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return None


def _int_or_text(v):
    s = _s(v)
    if not s:
        return None
    n = _int(s)
    return n if n is not None else s


def _bool_mark(v) -> bool:
    return bool(_s(v))


def _hex_or_int(v):
    s = _s(v)
    if not s:
        return None
    try:
        return int(s, 16) if s.lower().startswith("0x") else int(s)
    except ValueError:
        return None


def _find_sheet(sheets: list[dict], name: str) -> dict:
    for sheet in sheets:
        if sheet["name"] == name:
            return sheet
    raise KeyError(f"找不到工作表: {name}")


def _trim_table_rows(rows: list[list[str]]) -> list[list[str]]:
    out = []
    for row in rows:
        row = [_s(x) for x in row]
        while row and row[-1] == "":
            row.pop()
        if any(cell != "" for cell in row):
            out.append(row)
    return out


# ── 告警主类型 / 子类型 ────────────────────────────────────────────────

def _parse_main_label(label: str) -> tuple[list[int], str]:
    """从「主控告警/1」「CTU相关异常告警\n（4.x版本）/17」解析编号和名称。"""
    text = _s(label)
    text = re.sub(r"[（(][^（）()]*[）)]", " ", text)
    flat = re.sub(r"\s+", " ", text).strip()
    m = re.search(r"(\d+(?:\s*/\s*\d+)?)\s*$", flat)
    if m:
        codes = [int(x) for x in re.findall(r"\d+", m.group(1))]
        prefix = flat[: m.start()].strip().rstrip("/").strip()
    else:
        codes = []
        prefix = flat
    return codes, prefix


def _norm_name(text: str) -> str:
    return re.sub(r"[\s/、（）()]+", "", text or "")


def parse_main_types(sheet: dict) -> list[dict]:
    rows = _pad(sheet["rows"], 4)
    out = []
    for row in rows[1:]:
        module_raw, code_raw, name = _s(row[1]), _s(row[2]), _one_line(row[3])
        if not code_raw or not name:
            continue
        module = _int(module_raw)
        if module not in MODULES:
            continue
        for code in re.findall(r"\d+", code_raw):
            out.append({
                "module": module,
                "module_name": MODULES[module],
                "code": int(code),
                "code_raw": code_raw,
                "name": name,
            })
    return out


def _infer_module(label: str, raw_module, main_types: list[dict]) -> tuple[int, list[int], str]:
    codes, prefix = _parse_main_label(label)
    candidates = [e for e in main_types if e["code"] in codes]
    norm_prefix = _norm_name(prefix)
    named = [
        e for e in candidates
        if _norm_name(e["name"]) == norm_prefix
        or _norm_name(e["name"]) in norm_prefix
        or norm_prefix in _norm_name(e["name"])
    ]
    if named:
        modules = {e["module"] for e in named}
        if raw_module in modules:
            return raw_module, codes, prefix
        if len(modules) == 1:
            return next(iter(modules)), codes, prefix
    if raw_module in MODULES:
        return raw_module, codes, prefix
    if candidates:
        modules = {e["module"] for e in candidates}
        if len(modules) == 1:
            return next(iter(modules)), codes, prefix
    return 1, codes, prefix


def _parse_sub_codes(raw: str) -> tuple[int | None, str, list[int]]:
    """返回 (规范化子类型编号, 原始编号文本, 可用于查询的编号别名)。"""
    text = _s(raw)
    if re.fullmatch(r"-?\d+", text):
        n = int(text)
        return n, text, [n]
    nums = [int(x) for x in re.findall(r"\d+", text)]
    return None, text, nums


def parse_sub_types(sheet: dict, main_types: list[dict]) -> tuple[list[dict], list[dict]]:
    rows = expand_merges(sheet)
    rows = _pad(rows, 21)

    health_categories = []
    for row in rows[:6]:
        cat = _one_line(row[17])
        if row is rows[0] or not cat:
            continue
        health_categories.append({
            "category": cat,
            "items": _multi(row[18]),
            "max_score": _int_or_text(row[19]),
        })

    main_index = {}
    for entry in main_types:
        main_index[(entry["module"], entry["name"])] = entry
        main_index.setdefault((entry["module"], _norm_name(entry["name"])), entry)

    records: list[dict] = []
    by_key: dict[tuple, dict] = {}
    last_main_label = ""

    for idx in range(7, len(rows)):
        row = rows[idx]
        raw_main = _s(row[2])
        if raw_main:
            last_main_label = raw_main
        main_label = _s(row[2]) or last_main_label
        module_raw = _int(_s(row[1]))
        sub_raw = _s(row[3])
        name = _one_line(row[4])
        category_raw = _s(row[5])
        description = _multi(row[6])
        solution = _multi(row[7])

        if not (sub_raw or name or description or solution or category_raw):
            continue
        # 仅用于分组标题、没有实际子告警信息的占位行（如行内标题）
        if not name and not description and not solution:
            continue

        module, main_codes, main_prefix = _infer_module(main_label, module_raw, main_types)
        if not main_codes:
            continue
        main_code = main_codes[0]
        main_entry = next(
            (e for e in main_types if e["module"] == module and e["code"] in main_codes),
            None,
        )
        main_name = main_entry["name"] if main_entry else main_prefix

        sub_type, sub_code_text, sub_aliases = _parse_sub_codes(sub_raw)
        category = _int(category_raw)
        if category is None and category_raw:
            category = category_raw
        grade = _int(row[11])
        item = {
            "module": module,
            "module_name": MODULES[module],
            "main_type": main_code,
            "main_codes": main_codes,
            "main_type_name": main_name,
            "main_type_label": _one_line(main_prefix),
            "source_label": _one_line(main_label),
            "sub_type": sub_type,
            "sub_type_code": sub_code_text,
            "sub_type_aliases": sub_aliases,
            "name": name,
            "category": category,
            "category_label": CATEGORY_LABELS.get(category) if isinstance(category, int) else None,
            "description": description,
            "solution": solution,
            "filter_seconds": _int_or_text(row[8]),
            "end_seconds": _int_or_text(row[9]),
            "hardware_fault": _bool_mark(row[10]),
            "grade": grade,
            "alarm_center": _multi(row[12]),
            "lcd": _bool_mark(row[13]),
            "manual_recover": _bool_mark(row[14]),
            "maintenance": _bool_mark(row[15]),
            "tpm": _bool_mark(row[16]),
            "auto_clear": _bool_mark(row[17]),
            "health_category": _one_line(row[18]),
            "health_rule": _multi(row[19]),
        }
        if len(row) > 20 and _s(row[20]):
            item["remark"] = _multi(row[20])

        key = (module, tuple(main_codes), sub_code_text, _s(main_label))
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = item
            records.append(item)
        else:
            variant = {
                "description": description,
                "solution": solution,
                "category": category,
                "grade": grade,
            }
            existing.setdefault("variants", [])
            if not existing["variants"]:
                existing["variants"].append({
                    "description": existing["description"],
                    "solution": existing["solution"],
                    "category": existing["category"],
                    "grade": existing["grade"],
                })
            if variant not in existing["variants"]:
                existing["variants"].append(variant)
            for field in (
                "filter_seconds", "end_seconds", "grade", "category",
                "alarm_center", "health_category", "health_rule",
            ):
                if existing.get(field) in (None, "", False) and item.get(field) not in (None, "", False):
                    existing[field] = item[field]
            if not existing.get("name") and item.get("name"):
                existing["name"] = item["name"]
            for flag in ("hardware_fault", "lcd", "manual_recover", "maintenance", "tpm", "auto_clear"):
                existing[flag] = bool(existing.get(flag) or item.get(flag))
            if existing.get("category") in CATEGORY_LABELS:
                existing["category_label"] = CATEGORY_LABELS[existing["category"]]
            else:
                existing["category_label"] = None

    return records, health_categories


# ── 机器人错误码 / 状态协议 ────────────────────────────────────────────

def parse_robot_error_codes(sheet: dict) -> list[dict]:
    # 该表标题行跨列合并，不能做合并展开，否则标题会被填进错误码列
    rows = _pad(sheet["rows"], 5)
    out = []
    section = ""
    module = ""
    for row in rows[2:]:
        c1, hex_code, dec_code, meaning = _s(row[1]), _s(row[2]), _s(row[3]), _multi(row[4])
        if c1 and not hex_code and not dec_code:
            section = _one_line(c1)
            module = ""
            continue
        if not hex_code and not dec_code:
            continue
        if c1:
            module = _one_line(c1)
        out.append({
            "section": section,
            "module": module or None,
            "code_hex": hex_code,
            "code": _hex_or_int(hex_code) if hex_code else _int(dec_code),
            "code_decimal": _int(dec_code),
            "meaning": meaning,
        })
    return out


def parse_status_v1(sheet: dict) -> list[dict]:
    rows = _pad(_expand(sheet), 7)
    out = []
    group = ""
    for row in rows[1:]:
        value = _int(row[1])
        if value is None:
            continue
        if _s(row[0]):
            group = _one_line(row[0])
        out.append({
            "group": group or None,
            "status": value,
            "name": _one_line(row[2]),
            "description": _multi(row[3]),
            "display_cn": _one_line(row[4]),
            "display_en": _one_line(row[5]),
            "macro": _one_line(row[6]),
        })
    return out


def parse_status_v2(sheet: dict) -> tuple[list[dict], list[dict]]:
    rows = _pad(sheet["rows"], 9)
    out = []
    reserved = []
    for row in rows[1:]:
        v2_raw = _s(row[3])
        if not v2_raw:
            continue
        if v2_raw.startswith("~"):
            reserved.append({
                "range": v2_raw,
                "remark": _one_line(row[7]) or _one_line(row[4]),
            })
            continue
        out.append({
            "trp_status": _int_or_text(row[1]),
            "v1_status": _int_or_text(row[2]),
            "v2_status_raw": v2_raw,
            "v2_status": _hex_or_int(v2_raw),
            "name": _one_line(row[4]),
            "status_type": _one_line(row[5]),
            "abnormal": _s(row[6]) == "是",
            "description": _multi(row[7]),
            "enum": _one_line(row[8]),
        })
    return out, reserved


def _expand(sheet: dict) -> list[list[str]]:
    return expand_merges(sheet)


# ── RCS / 规划库 / 分配库 ───────────────────────────────────────────────

def parse_rcs_task_errors(sheet: dict) -> dict:
    rows = _pad(sheet["rows"], 9)
    task_errors = []
    message_errors = []
    notes = []

    def add(target, code_raw, meaning):
        code_raw = _s(code_raw)
        meaning = _one_line(meaning)
        if not code_raw or not meaning:
            return
        if code_raw.startswith("举例") or code_raw.startswith("注"):
            notes.append(f"{code_raw} {meaning}".strip())
            return
        target.append({
            "code": code_raw.lower(),
            "code_int": _hex_or_int(code_raw),
            "meaning": meaning,
        })

    for row in rows[1:]:
        add(task_errors, row[1], row[2])
        add(message_errors, row[5], row[6])
        add(message_errors, row[7], row[8])
    return {
        "task_errors": task_errors,
        "message_errors": message_errors,
        "notes": notes,
    }


def parse_planning_alarm_codes(sheet: dict) -> list[dict]:
    rows = _pad(sheet["rows"], 9)
    out = []
    section = ""
    for row in rows[1:]:
        code_raw = _s(row[1])
        macro = _s(row[2])
        meaning = _multi(row[3])
        if code_raw and not macro and not meaning:
            section = _one_line(code_raw)
            continue
        if not code_raw or not meaning:
            continue
        code = _int(code_raw)
        item = {
            "section": section,
            "code": code if code is not None else code_raw,
            "macro": _one_line(macro),
            "meaning": meaning,
            "multiple_macro": _s(row[4]) == "是",
            "valid": "无效" not in _s(row[5]),
            "extra_output": _s(row[6]) == "是",
            "extra_info": _multi(row[7]),
        }
        if len(row) > 8 and _s(row[8]):
            item["remark"] = _multi(row[8])
        out.append(item)
    return out


def parse_allocation_alarm_codes(sheet: dict) -> dict:
    rows = _pad(sheet["rows"], 4)
    notes = []
    if rows and len(rows[0]) > 1 and _s(rows[0][1]):
        notes.append(_one_line(rows[0][1]))
    out = []
    section = ""
    current = None
    for row in rows[2:]:
        enum_raw, value_raw, meaning = _s(row[1]), _s(row[2]), _multi(row[3])
        if enum_raw and not value_raw and not meaning:
            section = _one_line(enum_raw)
            continue
        if not enum_raw and not value_raw and meaning:
            if current is not None:
                current.setdefault("notes", []).append(_one_line(meaning))
            else:
                notes.append(_one_line(meaning))
            continue
        if not value_raw and not meaning:
            continue
        item = {
            "section": section,
            "enum": _one_line(enum_raw) or None,
            "value_raw": value_raw,
            "value": _hex_or_int(value_raw),
            "meaning": _one_line(meaning),
        }
        if enum_raw and not value_raw and meaning:
            # 0x81001016 这类只有值/说明的行
            pass
        out.append(item)
        current = item
    return {"codes": out, "notes": notes}


# ── 算法 / 感知 / 运动 / 定位 / 驱动器 / 工作站 / 标定 ──────────────────

def parse_algorithm_alarms(sheet: dict) -> list[dict]:
    rows = _pad(_expand(sheet), 8)
    out = []
    module = ""
    for row in rows[1:]:
        if _s(row[1]):
            module = _one_line(row[1])
        code = _one_line(row[2])
        if not code:
            continue
        out.append({
            "module": module or None,
            "code": code,
            "display": _one_line(row[3]),
            "meaning": _multi(row[4]),
            "intervention": _multi(row[5]),
            "english": _one_line(row[6]),
            "remark": _multi(row[7]) if len(row) > 7 else "",
        })
    return out


def parse_perception_v1(sheet: dict) -> dict:
    rows = _pad(sheet["rows"], 7)
    header_note = _one_line(rows[0][1]) if len(rows) > 0 and len(rows[0]) > 1 else ""
    out = []
    notes = []
    for row in rows[2:]:
        code_raw = _s(row[1])
        if re.fullmatch(r"-?\d+", code_raw):
            out.append({
                "code": int(code_raw),
                "macro": _one_line(row[2]),
                "meaning": _multi(row[3]),
                "condition": _multi(row[4]),
            })
        for c in range(5, len(row)):
            val = _multi(row[c])
            if val and val not in notes:
                notes.append(val)
    return {"header_note": header_note, "codes": out, "notes": notes}


def parse_perception_v2(sheet: dict) -> dict:
    rows = _pad(_expand(sheet), 7)
    header_note = _one_line(rows[0][1]) if len(rows) > 0 and len(rows[0]) > 1 else ""
    out = []
    notes = []
    category = ""
    for row in rows[2:]:
        c1_raw = _one_line(row[1])
        c1 = re.sub(r"\s+", "", c1_raw)
        code_raw = _s(row[2])
        if code_raw and re.fullmatch(r"-?\d+", code_raw):
            if c1 and c1 != "类型":
                category = c1
            out.append({
                "category": category or None,
                "code": int(code_raw),
                "meaning": _multi(row[3]),
                "condition": _multi(row[4]),
                "troubleshooting": _multi(row[6]) if len(row) > 6 else "",
            })
        elif c1 and not code_raw and not _s(row[3]):
            if c1 not in ("类型", "前缀"):
                category = c1
        for c in range(5, 7):
            if c == 6:
                continue
            val = _multi(row[c])
            if val and val not in notes:
                notes.append(val)
    return {"header_note": header_note, "codes": out, "notes": notes}


def parse_motion_alarms(sheet: dict) -> dict:
    rows = _pad(sheet["rows"], 5)
    header_note = _one_line(rows[0][1]) if len(rows) > 0 and len(rows[0]) > 1 else ""
    out = []
    curve_speed_config = []
    section = ""
    for row in rows[2:]:
        c1, c2, c3 = _s(row[1]), _multi(row[2]), _multi(row[3])
        if c1 and not c2 and not c3:
            section = _one_line(c1)
            continue
        if section == "弧线速度配置":
            curve_speed_config.append([_s(x) for x in row[1:5]])
            continue
        if c1 in ("告警号", "错误码"):
            continue
        if c1 and c2:
            out.append({
                "section": section,
                "code": c1,
                "description": c2,
                "rule": c3,
            })
    return {
        "header_note": header_note,
        "codes": out,
        "curve_speed_config": curve_speed_config,
    }


def parse_localization_alarms(sheet: dict) -> list[dict]:
    rows = _pad(sheet["rows"], 5)
    out = []
    section = ""
    for row in rows[1:]:
        c1 = _s(row[1])
        if c1 == "告警号":
            continue
        if c1 and not _s(row[2]) and not _s(row[3]):
            section = _one_line(c1)
            continue
        if c1 and _s(row[2]):
            out.append({
                "section": section,
                "code": c1,
                "description": _multi(row[2]),
                "rule": _multi(row[3]),
                "field": _multi(row[4]) if len(row) > 4 else "",
            })
    return out


def parse_driver_alarms(sheet: dict) -> dict:
    rows = _pad(sheet["rows"], 4)
    out = []
    notes = []
    driver = ""
    for row in rows[1:]:
        c1, c2, c3 = _s(row[1]), _s(row[2]), _multi(row[3])
        if c1.startswith("注"):
            notes.append(_multi(row[1]))
            continue
        if c1 and not c2 and not c3:
            driver = _one_line(c1)
            continue
        if not c1:
            continue
        code = _hex_or_int(c1)
        out.append({
            "driver": driver or None,
            "code_hex": c1.lower() if c1.lower().startswith("0x") else c1,
            "code": code,
            "code_decimal": _int(c2),
            "meaning": c3,
        })
    return {"codes": out, "notes": notes}


def parse_workstation_alarms(sheet: dict) -> list[dict]:
    rows = _pad(sheet["rows"], 7)
    out = []
    for row in rows[2:]:
        code = _s(row[1])
        if not code:
            continue
        out.append({
            "code": code,
            "name": _one_line(row[2]),
            "cause": _multi(row[3]),
            "solution": _multi(row[4]),
            "voice": _multi(row[5]) if len(row) > 5 else "",
            "remark": _multi(row[6]) if len(row) > 6 else "",
        })
    return out


def parse_calibration_alarms(sheet: dict) -> list[dict]:
    rows = _pad(sheet["rows"], 4)
    out = []
    for row in rows[2:]:
        code = _s(row[1])
        if not code:
            continue
        out.append({
            "code": code,
            "macro": _one_line(row[2]),
            "meaning": _multi(row[3]),
        })
    return out


# ── 机器人日志枚举 ─────────────────────────────────────────────────────

def parse_robot_log_enums(sheet: dict) -> dict:
    rows = _pad(sheet["rows"], 4)
    out: dict[str, list[dict]] = {}
    section = None
    group = None
    for row in rows:
        c1, c2, c3 = _s(row[1]), _s(row[2]), _multi(row[3])
        if c1.startswith("typedef "):
            group = c1
            continue
        if c1 in ("action_type", "mission_type", "move_type", "act_type", "ttab_cmd"):
            section = c1
            group = None
            out[section] = []
            continue
        if section is None:
            continue
        if c1 in ("值", "字段", "十进制") or c2 in ("", "十六进制") and not c3 and not c1:
            if c1 in ("值", "字段", "十进制") or c2 in ("值", "十六进制"):
                continue
        if not c1 and not c2 and not c3:
            continue
        if section == "action_type":
            if c1 in ("值", "十进制") or c2 == "十六进制" or (not c1 and not c3):
                continue
            decimal = _int(c1)
            hex_val = c2 or None
            if decimal is None and hex_val:
                decimal = _hex_or_int(hex_val)
            out[section].append({
                "decimal": decimal,
                "hex": hex_val,
                "meaning": c3,
            })
        else:
            if c1 == "字段" or c2 == "值":
                continue
            if c1 and not c2 and not c3:
                group = c1
                continue
            if not c1 and not c2 and not c3:
                continue
            value_raw = c2
            value = _hex_or_int(value_raw) if value_raw else None
            out[section].append({
                "group": group,
                "name": _one_line(c1) or None,
                "value_raw": value_raw or None,
                "value": value,
                "meaning": c3,
            })
    return out


# ── 主入口 ────────────────────────────────────────────────────────────

DOC_SHEETS = [
    ("planning_log_v5", "规划库v5.x"),
    ("planning_log_v6", "规划库v6.x"),
    ("allocation_log_v4_4_4_5", "分配库v4.4-4.5"),
    ("allocation_log_v5_1_5_2", "分配库v5.1-5.2"),
    ("allocation_log_v5_3_5_4", "分配库v5.3-5.4"),
    ("allocation_log_v5_5", "分配库v5.5"),
]


def build_reference(xlsx_path: str) -> dict:
    sheets = read_workbook(xlsx_path)
    by_name = {s["name"]: s for s in sheets}

    main_types = parse_main_types(_find_sheet(sheets, "告警主类型"))
    sub_types, health_categories = parse_sub_types(_find_sheet(sheets, "告警子类型"), main_types)

    doc_tables = {}
    for key, name in DOC_SHEETS:
        sheet = by_name.get(name)
        if sheet is None:
            continue
        doc_tables[key] = {
            "sheet": sheet["name"],
            "state": sheet["state"],
            "rows": _trim_table_rows(expand_merges(sheet)),
        }
    if "机器人日志相关" in by_name:
        log_enums = parse_robot_log_enums(by_name["机器人日志相关"])
    else:
        log_enums = {}

    filename = os.path.basename(xlsx_path)
    version_match = re.search(r"(V\d+(?:\.\d+)*)", filename, re.IGNORECASE)
    date_match = re.search(r"(20\d{6})", filename)
    meta = {
        "source": filename,
        "version": version_match.group(1).upper() if version_match else None,
        "date": date_match.group(1) if date_match else None,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "modules": {str(k): v for k, v in MODULES.items()},
        "categories": {str(k): v for k, v in CATEGORY_LABELS.items()},
        "sheets": [
            {"index": i, "name": s["name"], "state": s["state"]}
            for i, s in enumerate(sheets)
        ],
    }

    ref = {
        "meta": meta,
        "alarm_main_types": main_types,
        "alarm_sub_types": sub_types,
        "health_categories": health_categories,
        "robot_status_v1": parse_status_v1(by_name["机器人V1状态协议"]),
        "robot_error_codes": parse_robot_error_codes(by_name["机器人错误码"]),
    }
    v2_codes, v2_reserved = parse_status_v2(by_name["机器人V2状态协议"])
    ref["robot_status_v2"] = v2_codes
    ref["robot_status_v2_reserved"] = v2_reserved
    ref["robot_log_enums"] = log_enums
    ref["rcs_task_errors"] = parse_rcs_task_errors(by_name["4.XRCS任务及消息告警表"])
    ref["planning_alarm_codes"] = parse_planning_alarm_codes(by_name["规划库告警码"])
    ref["allocation_alarm_codes"] = parse_allocation_alarm_codes(by_name["分配库告警码"])
    ref["algorithm_alarms_v4_1"] = parse_algorithm_alarms(by_name["V4.1本体算法告警表"])
    ref["perception_errors_v1"] = parse_perception_v1(by_name["V1.X感知库错误码"])
    ref["perception_errors_v2"] = parse_perception_v2(by_name["V2.X感知库错误码"])
    ref["motion_alarm_codes"] = parse_motion_alarms(by_name["运动库告警码"])
    ref["localization_alarm_codes"] = parse_localization_alarms(by_name["定位库告警码"])
    ref["driver_alarm_codes"] = parse_driver_alarms(by_name["驱动器告警码"])
    ref["workstation_alarms"] = parse_workstation_alarms(by_name["工作站告警表"])
    ref["calibration_alarms"] = parse_calibration_alarms(by_name["一体化标定告警表"])
    ref["doc_tables"] = doc_tables
    return ref


def main():
    parser = argparse.ArgumentParser(description="导入移动机器人告警信息表为 AGV 解析参考 JSON")
    parser.add_argument("xlsx", help="移动机器人告警信息表 xlsx 路径")
    parser.add_argument("-o", "--output", default=DEFAULT_OUT, help=f"输出 JSON（默认 {DEFAULT_OUT}）")
    args = parser.parse_args()

    ref = build_reference(args.xlsx)
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(ref, fh, ensure_ascii=False, separators=(",", ":"))

    print(f"已写入: {args.output} ({os.path.getsize(args.output) / 1024:.0f} KB)")
    counts = {
        "主类型": len(ref["alarm_main_types"]),
        "子类型": len(ref["alarm_sub_types"]),
        "V1状态": len(ref["robot_status_v1"]),
        "V2状态": len(ref["robot_status_v2"]),
        "机器人错误码": len(ref["robot_error_codes"]),
        "RCS任务错误码": len(ref["rcs_task_errors"]["task_errors"]),
        "RCS消息错误码": len(ref["rcs_task_errors"]["message_errors"]),
        "规划库告警码": len(ref["planning_alarm_codes"]),
        "分配库告警码": len(ref["allocation_alarm_codes"]["codes"]),
        "算法告警": len(ref["algorithm_alarms_v4_1"]),
        "感知库V1": len(ref["perception_errors_v1"]["codes"]),
        "感知库V2": len(ref["perception_errors_v2"]["codes"]),
        "运动库告警": len(ref["motion_alarm_codes"]["codes"]),
        "定位库告警": len(ref["localization_alarm_codes"]),
        "驱动器告警": len(ref["driver_alarm_codes"]["codes"]),
        "工作站告警": len(ref["workstation_alarms"]),
        "标定告警": len(ref["calibration_alarms"]),
    }
    print(" | ".join(f"{k}: {v}" for k, v in counts.items()))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
