"""接口返回体压缩：省 token 的主力。

一次 ``GET /api/rcs/robot_detail`` 这类调用随随便便就是 20~60 KB JSON，原样塞进
对话历史里，一轮就把预算吃光。这里在把结果交给模型之前做一次结构化压缩：

1. **信封解包** —— ``{code, msg, data}`` / ``{result}`` / ``{rows}`` 这类包装层去掉；
2. **凭据掩码** —— ``password`` / ``token`` / ``api_key`` 等键的值替换成 ``"***"``。
   ``/api/get_config`` 会返回 RCS、AGV、EXMQ 的明文密码，这条是硬要求；
3. **噪声键丢弃** —— ``base64`` / ``image`` / ``raw`` / ``yuv`` 之类整段没用的大字段；
4. **空值丢弃** —— ``null`` / ``""`` / ``[]`` / ``{}`` 对模型没有信息量；
5. **长字符串截断** —— 保留前若干字符并标注原长度，日志类字段可另配上限；
6. **列表截断** —— 默认最多 30 行，并明确给出 ``total`` 与 ``truncated``，
   让模型知道"还有 120 条没看到"，从而自己带 ``fields``/``limit`` 重取；
7. **字节预算** —— 超预算时逐级收紧（更少行、更短字符串），最后仍超就硬截断并
   附上提示，绝不把 200 KB 灌进上下文。

所有裁剪都会在返回里留下可见的提示键，模型能据此判断信息不完整并重新查询。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

# 命中即掩码（值替换为 "***"）。覆盖 config.toml 里出现过的所有凭据字段。
_MASK_KEY_RE = re.compile(
    r"(?:^|_)(?:pass(?:word|wd)?|secret|token|api_?key|apikey|credential"
    r"|authorization|cookie|private_?key|access_?key|pwd)$",
    re.I,
)

# 命中即整键丢弃：这类值对语言模型毫无用处，且动辄几百 KB。
_DROP_KEY_RE = re.compile(
    r"^(?:base64|b64|image|img|yuv|rgba?|png|jpg|jpeg|blob|bytes|filecontent"
    r"|file_content|content_base64|raw_data|binary|hexdump)$",
    re.I,
)

# 单层包装信封：只在"包装键 + 少量状态键"同时满足时才解包，避免误伤业务字段。
_ENVELOPE_KEYS = ("data", "result", "results", "rows", "obj", "payload")
_STATUS_KEYS = {
    "code", "msg", "message", "status", "success", "error", "err", "errno"
    "total", "count", "ok", "result_code", "result_msg",
}

# 整段像 base64/十六进制大对象（不含空格、长度超限）→ 用占位符替代
_BLOB_MIN_CHARS = 400
_HEXISH_RE = re.compile(r"^[A-Za-z0-9+/=\s]{400,}$")

_MAX_DEPTH = 7


@dataclass
class ShrinkStats:
    """本次压缩的代价统计，随结果一起返回，便于前端展示"省了多少"。"""

    rows_dropped: int = 0
    keys_masked: int = 0
    keys_dropped: int = 0
    nulls_dropped: int = 0
    strings_cut: int = 0
    blobs_cut: int = 0
    depth_cut: int = 0
    fields_matched: int = 0
    levels_used: int = 1
    raw_bytes: int = 0
    out_bytes: int = 0
    hints: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "rows_dropped": self.rows_dropped,
            "keys_masked": self.keys_masked,
            "keys_dropped": self.keys_dropped,
            "strings_cut": self.strings_cut,
            "blobs_cut": self.blobs_cut,
            "raw_bytes": self.raw_bytes,
            "out_bytes": self.out_bytes,
        }


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _looks_like_blob(text: str) -> bool:
    if len(text) < _BLOB_MIN_CHARS:
        return False
    # 正常文本里几乎不会出现这么长且只有 base64 字符的段
    return bool(_HEXISH_RE.match(text)) and " " not in text.strip()[:50]


def _unwrap_envelope(value: Any) -> tuple[Any, bool]:
    """拆掉 ``{code,msg,data}`` 这类外层包装。返回 (值, 是否解包)。"""
    if not isinstance(value, dict) or len(value) > 6:
        return value, False
    payload_keys = [k for k in value if k.lower() in _ENVELOPE_KEYS]
    if len(payload_keys) != 1:
        return value, False
    others = [k for k in value if k not in payload_keys]
    if any(k.lower() not in _STATUS_KEYS for k in others):
        return value, False
    inner = value[payload_keys[0]]
    if not isinstance(inner, (dict, list)):
        return value, False
    # 业务状态非成功时保留外层，否则模型看不到失败原因
    for k in others:
        v = value[k]
        if k.lower() == "code" and isinstance(v, (int, str)) and str(v) not in ("0", "200", "ok", "success"):
            return value, False
        if k.lower() == "success" and v is False:
            return value, False
    return inner, True


def _cut_string(text: str, limit: int, stats: ShrinkStats) -> str:
    if len(text) <= limit:
        return text
    stats.strings_cut += 1
    return f"{text[:limit]}…(+{len(text) - limit}字)"


def _walk(value: Any, opts: dict, stats: ShrinkStats, depth: int, path: str) -> Any:
    if depth > _MAX_DEPTH:
        stats.depth_cut += 1
        if isinstance(value, (dict, list)):
            return f"<嵌套过深: {type(value).__name__} len={len(value)}>"
        return value

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, raw in value.items():
            name = str(key)
            low = name.lower()
            if _MASK_KEY_RE.search(low):
                if not _is_empty(raw):
                    stats.keys_masked += 1
                out[name] = "***"
                continue
            if _DROP_KEY_RE.match(low):
                if isinstance(raw, str):
                    stats.blobs_cut += 1
                    out[name] = f"<已省略 {low}: {len(raw)} 字符>"
                else:
                    stats.keys_dropped += 1
                continue
            if _is_empty(raw):
                if opts["keep_empty"]:
                    out[name] = raw
                else:
                    stats.nulls_dropped += 1
                continue
            child = _walk(raw, opts, stats, depth + 1, f"{path}.{name}")
            # 递归后变成空的容器（内部全是 null）也没必要留
            if not opts["keep_empty"] and _is_empty(child) and isinstance(raw, (dict, list)):
                stats.nulls_dropped += 1
                continue
            out[name] = child
        return out

    if isinstance(value, (list, tuple)):
        items = list(value)
        # 标量列表对模型通常是"候选值集合"，允许更多条
        limit = opts["row_limit"] if any(isinstance(i, (dict, list)) for i in items) else opts["scalar_limit"]
        if len(items) <= limit:
            return [_walk(i, opts, stats, depth + 1, path) for i in items]
        stats.rows_dropped += len(items) - limit
        kept = [_walk(i, opts, stats, depth + 1, path) for i in items[:limit]]
        kept.append(f"…另有 {len(items) - limit} 项未展示（可提高 limit 或用 fields 只取需要的字段）")
        return kept

    if isinstance(value, bool) or value is None:
        return value

    if isinstance(value, float):
        if math.isfinite(value):
            return round(value, 3)
        return str(value)

    if isinstance(value, int):
        return value

    text = value if isinstance(value, str) else str(value)
    if _looks_like_blob(text):
        stats.blobs_cut += 1
        return f"<已省略大段文本 {len(text)} 字符>"
    return _cut_string(text, opts["str_limit"], stats)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def shrink(
    value: Any,
    *,
    budget_bytes: int = 6000,
    row_limit: int = 30,
    str_limit: int = 220,
    fields: list[str] | None = None,
    keep_empty: bool = False,
) -> tuple[Any, ShrinkStats]:
    """压缩接口返回值。

    :param value: 原始 JSON 可序列化对象
    :param budget_bytes: 交给模型的上限（UTF-8 字节）
    :param row_limit: 对象列表最多保留多少行
    :param str_limit: 单个字符串最多保留多少字符
    :param fields: 字段白名单（大小写不敏感，任意层级命中即保留），模型可主动收窄结果
    :returns: (压缩后的值, 统计)。值仍超预算时会是 ``{"_truncated": "..."}`` 形式。
    """
    stats = ShrinkStats()

    # 先解包再投影，避免模型给的字段名被信封键挡住
    work = value
    for _ in range(4):
        work, unwrapped = _unwrap_envelope(work)
        if not unwrapped:
            break
        stats.hints.append("已解包 {code,msg,data} 信封")

    work = _json_safe(work)
    stats.raw_bytes = len(_dumps(work).encode("utf-8"))

    wanted = [f.strip().lower() for f in fields if f.strip()] if fields else None
    if wanted:
        before = _json_safe(work)
        work = _project(work, wanted, stats)
        work, _ = _unwrap_envelope(work)
        # 模型猜错字段名时，投影会把结果掏空 —— 那样它只会原样再试一次，白烧一轮。
        # 直接把真实字段名回给它。
        if stats.fields_matched == 0:
            result = {
                "_no_such_fields": wanted,
                "_hint": "这些字段在返回里都不存在，可用字段见 available；改用其中几个或直接去掉 fields",
                "available": _collect_keys(before),
            }
            stats.out_bytes = len(_dumps(result).encode("utf-8"))
            return result, stats

    levels = [
        {"row_limit": row_limit, "str_limit": str_limit, "scalar_limit": row_limit * 6, "keep_empty": keep_empty},
        {"row_limit": max(3, row_limit // 4), "str_limit": max(60, str_limit // 3), "scalar_limit": 60, "keep_empty": False},
        {"row_limit": 2, "str_limit": 40, "scalar_limit": 10, "keep_empty": False},
        {"row_limit": 1, "str_limit": 24, "scalar_limit": 4, "keep_empty": False},
    ]

    result = work
    for i, opts in enumerate(levels):
        stats.levels_used = i + 1
        stats.rows_dropped = stats.strings_cut = stats.blobs_cut = 0
        result = _walk(work, opts, stats, 0, "$")
        if isinstance(result, dict):
            result = _annotate(result, stats)
        if len(_dumps(result).encode("utf-8")) <= budget_bytes:
            break

    out = _dumps(result)
    if len(out.encode("utf-8")) > budget_bytes:
        # 兜底：按字节硬切，切完包成对象，保证 JSON 仍然合法
        cut = out.encode("utf-8")[: max(0, budget_bytes - 200)].decode("utf-8", "ignore")
        result = {
            "_truncated": cut,
            "_note": f"结果超过 {budget_bytes} 字节预算已硬截断，请用 fields 只取必要字段或加 limit 重取",
        }
        stats.hints.append("超预算硬截断")
        out = _dumps(result)

    stats.out_bytes = len(out.encode("utf-8"))
    return result, stats


def _annotate(result: dict, stats: ShrinkStats) -> dict:
    """把"我删了东西"这件事告诉模型，否则它会以为看到的就是全部。"""
    notes = []
    if stats.rows_dropped:
        notes.append(f"省略 {stats.rows_dropped} 行")
    if stats.strings_cut:
        notes.append(f"截断 {stats.strings_cut} 段文本")
    if stats.blobs_cut:
        notes.append(f"丢弃 {stats.blobs_cut} 个大字段")
    if stats.keys_masked:
        notes.append("已掩码凭据字段")
    if notes:
        result["_shrink"] = "、".join(notes)
    return result


def _project(value: Any, wanted: list[str], stats: ShrinkStats) -> Any:
    """只保留命中白名单的键（任意层级），并把命中的键名记进统计。"""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).lower() in wanted:
                stats.fields_matched += 1
                out[k] = _project(v, wanted, stats)
            else:
                child = _project(v, wanted, stats)
                if isinstance(child, dict) and child:
                    out[k] = child
                elif isinstance(child, list) and child and not all(c == {} for c in child):
                    out[k] = child
        return out
    if isinstance(value, list):
        return [_project(i, wanted, stats) for i in value]
    return value


def _collect_keys(value: Any, limit: int = 40, depth: int = 0) -> list[str]:
    """列出返回里实际有哪些键，供模型纠正 fields。"""
    found: list[str] = []

    def walk(node: Any, level: int) -> None:
        if len(found) >= limit or level > 3:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                name = str(k)
                if name not in found:
                    found.append(name)
                walk(v, level + 1)
        elif isinstance(node, list):
            for item in node[:3]:
                walk(item, level + 1)

    walk(value, depth)
    return found[:limit]


def _json_safe(value: Any) -> Any:
    """把 datetime / set / numpy 标量等转成可 JSON 化的形式，失败就转字符串。"""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, set):
        value = sorted(value, key=str)
        return [_json_safe(v) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat(sep=" ")
        except Exception:
            pass
    if hasattr(value, "item"):  # numpy 标量
        try:
            return _json_safe(value.item())
        except Exception:
            pass
    return str(value)


def to_tool_text(value: Any, stats: ShrinkStats | None = None) -> str:
    """序列化成给模型的 tool 消息内容（紧凑、不转义中文）。"""
    return _dumps(value)
