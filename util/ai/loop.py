"""agent 循环：工具轮次、上下文压缩、确认中断、用量统计。

token 经济学的三条硬规则都在这里落地：

1. **静态前缀**：系统提示只写"有哪些接口分组 + 三档权限说明"（约 1k token，
   每次请求逐字节一致，吃满前缀缓存），150 条接口清单不进提示，靠 ``search_apis`` 现查；
2. **一轮多查**：``call_api`` 接受 ``calls`` 数组，一轮可并行查 6 个接口。
   每多一轮都要把整段历史重发一遍，减少轮次就是最直接地省 token；
3. **旧结果摘要化**：工具返回体只在"当轮"保留原文，往后被替换成一行摘要
   （``HTTP200 /api/x 12 行``），历史长度不再随轮次线性膨胀。

消息合法性约束：assistant 的每个 ``tool_calls[i].id`` 必须有且只有一条对应的
``role=tool`` 消息，所以一个工具调用里的多条 ``calls`` 结果会聚合成**一条**
tool 消息；需要用户确认的调用整批挂起，确认后再补写。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from loguru import logger

from util.ai import catalog as cat
from util.ai import invoke as api_invoke
from util.ai import provider
from util.ai.errors import AiError
from util.ai.settings import AiConfig, ai_config
from util.ai.shrink import ShrinkStats, shrink, to_tool_text

_MAX_CALLS_PER_ROUND = 6
_KEEP_RECENT_TOOL_ROUNDS = 1


# ────────────────────────────── 工具定义（固定、小） ──────────────────────────────

TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_apis",
            "description": (
                "按关键词检索本系统的 REST 接口，返回 `方法 路径 说明 参数` 一行一条的候选清单。"
                "不确定该调哪个接口时先搜，不要凭记忆猜路径。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "中文或英文关键词，例如 任务/机器人/日志/充电桩/地图/SSH。留空返回全部（受 limit 限制）",
                    },
                    "tag": {"type": "string", "description": "接口分组过滤，例如 rcs、rcms、agvlog"},
                    "limit": {"type": "integer", "description": "最多返回几条，默认 18，最大 40"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_api_schema",
            "description": "取某个接口的参数说明（query/body 字段、类型、是否必填、权限档位）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "api_id": {"type": "string", "description": "形如 'GET /api/rcs/robot_detail'"},
                },
                "required": ["api_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_api",
            "description": (
                "调用本系统接口并返回 JSON。一次最多 6 条 calls，相互独立的查询放在同一轮里"
                "（比如同时查 3 台车），不要分 3 轮查。"
                "请用 fields 只取本次判断需要的字段、用 row_limit 限制行数，避免结果过大被截断。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "calls": {
                        "type": "array",
                        "maxItems": _MAX_CALLS_PER_ROUND,
                        "description": "要调用的接口列表",
                        "items": {
                            "type": "object",
                            "properties": {
                                "method": {
                                    "type": "string",
                                    "enum": ["GET", "POST", "PUT", "DELETE", "PATCH"],
                                },
                                "path": {"type": "string", "description": "以 /api/ 开头的路径"},
                                "query": {"type": "object", "description": "URL 查询参数"},
                                "body": {"description": "请求体；接口标注 body(非对象) 时直接传值本身"},
                                "fields": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": '只保留这些字段名（任意层级），例如 ["carId","status","x","y"]',
                                },
                                "row_limit": {"type": "integer", "description": "列表最多返回多少行，默认 30"},
                            },
                            "required": ["path"],
                        },
                    }
                },
                "required": ["calls"],
            },
        },
    },
]


def system_prompt(config: AiConfig) -> str:
    """静态前缀。内容变化会让整段前缀缓存失效，所以只放目录统计，不放清单。"""
    catalog = cat.get_catalog()
    tags = "、".join(f"{t}({n})" for t, n in catalog.tags_summary())
    return (
        "你是 agvmon 的现场运维助手。agvmon 是一个 AGV/AMR 调度监控系统，"
        f"内置 {catalog.count} 个 REST 接口（分组：{tags}），你通过工具调用它们获取真实数据。\n\n"
        "工作规则：\n"
        "1. 绝不编造数据。任何关于车辆、任务、日志、地图、异常的说法必须来自接口返回；"
        "没查到就直说没查到。\n"
        "2. 不知道调哪个接口时用 search_apis 搜关键词，参数不清楚时用 get_api_schema 看，"
        "不要猜路径或字段名。\n"
        "3. 相互独立的查询放进同一轮 call_api 的 calls 数组（最多 6 条），减少轮次。\n"
        "4. 用 fields 收窄字段、row_limit 限制行数。结果里出现 _shrink/_truncated 说明被裁剪过，"
        "需要更多细节就再查一次，不要脑补。\n"
        "5. 默认只读。write/dangerous 接口会被拒绝或要求用户确认；被挡住时把原因和解决办法"
        "（设置 → AI 助手 → allow_write）告诉用户，不要反复重试。\n"
        "6. 回答用中文、简洁、结论先行：先判断，再列依据（注明来自哪个接口），"
        "最后给可执行的下一步。多车/多任务对比用 markdown 表格。\n"
        "7. 不要用一大段 JSON 复述接口返回，也不要重复输出同一段数据。"
        + (
            "\n8. 现场约定：" + config.system_hint
            if config.system_hint
            else ""
        )
    )


# ────────────────────────────── 会话 ──────────────────────────────


@dataclass
class Session:
    """一次对话的上下文。只放进程内，重启即清空；历史消息由前端每次带回来。"""

    id: str
    messages: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    rounds: int = 0
    api_calls: int = 0
    raw_bytes: int = 0
    out_bytes: int = 0
    usage: dict[str, int] = field(default_factory=lambda: {"prompt": 0, "completion": 0, "total": 0, "cached": 0})
    pending: dict[str, Any] | None = None
    _seen_calls: dict[str, int] = field(default_factory=dict)

    def touch(self) -> None:
        self.last_used = time.time()

    def est_chars(self) -> int:
        return sum(len(json.dumps(m, ensure_ascii=False)) for m in self.messages)


_SESSIONS: dict[str, Session] = {}
_SESSION_TTL = 2 * 3600.0


def get_session(session_id: str | None = None) -> Session:
    _gc_sessions()
    sid = session_id or new_id()
    sess = _SESSIONS.get(sid)
    if sess is None:
        sess = Session(id=sid)
        _SESSIONS[sid] = sess
    sess.touch()
    return sess


def find_session(session_id: str) -> Session | None:
    sess = _SESSIONS.get(session_id)
    if sess:
        sess.touch()
    return sess


def drop_session(session_id: str) -> None:
    _SESSIONS.pop(session_id, None)


def session_count() -> int:
    return len(_SESSIONS)


def new_id() -> str:
    return hashlib.sha1(f"{time.time_ns()}{id(object())}".encode()).hexdigest()[:16]


def _gc_sessions() -> None:
    now = time.time()
    for sid in [s for s, v in _SESSIONS.items() if now - v.last_used > _SESSION_TTL]:
        _SESSIONS.pop(sid, None)


# ────────────────────────────── 主循环 ──────────────────────────────


async def run_turn(
    session: Session,
    user_text: str,
    *,
    config: AiConfig | None = None,
    history: list[dict] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """处理用户一句话，流式产出事件。"""
    config = config or ai_config()
    if not user_text.strip():
        yield {"type": "error", "message": "消息为空"}
        return

    if not session.messages:
        session.messages.append({"role": "system", "content": system_prompt(config)})
        session.messages.extend(_sanitize_history(history or []))

    session.messages.append({"role": "user", "content": user_text})
    # 只在"这一次提问"内去重：车辆状态是实时的，跨轮复用会给模型过期数据
    session._seen_calls.clear()
    errored = None
    async for event in _loop(session, config):
        if event.get("type") == "error":
            errored = event.get("message")
        yield event
    yield _done(session, errored)


async def resume_confirm(
    session: Session,
    confirm_id: str,
    approve: bool,
    *,
    config: AiConfig | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """用户点"确认/取消"后继续被挂起的那批调用。"""
    config = config or ai_config()
    pending = session.pending
    if not pending or pending.get("confirm_id") != confirm_id:
        yield {"type": "error", "message": "确认请求已过期或会话已清理，请重新提问"}
        return
    session.pending = None

    for plan in pending["plans"]:
        if not approve:
            _append_tool(
                session,
                plan["tool_call_id"],
                {"cancelled": True, "reason": "用户拒绝了这次操作，未下发任何指令"},
            )
            yield {
                "type": "tool_result",
                "id": plan["tool_call_id"],
                "ok": False,
                "brief": "用户已取消",
            }
            continue
        for item in plan["items"]:
            yield _announce(item, session.rounds)
            payload, ev = await _run_one(session, item, config, confirmed=True)
            plan.setdefault("_payloads", []).append(payload)
            yield {**ev, "round": session.rounds, "confirmed": True}
        _append_tool(session, plan["tool_call_id"], plan.get("_payloads") or [{"skipped": True}])

    errored = None
    async for event in _loop(session, config):
        if event.get("type") == "error":
            errored = event.get("message")
        yield event
    yield _done(session, errored)


def _announce(item: dict, round_no: int = 0) -> dict:
    """执行前先告诉前端"正在调哪个接口、带什么参数"，长查询不至于一片空白。"""
    return {
        "type": "tool_call",
        "id": item["ui_id"],
        "name": "call_api",
        "method": item["method"],
        "path": item.get("path_clean") or item["path"],
        "tier": item.get("tier", "readonly"),
        "round": round_no,
        "query": item.get("query"),
        "body": _brief_body(item.get("body")),
        "fields": item.get("fields"),
    }


def _brief_body(body: Any, limit: int = 160) -> Any:
    """给前端看的参数摘要：标量原样，容器只给键名，避免把整个请求体回传一遍。"""
    if body is None or isinstance(body, (bool, int, float, str)):
        return body
    if isinstance(body, dict):
        return {k: _brief_body(v, 40) for k, v in list(body.items())[:12]}
    if isinstance(body, list):
        return body[:3] + (["…"] if len(body) > 3 else [])
    return str(body)[:limit]


def _args_brief(args: dict) -> str:
    try:
        text = json.dumps(args, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(args)
    return text[:200]


def _done(session: Session, error: str | None) -> dict:
    done = summary(session)
    done["type"] = "done"
    done["ok"] = error is None
    if error:
        done["error"] = error
    return done


async def _loop(session: Session, config: AiConfig) -> AsyncIterator[dict[str, Any]]:
    while True:
        if session.rounds >= config.max_tool_rounds:
            yield {"type": "status", "message": f"已达最大工具轮次（{config.max_tool_rounds}），停止继续查询"}
            break

        session.rounds += 1
        _fit_context(session, config)
        text_parts: list[str] = []
        tool_calls: list[dict] = []

        try:
            async for ev in provider.stream_chat(session.messages, TOOLS, config=config):
                if ev["type"] == "delta":
                    text_parts.append(ev["text"])
                    yield {"type": "delta", "text": ev["text"]}
                elif ev["type"] == "reasoning":
                    yield {"type": "reasoning", "text": ev["text"], "round": session.rounds}
                elif ev["type"] == "tool_calls":
                    tool_calls = ev["calls"]
                elif ev["type"] == "usage":
                    _add_usage(session, ev["usage"])
                    yield {"type": "usage", "usage": dict(session.usage)}
        except AiError as e:
            yield {"type": "error", "message": str(e)}
            return
        except Exception as e:  # noqa: BLE001 网络/解析异常要变成事件，不能断流
            logger.exception("AI 请求失败")
            yield {"type": "error", "message": f"调用模型失败: {e}"}
            return

        if not tool_calls:
            session.messages.append({"role": "assistant", "content": "".join(text_parts) or "(无输出)"})
            break

        session.messages.append(
            {
                "role": "assistant",
                "content": "".join(text_parts) or None,
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)},
                    }
                    for c in tool_calls
                ],
            }
        )

        plans, hold = _plan_round(tool_calls, config)
        round_no = session.rounds
        for plan in plans:
            if plan["kind"] == "api":
                payloads = []
                for item in plan["items"]:
                    yield _announce(item, round_no)
                    payload, ev = await _run_one(session, item, config)
                    payloads.append(payload)
                    yield {**ev, "round": round_no}
                _append_tool(session, plan["tool_call_id"], payloads)
            else:
                call = plan["call"]
                yield {
                    "type": "tool_call",
                    "id": call["id"],
                    "name": call["name"],
                    "args_brief": _args_brief(call.get("args") or {}),
                    "round": round_no,
                }
                started = time.monotonic()
                content, brief = _run_meta(plan["call"], config)
                _append_text(session, plan["tool_call_id"], content)
                yield {
                    "type": "tool_result", "id": plan["tool_call_id"], "ok": True,
                    "name": call["name"], "brief": brief, "round": round_no,
                    "ms": int((time.monotonic() - started) * 1000),
                }

        if hold:
            confirm_id = new_id()
            session.pending = {"confirm_id": confirm_id, "plans": hold}
            yield {
                "type": "confirm_required",
                "confirm_id": confirm_id,
                "calls": [
                    {
                        "method": i["method"],
                        "path": i["path"],
                        "query": i.get("query"),
                        "body": i.get("body"),
                        "tier": i.get("tier"),
                    }
                    for plan in hold
                    for i in plan["items"]
                ],
            }
            return


# ────────────────────────────── 单轮计划 ──────────────────────────────


def _plan_round(tool_calls: list[dict], config: AiConfig) -> tuple[list[dict], list[dict]]:
    """拆成本轮要执行的计划，并挑出需要用户确认的整体挂起项。"""
    plans: list[dict] = []
    hold: list[dict] = []
    catalog = cat.get_catalog()

    for call in tool_calls:
        if call["name"] != "call_api":
            plans.append({"kind": "meta", "tool_call_id": call["id"], "call": call})
            continue
        items = _flatten_calls(call)
        for item in items:
            _attach_policy(item, catalog, config)
        if any(i.get("confirm") for i in items):
            hold.append({"kind": "api", "tool_call_id": call["id"], "items": items})
        else:
            plans.append({"kind": "api", "tool_call_id": call["id"], "items": items})
    return plans, hold


def _attach_policy(item: dict, catalog: cat.Catalog, config: AiConfig) -> None:
    try:
        path = api_invoke.normalize_path(item["path"])
    except AiError as e:
        item["path_clean"] = item["path"]
        item["deny"] = str(e)
        return
    item["path_clean"] = path
    spec = catalog.get(f"{item['method']} {path}")
    policy = api_invoke.check_policy(item["method"], path, spec, config)
    item["tier"] = policy["tier"]
    item["confirm"] = bool(policy["confirm"])
    if not policy["allow"]:
        item["deny"] = policy["reason"]


def _flatten_calls(call: dict) -> list[dict]:
    args = call.get("args") or {}
    raw = args.get("calls")
    if not isinstance(raw, list) or not raw:
        raw = [args] if args.get("path") else []
    out = []
    for i, item in enumerate(raw[:_MAX_CALLS_PER_ROUND]):
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "ui_id": f"{call['id']}#{i}",
                "method": str(item.get("method") or "GET").upper(),
                "path": str(item.get("path") or ""),
                "query": item.get("query") if isinstance(item.get("query"), dict) else None,
                "body": item.get("body"),
                "fields": item.get("fields") if isinstance(item.get("fields"), list) else None,
                "row_limit": item.get("row_limit"),
            }
        )
    if not out:
        out.append(
            {
                "ui_id": f"{call['id']}#0",
                "method": "GET",
                "path": "",
                "query": None,
                "body": None,
                "fields": None,
                "row_limit": None,
                "deny": "call_api 缺少 calls/参数，请给出 path",
            }
        )
    return out


async def _run_one(session: Session, item: dict, config: AiConfig, *, confirmed: bool = False) -> tuple[dict, dict]:
    """执行一条接口调用，返回 (给模型的结果, 给前端的事件)。不写消息。"""
    path = item.get("path_clean") or item["path"]
    method = item["method"]
    ui_id = item["ui_id"]

    if item.get("deny"):
        payload = {"blocked": True, "reason": item["deny"]}
        return payload, {
            "type": "tool_result", "id": ui_id, "ok": False, "method": method, "path": path,
            "brief": f"被拒绝：{item['deny'][:90]}",
        }

    key = _call_key(method, path, item.get("query"), item.get("body"))
    if key in session._seen_calls:
        payload = {"duplicate": True, "note": "本次会话已用完全相同的参数调用过该接口，结果见上文，未重复返回"}
        return payload, {
            "type": "tool_result", "id": ui_id, "ok": True, "method": method, "path": path,
            "duplicate": True, "brief": "重复调用，省略返回",
        }

    session.api_calls += 1
    started = time.monotonic()
    try:
        result = await api_invoke.call_api(
            method, path, query=item.get("query"), body=item.get("body"),
            config=config, confirmed=confirmed,
        )
        # 先压缩 handler 自己的返回（顺带解包它的 {code,msg,data} 信封），
        # 再由我们套上 http/path —— 反过来做会被解包逻辑把状态码一起丢掉。
        compact, stats = shrink(
            result["data"],
            budget_bytes=config.result_budget_bytes,
            row_limit=_int_or(item.get("row_limit"), config.list_row_limit),
            str_limit=config.str_limit,
            fields=item.get("fields"),
        )
        compact = {
            "http": result["status"],
            "path": f"{method} {path}",
            "data": compact if isinstance(compact, (dict, list)) else {"value": compact},
        }
        ok = bool(result["ok"])
    except AiError as e:
        compact, stats, ok = {"error": str(e)}, ShrinkStats(), False
    except Exception as e:  # noqa: BLE001
        logger.exception("AI 调用接口异常")
        compact, stats, ok = {"error": f"调用 {method} {path} 异常: {e}"}, ShrinkStats(), False

    session.raw_bytes += stats.raw_bytes
    session.out_bytes += stats.out_bytes
    session._seen_calls[key] = session.api_calls
    return compact, {
        "type": "tool_result",
        "id": ui_id,
        "ok": ok,
        "method": method,
        "path": path,
        "brief": _result_brief(compact, ok),
        "ms": int((time.monotonic() - started) * 1000),
        "raw_bytes": stats.raw_bytes,
        "out_bytes": stats.out_bytes,
        "saved": max(0, stats.raw_bytes - stats.out_bytes),
        "stats": stats.as_dict(),
    }


def _run_meta(call: dict, config: AiConfig) -> tuple[str, str]:  # noqa: ARG001
    name = call["name"]
    args = call.get("args") or {}
    catalog = cat.get_catalog()
    if name == "search_apis":
        limit = min(40, max(1, _int_or(args.get("limit"), 18)))
        content = catalog.index_text(
            str(args.get("keyword") or ""), limit=limit, tag=str(args.get("tag") or "")
        )
    elif name == "get_api_schema":
        spec = catalog.get(str(args.get("api_id") or ""))
        content = spec.detail() if spec else f"找不到接口 {args.get('api_id')}，先用 search_apis 搜关键词"
    else:
        content = json.dumps({"error": f"未知工具 {name}"}, ensure_ascii=False)
    return content, (content if len(content) < 200 else content[:200] + "…")


def _append_tool(session: Session, tool_call_id: str, payload: Any) -> None:
    """写回工具结果。

    OpenAI 要求 assistant 声明的每个 tool_call_id 有且只有一条 tool 消息，所以
    一次 call_api 里的多条 calls 会聚合；但只有一条时不必再套一层数组 —— 对模型
    更好读，也少几个 token。
    """
    if isinstance(payload, list) and len(payload) == 1:
        payload = payload[0]
    content = to_tool_text(payload) if not isinstance(payload, str) else payload
    session.messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": content})


def _append_text(session: Session, tool_call_id: str, text: str) -> None:
    session.messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": text})


# ────────────────────────────── 上下文压缩 ──────────────────────────────


def _fit_context(session: Session, config: AiConfig) -> None:
    """把过旧的工具结果换成一行摘要，保住 token。"""
    if session.est_chars() <= config.max_context_chars:
        return

    keep_from = _tail_round_index(session.messages, _KEEP_RECENT_TOOL_ROUNDS)
    changed = False
    for i, msg in enumerate(session.messages):
        if session.est_chars() <= config.max_context_chars:
            break
        if i >= keep_from or msg.get("role") != "tool":
            continue
        text = msg.get("content") or ""
        if len(text) < 260 or text.startswith("[旧结果]"):
            continue
        msg["content"] = f"[旧结果已摘要] {_digest(text)}"
        changed = True
    if changed:
        session._seen_calls.clear()  # 原文已不在上下文里，不能再用"重复调用"省略

    while session.est_chars() > config.max_context_chars and len(session.messages) > 6:
        idx = next((j for j in range(1, len(session.messages)) if session.messages[j].get("role") == "user"), None)
        if idx is None or idx + 1 >= len(session.messages):
            break
        del session.messages[idx : idx + 2]


def _tail_round_index(messages: list[dict], rounds: int) -> int:
    """返回"最后 rounds 个 assistant 轮"的起始下标。"""
    seen = 0
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "assistant":
            seen += 1
            if seen > rounds:
                return i + 1
    return 0


def _digest(text: str) -> str:
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return f"{len(text)} 字符结果"
    if isinstance(obj, dict):
        return _digest_one(obj)
    if isinstance(obj, list):
        parts = [_digest_one(o) for o in obj[:3]]
        tail = f" 等{len(obj)}次调用" if len(obj) > 3 else ""
        return "; ".join(p for p in parts if p) + tail
    return f"{len(text)} 字符结果"


def _digest_one(obj: dict) -> str:
    """一条工具结果的摘要行：保住"查了哪个接口、拿到多少行、有没有被裁"。"""
    if not isinstance(obj, dict):
        return ""
    rows = _count_rows(obj.get("data"))
    bits = [
        f"HTTP{obj['http']}" if obj.get("http") else "",
        obj.get("path") or "",
        f"{rows} 行" if rows else "",
        "已省略" if obj.get("_truncated") or obj.get("_shrink") else "",
    ]
    joined = " ".join(b for b in bits if b)
    return joined or "一次调用结果"


def _count_rows(data: Any) -> int:
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                return len(value)
        return 1 if data else 0
    return 0 if data is None else 1


def _result_brief(compact: Any, ok: bool) -> str:
    if isinstance(compact, dict):
        if compact.get("blocked"):
            return f"被拒绝：{str(compact.get('reason', ''))[:80]}"
        if compact.get("error"):
            return f"失败：{str(compact['error'])[:80]}"
        data = compact.get("data")
        if isinstance(data, dict) and data.get("_no_such_fields"):
            return "fields 没命中，已把可用字段回给模型"
        if isinstance(data, dict) and data.get("cancelled"):
            return "用户已取消"
        return f"HTTP {compact.get('http')} · {_count_rows(data)} 行" + ("" if ok else " · 失败")
    return "已返回"


def _add_usage(session: Session, usage: dict) -> None:
    for k in ("prompt", "completion", "total", "cached"):
        session.usage[k] = session.usage.get(k, 0) + int(usage.get(k) or 0)


def _call_key(method: str, path: str, query: Any, body: Any) -> str:
    payload = json.dumps([method.upper(), path, query or {}, body], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def _int_or(value: Any, fallback: int) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return fallback


_ALLOWED_ROLES = ("user", "assistant")


def _sanitize_history(history: list[dict]) -> list[dict]:
    """前端带回的历史只接受纯文本 user/assistant，最多最近 20 条。"""
    out: list[dict] = []
    for item in history[-20:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in _ALLOWED_ROLES or not isinstance(content, str) or not content.strip():
            continue
        out.append({"role": role, "content": content[:4000]})
    return out


def summary(session: Session) -> dict:
    """给前端展示"这次省了多少 token"。"""
    return {
        "session_id": session.id,
        "rounds": session.rounds,
        "api_calls": session.api_calls,
        "raw_bytes": session.raw_bytes,
        "out_bytes": session.out_bytes,
        "saved_bytes": max(0, session.raw_bytes - session.out_bytes),
        "context_chars": session.est_chars(),
        "usage": dict(session.usage),
    }
