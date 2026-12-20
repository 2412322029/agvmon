"""海康 EVT 事件日志(.hiklog)解析。

EVT 日志记录任务、告警、决策状态与 SDK 消息，事件以 ``evt`` / ``evt_c4`` /
``evt_c16`` / ``evt_c64`` / ``evt_c256`` / ``evt_c1024`` / ``evt_c4096`` topic
存放：固定 88 字节头（时间戳、mcode/scode、状态、8 个位置/通用参数、10 个扩展
参数）+ 变长 GBK 文本。解析结果面向故障分析：翻译事件码、拆分告警码与触发
状态、计算告警持续时长、提取任务/决策状态时间线。
"""

from __future__ import annotations

import json
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from util.codec import rcd_mapping
from util.codec.hiklog_core import ChunkStream, HiklogError, read_hiklog_intro

_EVT_HEADER = struct.Struct("<QHHBBBB18i")
_EVT_FIXED_LEN = 88

_DEFAULT_CODE_MAP = {
    (1, 1): ("SDK消息", "接收指令"),
    (2, 1): ("任务", "新任务"),
    (2, 2): ("任务", "任务状态机切换"),
    (2, 3): ("任务", "任务触发事件"),
    (2, 4): ("任务", "任务动作下发"),
    (2, 5): ("任务", "任务动作结果"),
    (2, 6): ("任务", "任务状态切换"),
    (3, 1): ("告警", "一级告警"),
    (3, 2): ("告警", "二级告警"),
    (3, 3): ("告警", "三级告警"),
    (4, 1): ("决策状态", "状态切换"),
}

_ALARM_RE = re.compile(
    r"alarm\s+(?P<name>.*?)\s*\(\s*m\s+(?P<m>\d+)\s+s\s+(?P<s>\d+)\s+"
    r"code\s+(?P<code>-?\d+)\s*\)\s*(?:decs\s*(?P<decs>.*?))?\s*trig_stat\s*(?P<trig>-?\d+)",
    re.S,
)
_DECISION_RE = re.compile(r"决策状态切换\s*(.*?)\s*[:：]", re.S)
_TASK_RE = re.compile(
    r"task_src\s+(?P<src>\S+)\s+tid\s+(?P<tid>\d+)\s+stid\s+(?P<stid>\d+)\s+"
    r"mission_type\s+(?P<mission>\S+)\s+task type\s+(?P<task_type>\S+)\s+"
    r"move type\s+(?P<move>\S+)\s+cur x\s+(?P<cur_x>-?\d+)\s+y\s+(?P<cur_y>-?\d+)\s+"
    r"dir\s+(?P<cur_dir>-?\d+)\s+target x\s+(?P<tx>-?\d+)\s+y\s+(?P<ty>-?\d+)\s+"
    r"dir\s+(?P<tdir>-?\d+)\s+max_vel\s+(?P<vel>-?\d+)",
    re.S,
)
_ACTION_RE = re.compile(
    r"tsk_typ\s+(?P<tsk_typ>\S+)\s+tgt x\s+(?P<x>-?\d+)\s+y\s+(?P<y>-?\d+)\s+th\s+(?P<th>-?\d+)"
)
_STATUS_RE = re.compile(r"last task sta\s+(?P<from>.+?)\s+convert new sta\s+(?P<to>.+?)\s*$")
_STATE_CODE_RE = re.compile(r"\((\d+)\)\s*$")

_WARNINGS: dict[str, Any] | None = None
_EMBEDDED: dict[int, dict[str, Any]] | None = None


class EvtLogError(ValueError):
    """不是可解析的 EVT 日志。"""


def _warnings() -> dict[str, Any]:
    global _WARNINGS
    if _WARNINGS is None:
        _WARNINGS = rcd_mapping.get_warnings()
    return _WARNINGS


def _embedded_alarm_index() -> dict[int, dict[str, Any]]:
    global _EMBEDDED
    if _EMBEDDED is not None:
        return _EMBEDDED
    out: dict[int, dict[str, Any]] = {}
    for cat, items in (_warnings().get("embedded_alarms") or {}).items():
        m = re.search(r"/(\d+)(?:\s*\(|$)", str(cat))
        if not m or not isinstance(items, dict):
            continue
        out[int(m.group(1))] = items
    _EMBEDDED = out
    return out


def lookup_embedded_alarm(m: int | None, s: int | None) -> dict[str, Any] | None:
    if m is None or s is None:
        return None
    items = _embedded_alarm_index().get(int(m))
    if not items:
        return None
    entry = items.get(str(int(s)))
    return entry if isinstance(entry, dict) else None


def _clean_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _one_line(text: str, limit: int = 160) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def detect_evt(path: str | Path) -> bool:
    try:
        with open(path, "rb") as fh:
            cs = ChunkStream(fh, allow_tail_truncation=True)
            _hdr, meta, schemas, _session = read_hiklog_intro(cs)
    except Exception:
        return False
    if meta.get("evt_description"):
        return True
    return any(s.name == "evt" or s.name.startswith("evt_c") for s in schemas.values())


def _parse_description(meta: dict[str, Any]) -> tuple[dict[tuple[int, int], dict[str, str]], list[str]]:
    code_map: dict[tuple[int, int], dict[str, str]] = {}
    comm: list[str] = ["pos.x(mm)", "pos.y(mm)", "pos.th(0.001°)"]
    raw = meta.get("evt_description")
    desc: dict[str, Any] = {}
    if isinstance(raw, dict):
        desc = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            desc = json.loads(raw)
        except Exception:
            desc = {}
    if isinstance(desc.get("commParamDes"), list):
        comm = [str(x) for x in desc["commParamDes"]]
    for evt in desc.get("evt") or []:
        if not isinstance(evt, dict):
            continue
        mcode = int(evt.get("mCodeValue") or 0)
        mname = str(evt.get("mCodeDes") or "").strip()
        for sc in evt.get("sCode") or []:
            if not isinstance(sc, dict):
                continue
            scode = int(sc.get("sCodeValue") or 0)
            code_map[(mcode, scode)] = {
                "mname": mname,
                "sname": str(sc.get("sCodeDes") or "").strip(),
                "par_des": sc.get("parDes") or [],
            }
    for key, (mname, sname) in _DEFAULT_CODE_MAP.items():
        code_map.setdefault(key, {"mname": mname, "sname": sname, "par_des": []})
    return code_map, comm


def _advice_for(name: str, decs: str, table_advice: str) -> str:
    text = f"{name} {decs}"
    hints: list[str] = []
    if "定位" in text or "无定位" in text:
        hints.append(
            "定位异常：检查地码/纹理/激光定位是否持续无定位、扫码角度是否跳变，"
            "确认车辆是否打滑或安全等级配置是否合适（参考《IAS定位问题排查手册》第 3 节）"
        )
    if "急停" in text:
        hints.append("检查急停按钮或安全回路是否被触发，确认现场安全后恢复运行")
    if "电机准备" in text:
        hints.append("驱动轮电机准备中：若长时间未就绪，检查驱动器供电与电机故障码")
    extra = "；".join(hints)
    base = (table_advice or "").strip()
    if base and extra:
        return f"{base}\n{extra}"
    return base or extra


def _parse_alarm_text(text: str) -> dict[str, Any]:
    m = _ALARM_RE.search(text)
    if not m:
        return {"name": _one_line(text, 80), "trigger": None}
    decs = (m.group("decs") or "").strip()
    if decs.lower() == "null":
        decs = ""
    code = int(m.group("code"))
    am, ass = int(m.group("m")), int(m.group("s"))
    name = (m.group("name") or "").strip() or "未知告警"
    table = lookup_embedded_alarm(am, ass)
    table_name = str((table or {}).get("name") or "").strip()
    meaning = str((table or {}).get("meaning") or "").strip()
    advice = _advice_for(name, decs, str((table or {}).get("advice") or ""))
    code_entry = rcd_mapping.lookup_algorithm_alarm(code) if code else None
    code_name = str((code_entry or {}).get("name") or "").strip()
    if code_entry and not advice:
        advice = str(code_entry.get("advice") or "").strip()
    return {
        "name": name,
        "m": am,
        "s": ass,
        "code": code,
        "decs": decs,
        "trigger": int(m.group("trig")),
        "table_name": table_name,
        "meaning": meaning,
        "advice": advice,
        "code_name": code_name,
    }


def _parse_task_text(text: str) -> dict[str, Any]:
    m = _TASK_RE.search(text)
    if not m:
        return {}
    d = m.groupdict()
    return {
        "task_src": d["src"],
        "tid": int(d["tid"]),
        "stid": int(d["stid"]),
        "mission_type": d["mission"],
        "task_type": d["task_type"],
        "move_type": d["move"],
        "cur": [int(d["cur_x"]), int(d["cur_y"]), int(d["cur_dir"])],
        "target": [int(d["tx"]), int(d["ty"]), int(d["tdir"])],
        "max_vel": int(d["vel"]),
    }


def _parse_action_text(text: str) -> dict[str, Any]:
    m = _ACTION_RE.search(text)
    if not m:
        return {}
    d = m.groupdict()
    num = re.search(r"tsk_num\s+(\d+)", text)
    return {
        "tsk_type": d["tsk_typ"],
        "target": [int(d["x"]), int(d["y"]), int(d["th"])],
        "task_num": int(num.group(1)) if num else 1,
    }


def _decision_level(state: str) -> str:
    if any(k in state for k in ("故障", "错误")):
        return "error"
    if any(k in state for k in ("等待", "恢复", "遇障", "异常", "失败")):
        return "alarm"
    return "normal"


def _event_level(mcode: int, scode: int, kind: str, extra: dict[str, Any]) -> str:
    if kind == "alarm":
        return "error" if scode == 1 else "alarm"
    if kind == "decision":
        return _decision_level(str(extra.get("state") or ""))
    return "normal"


def _build_event(
    payload: bytes,
    file_name: str,
    code_map: dict[tuple[int, int], dict[str, str]],
    seq: int,
) -> dict[str, Any] | None:
    if len(payload) < _EVT_FIXED_LEN:
        return None
    vals = _EVT_HEADER.unpack_from(payload, 0)
    stamp, mcode, scode, stat, level_code, res1, res2 = vals[:7]
    g = list(vals[7:15])
    p = list(vals[15:25])
    text = ""
    if len(payload) > _EVT_FIXED_LEN:
        raw = payload[_EVT_FIXED_LEN:].split(b"\x00", 1)[0]
        text = _clean_text(raw.decode("gb18030", "replace"))
    cinfo = code_map.get((mcode, scode)) or {}
    mname = cinfo.get("mname") or f"类型{mcode}"
    sname = cinfo.get("sname") or f"子类型{scode}"
    if mcode == 3:
        kind = "alarm"
        parsed = _parse_alarm_text(text)
        name = parsed["name"]
        decs = parsed.get("decs") or ""
        if parsed.get("trigger") is None:
            summary = f"告警：{name}" + (f"（{decs}）" if decs else "")
        else:
            summary = name + (f"：{decs}" if decs else "")
    elif mcode == 4:
        kind = "decision"
        m = _DECISION_RE.search(text)
        state = (m.group(1).strip() if m else text.replace("决策状态切换", "").strip())
        state = state.rstrip(":：").strip() or "未知状态"
        parsed = {"state": state}
        summary = f"决策状态 → {state}"
    elif mcode == 2:
        kind = "task"
        if scode == 1:
            parsed = _parse_task_text(text)
            if parsed:
                summary = (
                    f"新任务 #{parsed['tid']} · {parsed['task_src']} · "
                    f"{parsed['mission_type']} · {parsed['move_type']} · "
                    f"目标 ({parsed['target'][0]}, {parsed['target'][1]})"
                )
            else:
                parsed = {}
                summary = _one_line(text, 110) or f"{mname}/{sname}"
        elif scode == 4:
            parsed = _parse_action_text(text)
            if parsed:
                tx, ty, tth = parsed["target"]
                summary = f"动作下发：{parsed['tsk_type']} → 目标 ({tx}, {ty}, {tth / 1000:.1f}°)"
                if parsed.get("task_num", 1) > 1:
                    summary = f"动作下发（{parsed['task_num']} 项）：{parsed['tsk_type']} → ({tx}, {ty})"
            elif "取消" in text:
                parsed = {}
                summary = "、".join(_one_line(x, 40) for x in text.splitlines() if x.strip())
            else:
                parsed = {}
                summary = _one_line(text, 110) or "动作下发"
        elif scode == 5:
            parsed = {}
            summary = "动作结果：" + _one_line(" / ".join(x for x in text.splitlines() if x.strip()), 100)
        elif scode == 6:
            m = _STATUS_RE.search(text)
            if m:
                frm = m.group("from").strip()
                to = m.group("to").strip()
                parsed = {"from": frm, "to": to}
                summary = f"任务状态：{frm} → {to}"
            else:
                parsed = {}
                summary = _one_line(text, 110) or "任务状态切换"
        else:
            parsed = {}
            summary = _one_line(text, 120) or f"{mname}/{sname}"
    else:
        kind = "sdk"
        parsed = {}
        summary = _one_line(text, 120) or f"{mname}/{sname}"

    x, y, theta_mdeg = g[0], g[1], g[2]
    has_pos = bool(x or y)
    level = _event_level(mcode, scode, kind, parsed)
    ev: dict[str, Any] = {
        "seq": seq,
        "file": file_name,
        "wall_ms": int(stamp),
        "mcode": mcode,
        "scode": scode,
        "stat": stat,
        "level_code": level_code,
        "mname": mname,
        "sname": sname,
        "category": f"{mname}/{sname}",
        "kind": kind,
        "level": level,
        "summary": summary,
        "text": text,
        "has_pos": has_pos,
        "x": int(x),
        "y": int(y),
        "theta": round(theta_mdeg / 1000.0, 1) if has_pos else None,
        "params": p,
    }
    if parsed:
        if kind == "alarm":
            ev["alarm"] = parsed
        elif kind == "decision":
            ev["state"] = parsed["state"]
        else:
            ev["task"] = parsed
    return ev


def load_evt_records(path: Path) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    with open(path, "rb") as fh:
        cs = ChunkStream(fh, allow_tail_truncation=True)
        try:
            _header, meta, schemas, session = read_hiklog_intro(cs)
        except HiklogError as e:
            raise EvtLogError(f"不是有效的 EVT 日志：{e}")
        try:
            stream = cs.read_remaining()
        except Exception as e:
            raise EvtLogError(f"读取 EVT 日志失败：{e}")
    code_map, comm = _parse_description(meta)
    events: list[dict[str, Any]] = []
    pos = 0
    n = len(stream)
    seq = 0
    while pos + 4 <= n:
        if stream[pos:pos + 2] != b"\xa5\x5a":
            break
        sid = struct.unpack_from("<H", stream, pos + 2)[0]
        sch = schemas.get(sid)
        if sch is None or pos + 4 + sch.size > n:
            break
        payload = stream[pos + 4:pos + 4 + sch.size]
        pos += 4 + sch.size
        if sch.name == "evt" or sch.name.startswith("evt_c"):
            ev = _build_event(payload, path.name, code_map, seq)
            if ev is not None:
                events.append(ev)
                seq += 1
    events.sort(key=lambda e: (e["wall_ms"], e["seq"]))
    info = {
        "session": session,
        "meta": meta,
        "comm_param_des": comm,
        "truncated_tail": cs.truncated_tail,
        "stream_unused": max(0, n - pos),
    }
    return meta, info, events


def summarize_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    by_mcode: Counter[str] = Counter()
    by_scode: Counter[str] = Counter()
    by_category: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    level_counts: Counter[str] = Counter()
    for e in events:
        by_mcode[str(e["mcode"])] += 1
        by_scode[f"{e['mcode']}/{e['scode']}"] += 1
        by_category[e["category"]] += 1
        by_kind[e["kind"]] += 1
        level_counts[e["level"]] += 1
    return {
        "total": len(events),
        "by_mcode": dict(by_mcode),
        "by_scode": dict(by_scode),
        "by_category": dict(by_category),
        "by_kind": dict(by_kind),
        "levels": dict(level_counts),
        "alarms": sum(1 for e in events if e["kind"] == "alarm"),
        "decisions": sum(1 for e in events if e["kind"] == "decision"),
        "task_events": sum(1 for e in events if e["kind"] == "task"),
    }


def aggregate_alarms(events: list[dict[str, Any]], end_ms: int | None = None) -> list[dict[str, Any]]:
    alarms = [e for e in events if e.get("kind") == "alarm" and e.get("alarm")]
    alarms.sort(key=lambda e: (e["wall_ms"], e["seq"]))
    groups: dict[tuple, dict[str, Any]] = {}
    open_starts: dict[tuple, dict[str, Any]] = {}
    for e in alarms:
        a = e["alarm"]
        name = a.get("name") or "未知告警"
        # 告警触发/恢复事件的 code 可能不同（恢复时常为 0），按 (m, s, 名称) 配对
        key = (a.get("m"), a.get("s"), name)
        g = groups.get(key)
        if g is None:
            tbl_name = a.get("table_name") or ""
            g = {
                "key": "|".join(str(x) for x in key),
                "title": name,
                "table_name": tbl_name if tbl_name and tbl_name not in name and name not in tbl_name else "",
                "m": a.get("m"),
                "s": a.get("s"),
                "code": a.get("code") or 0,
                "codes": [],
                "severity": e["sname"],
                "level": e["level"],
                "meaning": a.get("meaning") or "",
                "advice": a.get("advice") or "",
                "code_names": [],
                "decs_values": [],
                "occurrences": [],
                "first_ms": e["wall_ms"],
                "last_ms": e["wall_ms"],
            }
            groups[key] = g
        if a.get("code"):
            if a["code"] not in g["codes"]:
                g["codes"].append(a["code"])
            if not g["code"]:
                g["code"] = a["code"]
        if a.get("code_name") and a["code_name"] not in g["code_names"]:
            g["code_names"].append(a["code_name"])
            if not g["advice"]:
                entry = rcd_mapping.lookup_algorithm_alarm(a["code"])
                g["advice"] = str((entry or {}).get("advice") or "").strip()
            if g["advice"] and a.get("advice") and a["advice"] not in g["advice"]:
                g["advice"] = f"{g['advice']}\n{a['advice']}"
        if a.get("meaning") and not g["meaning"]:
            g["meaning"] = a["meaning"]
        decs = (a.get("decs") or "").strip()
        if decs and decs not in g["decs_values"]:
            g["decs_values"].append(decs)
        g["last_ms"] = e["wall_ms"]
        trig = a.get("trigger")
        if trig == 1:
            prev = open_starts.pop(key, None)
            if prev is not None:
                g["occurrences"].append(_occurrence(prev, None))
            open_starts[key] = e
        elif trig == 0:
            start = open_starts.pop(key, None)
            if start is not None:
                g["occurrences"].append(_occurrence(start, e))
        else:
            g["occurrences"].append(_occurrence(e, None))
    for key, start in open_starts.items():
        groups[key]["occurrences"].append(_occurrence(start, None))

    out: list[dict[str, Any]] = []
    for g in groups.values():
        occ = g["occurrences"]
        occ.sort(key=lambda o: o["start_ms"])
        total_dur = sum(o["duration_ms"] or 0 for o in occ if not o["ongoing"])
        g["count"] = len(occ)
        g["closed_count"] = sum(1 for o in occ if not o["ongoing"])
        g["ongoing"] = any(o["ongoing"] for o in occ)
        g["total_duration_ms"] = total_dur
        g["first_ms"] = occ[0]["start_ms"] if occ else g["first_ms"]
        g["last_ms"] = max((o["end_ms"] or o["start_ms"]) for o in occ) if occ else g["last_ms"]
        if len(occ) > 30:
            g["occurrences"] = occ[:30]
            g["occurrences_truncated"] = True
        out.append(g)
    out.sort(key=lambda g: (0 if g["level"] == "error" else 1, -g["count"], g["first_ms"]))
    return out


def _occurrence(start: dict[str, Any], end: dict[str, Any] | None) -> dict[str, Any]:
    ongoing = end is None
    duration = None if ongoing else max(0, end["wall_ms"] - start["wall_ms"])
    decs = (start.get("alarm") or {}).get("decs") or ""
    return {
        "start_ms": start["wall_ms"],
        "end_ms": None if end is None else end["wall_ms"],
        "duration_ms": duration,
        "ongoing": ongoing,
        "x": start.get("x") if start.get("has_pos") else None,
        "y": start.get("y") if start.get("has_pos") else None,
        "theta": start.get("theta") if start.get("has_pos") else None,
        "decs": decs,
        "file": start.get("file"),
    }


def aggregate_decisions(
    events: list[dict[str, Any]],
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> dict[str, Any]:
    changes = [e for e in events if e.get("kind") == "decision" and e.get("state")]
    changes.sort(key=lambda e: (e["wall_ms"], e["seq"]))
    clean: list[dict[str, Any]] = []
    for e in changes:
        if clean and clean[-1]["state"] == e["state"]:
            continue
        clean.append(e)
    if not clean:
        return {"states": [], "spans": [], "counts": [], "waiting_ms": 0, "changes": 0}
    t0 = start_ms if start_ms is not None else clean[0]["wall_ms"]
    t_end = end_ms if end_ms is not None else clean[-1]["wall_ms"]
    spans: list[dict[str, Any]] = []
    for i, e in enumerate(clean):
        seg_start = t0 if i == 0 else e["wall_ms"]
        seg_end = clean[i + 1]["wall_ms"] if i + 1 < len(clean) else t_end
        if seg_end < seg_start:
            seg_end = seg_start
        spans.append(
            {
                "state": e["state"],
                "level": _decision_level(e["state"]),
                "start_ms": seg_start,
                "end_ms": seg_end,
                "duration_ms": seg_end - seg_start,
                "initial": i == 0,
            }
        )
    counts: dict[str, dict[str, Any]] = {}
    for sp in spans:
        c = counts.setdefault(
            sp["state"],
            {"state": sp["state"], "level": sp["level"], "count": 0, "duration_ms": 0},
        )
        c["count"] += 1
        c["duration_ms"] += sp["duration_ms"]
    waiting_ms = sum(sp["duration_ms"] for sp in spans if sp["level"] in ("alarm", "error"))
    return {
        "states": sorted(counts.values(), key=lambda c: -c["duration_ms"]),
        "spans": spans,
        "counts": sorted(counts.values(), key=lambda c: -c["count"]),
        "waiting_ms": waiting_ms,
        "changes": len(clean),
    }


def _strip_state_code(text: str) -> tuple[str, str]:
    m = _STATE_CODE_RE.search(text.strip())
    if not m:
        return text.strip(), ""
    return text[: m.start()].strip(), m.group(1)


def aggregate_tasks(
    events: list[dict[str, Any]],
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> dict[str, Any]:
    tasks: dict[int | str, dict[str, Any]] = {}
    for e in events:
        if e.get("kind") != "task" or e["scode"] != 1:
            continue
        t = e.get("task") or {}
        tid = t.get("tid", "unknown")
        g = tasks.setdefault(
            tid,
            {
                "tid": tid,
                "task_src": t.get("task_src") or "",
                "mission_type": t.get("mission_type") or "",
                "task_type": t.get("task_type") or "",
                "move_types": [],
                "target": t.get("target"),
                "current": t.get("cur"),
                "max_vel": t.get("max_vel"),
                "count": 0,
                "first_ms": e["wall_ms"],
                "last_ms": e["wall_ms"],
            },
        )
        g["count"] += 1
        g["first_ms"] = min(g["first_ms"], e["wall_ms"])
        g["last_ms"] = max(g["last_ms"], e["wall_ms"])
        mv = t.get("move_type")
        if mv and mv not in g["move_types"]:
            g["move_types"].append(mv)
        if t.get("target"):
            g["target"] = t["target"]
            g["current"] = t.get("cur")
        if t.get("task_type"):
            g["task_type"] = t["task_type"]
        if t.get("mission_type"):
            g["mission_type"] = t["mission_type"]
    task_list = sorted(tasks.values(), key=lambda t: t["first_ms"])

    switches: list[dict[str, Any]] = []
    for e in events:
        if e.get("kind") != "task" or e["scode"] != 6:
            continue
        t = e.get("task") or {}
        if "from" not in t:
            continue
        frm, frm_code = _strip_state_code(t["from"])
        to, to_code = _strip_state_code(t["to"])
        switches.append(
            {
                "wall_ms": e["wall_ms"],
                "from": frm,
                "from_code": frm_code,
                "to": to,
                "to_code": to_code,
            }
        )
    switches.sort(key=lambda s: s["wall_ms"])
    spans: list[dict[str, Any]] = []
    if switches:
        t0 = start_ms if start_ms is not None else switches[0]["wall_ms"]
        t_end = end_ms if end_ms is not None else switches[-1]["wall_ms"]
        for i, sw in enumerate(switches):
            seg_start = sw["wall_ms"]
            seg_end = switches[i + 1]["wall_ms"] if i + 1 < len(switches) else t_end
            spans.append(
                {
                    "state": sw["to"],
                    "level": "normal",
                    "start_ms": seg_start,
                    "end_ms": max(seg_start, seg_end),
                }
            )
        if spans and spans[0]["start_ms"] > t0:
            spans.insert(
                0,
                {
                    "state": "任务执行中",
                    "level": "normal",
                    "start_ms": t0,
                    "end_ms": spans[0]["start_ms"],
                },
            )
    action_counts: Counter[str] = Counter()
    for e in events:
        if e.get("kind") == "task" and e["scode"] == 4:
            action_counts[e["summary"]] += 1
    return {
        "tasks": task_list,
        "switches": switches,
        "spans": spans,
        "action_count": sum(1 for e in events if e.get("kind") == "task" and e["scode"] == 4),
        "result_count": sum(1 for e in events if e.get("kind") == "task" and e["scode"] == 5),
        "state_machine_count": sum(1 for e in events if e.get("kind") == "task" and e["scode"] == 2),
    }


def filter_events(
    events: list[dict[str, Any]],
    *,
    kind: str | None = None,
    level: str | None = None,
    mcode: int | None = None,
    scode: int | None = None,
    keyword: str | None = None,
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> list[dict[str, Any]]:
    kw = (keyword or "").strip().lower()
    out: list[dict[str, Any]] = []
    for e in events:
        if kind and kind != "all":
            if kind == "alert":
                if e["level"] == "normal":
                    continue
            elif e["kind"] != kind:
                continue
        if level and level != "all":
            if level == "alert":
                if e["level"] == "normal":
                    continue
            elif e["level"] != level:
                continue
        if mcode is not None and e["mcode"] != mcode:
            continue
        if scode is not None and e["scode"] != scode:
            continue
        if start_ms is not None and e["wall_ms"] < start_ms:
            continue
        if end_ms is not None and e["wall_ms"] > end_ms:
            continue
        if kw:
            hay = f"{e['category']} {e['summary']} {e['text']}".lower()
            if kw not in hay:
                continue
        out.append(e)
    return out


def trajectory_points(events: list[dict[str, Any]], max_points: int = 2000) -> list[list[int]]:
    pts = [(e["x"], e["y"]) for e in events if e.get("has_pos")]
    if not pts:
        return []
    if len(pts) > max_points:
        step = len(pts) / max_points
        pts = [pts[int(i * step)] for i in range(max_points)]
    return [[int(x), int(y)] for x, y in pts]


class EvtLog:
    def __init__(self, path: str | Path, name: str | None = None):
        self.path = Path(path)
        self.name = name or self.path.name
        self.file_size = self.path.stat().st_size if self.path.exists() else 0
        self.meta, self.info, self.events = load_evt_records(self.path)
        if self.name != self.path.name:
            for e in self.events:
                e["file"] = self.name
        self.start_ms = min((e["wall_ms"] for e in self.events), default=None)
        self.end_ms = max((e["wall_ms"] for e in self.events), default=None)
        self.duration = ((self.end_ms - self.start_ms) / 1000.0) if self.events else 0.0
        self._summary: dict[str, Any] | None = None
        self._alarms: list[dict[str, Any]] | None = None
        self._decisions: dict[str, Any] | None = None
        self._tasks: dict[str, Any] | None = None

    def summary(self) -> dict[str, Any]:
        if self._summary is None:
            self._summary = summarize_events(self.events)
        return self._summary

    def alarms(self) -> list[dict[str, Any]]:
        if self._alarms is None:
            self._alarms = aggregate_alarms(self.events, self.end_ms)
        return self._alarms

    def decisions(self) -> dict[str, Any]:
        if self._decisions is None:
            self._decisions = aggregate_decisions(self.events, self.start_ms, self.end_ms)
        return self._decisions

    def tasks(self) -> dict[str, Any]:
        if self._tasks is None:
            self._tasks = aggregate_tasks(self.events, self.start_ms, self.end_ms)
        return self._tasks

    def file_info(self) -> dict[str, Any]:
        s = self.summary()
        alarms = self.alarms()
        return {
            "name": self.name,
            "size": self.file_size,
            "type": "evt",
            "session": self.info.get("session"),
            "event_count": s["total"],
            "alarm_count": s["alarms"],
            "alarm_group_count": len(alarms),
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration": round(self.duration, 3),
            "truncated_tail": bool(self.info.get("truncated_tail")),
            "stream_unused": self.info.get("stream_unused", 0),
        }