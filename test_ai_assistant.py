#!/usr/bin/env python3
"""AI 助手（P1 接口层）冒烟测试。

用法（务必在项目根目录执行，cfg 依赖 cwd 下的 config.toml）::

    .venv\\Scripts\\python.exe test_ai_assistant.py

覆盖范围
========
* shrink：信封解包、凭据掩码、噪声键丢弃、列表截断、fields 投影、字节预算；
* catalog：从 OpenAPI 生成目录、三档权限、/api/ai/* 与 get_config 不在可调用清单里；
* invoke：路径规整（只允许 /api/）、策略判定、进程内调用真实 handler；
* loop：一轮多查聚合成一条 tool 消息、重复调用省略、旧结果摘要化、
  危险接口挂起等待确认（confirm_required → resume）；
* provider：SSE 增量解析（content / tool_calls 分片 / usage）；
* HTTP：/api/ai/config、/api/ai/capabilities、/api/ai/chat(SSE)、访问闸门纯函数。

不需要 Redis / RCMS / 真实模型：模型侧用假的 SSE 响应，接口侧用临时注册的
``/api/_aitest/*`` 路由，全程离线。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if Path.cwd() != ROOT:
    print(f"请在项目根目录执行本脚本（当前 {Path.cwd()}）")
    sys.exit(2)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(ROOT))

# 路由里用到的类型必须在模块顶层导入：FastAPI 解析类型注解时看的是函数所在模块的
# globals，写在函数里会让 request: Request 被当成 query 参数（422）。
from fastapi import Body, HTTPException, Request  # noqa: E402


def api_path(catalog, suffix: str, method: str = "POST") -> str:
    """按路径最后一段从目录里取真实 api_id，避免测试写死 router 前缀。

    只比最后一段，否则找 "move_robot" 会撞上 "cancel_move_robot"。
    """
    for spec in catalog.specs:
        if spec.path.rstrip("/").rsplit("/", 1)[-1] == suffix and spec.method == method:
            return spec.api_id
    for spec in catalog.specs:  # 兜底：带路径的尾巴，如 "agv_logs/parse"
        if spec.path.rstrip("/").endswith("/" + suffix) and spec.method == method:
            return spec.api_id
    raise AssertionError(f"目录里找不到 {method} ...{suffix}")

PASSED: list[str] = []
FAILED: list[str] = []


def ok(name: str, detail: str = "") -> None:
    PASSED.append(name)
    print(f"  [PASS] {name}" + (f"  {detail}" if detail else ""))


def bad(name: str, detail: str = "") -> None:
    FAILED.append(name)
    print(f"  [FAIL] {name}  {detail}")


def check(name: str, cond: bool, detail: str = "") -> bool:
    (ok if cond else bad)(name, detail)
    return bool(cond)


def section(title: str) -> None:
    print(f"\n=== {title} ===")


# ────────────────────────────── shrink ──────────────────────────────


def test_shrink() -> None:
    from util.ai.shrink import shrink

    section("1. shrink 返回体压缩")

    # 信封解包
    value = {"code": 0, "msg": "ok", "data": [{"carId": "1", "x": 1.23456}]}
    out, stats = shrink(value)
    check("解包 code/msg/data", isinstance(out, list) and "carId" in json.dumps(out, ensure_ascii=False), str(out)[:80])
    check("浮点保留 3 位", "1.235" in json.dumps(out, ensure_ascii=False), str(out)[:80])
    check("统计记录原始/输出字节", stats.raw_bytes > 0 and stats.out_bytes > 0)

    # 凭据掩码（/api/rcms/get_config 会带明文密码，这条是安全底线）
    cfg_like = {
        "rcms": {"host": "https://10.0.0.1", "username": "admin", "password": "Hik@456++"},
        "EXMQ": {"password": "robot_client321++", "api_key": "sk-abc", "token": "t"},
        "items": [{"passwd": "x", "name": "ok"}],
    }
    out, stats = shrink(cfg_like)
    text = json.dumps(out, ensure_ascii=False)
    check("password/passwd 被掩码", "Hik@456" not in text and "robot_client321" not in text and "sk-abc" not in text, text[:120])
    check("掩码计数 > 0", stats.keys_masked >= 4, f"masked={stats.keys_masked}")
    check("非敏感字段保留", "admin" in text and "ok" in text)

    # 噪声键与大 blob
    out, stats = shrink({"base64": "A" * 5000, "yuv": "B" * 100, "name": "AGV1", "note": "空值", "empty": [], "nil": None})
    text = json.dumps(out, ensure_ascii=False)
    check("base64/yuv 大字段被省略", "AAAA" not in text and "BBBB" not in text, text[:80])
    check("空值被丢弃", "nil" not in text and "empty" not in text)

    # 列表截断 + 可见提示
    rows = [{"carId": str(i), "status": i % 3} for i in range(120)]
    out, stats = shrink({"code": 0, "data": rows}, row_limit=10)
    kept = out["data"] if isinstance(out, dict) and "data" in out else out
    check("列表按 row_limit 截断", isinstance(kept, list) and len(kept) == 11, f"len={len(kept) if isinstance(kept, list) else '?'}")
    text = json.dumps(out, ensure_ascii=False)
    check("截断提示对模型可见", stats.rows_dropped == 110 and "未展示" in text, text[-60:])

    out2, stats2 = shrink({"code": 0, "data": {"rows": rows, "total": 120}}, row_limit=10)
    check("对象型结果带 _shrink 摘要", "_shrink" in json.dumps(out2, ensure_ascii=False), str(out2)[:120])

    # 超长字符串
    out, _ = shrink({"log": "错误行 " * 300}, str_limit=50)
    check("长字符串截断并标长度", "…(+" in json.dumps(out, ensure_ascii=False))

    # fields 投影
    deep = {"code": 0, "data": [{"carId": "1", "x": 1, "y": 2, "big": "z" * 2000, "path": [{"p": 1, "q": 2}]}]}
    out, _ = shrink(deep, fields=["carId", "p"])
    text = json.dumps(out, ensure_ascii=False)
    check("fields 只保留指定字段", "carId" in text and '"p": 1' in text and "big" not in text, text[:120])

    # fields 猜错时给回可用字段，别让模型原样再试一次白烧一轮
    real = {"code": 0, "data": {"cpu": 12.5, "mem_used_mb": 512, "uptime": 3600}}
    out, stats = shrink(real, fields=["memory", "process"])
    text = json.dumps(out, ensure_ascii=False)
    check("猜错 fields 时返回可用字段名", out.get("_no_such_fields") == ["memory", "process"]
          and "cpu" in out.get("available", []) and "uptime" in out.get("available", []), text[:160])
    check("猜错 fields 不把值带出去", "512" not in text and "3600" not in text, text[:120])
    out, _ = shrink(real, fields=["cpu"])
    check("猜对 fields 时正常投影", out.get("cpu") == 12.5 or "cpu" in json.dumps(out, ensure_ascii=False), str(out)[:100])

    # 字节预算：塞 300 KB 也绝不超预算
    fat = {"code": 0, "data": [{"id": i, "blob": ("数据" * 500)} for i in range(300)]}
    out, stats = shrink(fat, budget_bytes=4000, row_limit=30)
    text = json.dumps(out, ensure_ascii=False)
    size = len(text.encode("utf-8"))
    check("超预算被压到 budget 以内", size <= 4000, f"{stats.raw_bytes}B → {size}B")
    check("裁剪结果对模型可见", "_truncated" in text or "未展示" in text or "…(+" in text, text[:100])

    # 不可 JSON 化的对象
    class Weird:
        def __repr__(self):
            return "<weird>"

    out, _ = shrink({"code": 0, "data": {"when": __import__("datetime").datetime(2026, 11, 29), "obj": Weird(), "st": {1, 2}}})
    check("datetime/set/自定义对象可序列化", "2026-11-29" in json.dumps(out, ensure_ascii=False), str(out)[:100])


# ────────────────────────────── catalog ──────────────────────────────


def test_catalog() -> None:
    from util.ai import catalog as cat

    section("2. catalog 接口目录")

    catalog = cat.get_catalog()
    check("接口数量符合预期", catalog.count > 100, f"count={catalog.count}")
    tiers = {t: sum(1 for s in catalog.specs if s.tier == t) for t in (cat.TIER_READONLY, cat.TIER_WRITE, cat.TIER_DANGEROUS)}
    check("三档权限都有分布", all(v > 0 for v in tiers.values()), str(tiers))

    ai_leak = [s.api_id for s in catalog.specs if s.path.startswith("/api/ai/")]
    check("AI 自身接口不在清单里", not ai_leak, str(ai_leak[:3]))

    # DENY_ALWAYS 不再混进 dangerous 档（否则 allow_write=true 会把它当成"确认后可用"）：
    # 档位在目录里只是分类，绝对禁止只在 check_policy 一处判。
    from util.ai import invoke as api_invoke
    from util.ai.settings import AiConfig

    aid = api_path(catalog, "get_config", "GET")
    pol = api_invoke.check_policy("GET", aid.split(" ", 1)[1], catalog.get(aid),
                                 AiConfig(raw={"allow_write": True, "require_confirm": False}))
    check(f"{aid} 被绝对禁止（不看 allow_write）", not pol["allow"], pol["reason"][:60])
    aid = api_path(catalog, "restart", "POST")
    check(f"{aid} 被标记为 dangerous", catalog.get(aid).tier == cat.TIER_DANGEROUS, catalog.get(aid).tier)

    lines = catalog.index_text("任务").splitlines()
    check("中文关键词能搜到接口", len(lines) >= 1, f"{len(lines)} 条: {lines[:2]}")
    line_bytes = len("\n".join(lines).encode("utf-8"))
    check("一次检索的索引很小(<3KB)", line_bytes < 3072, f"{line_bytes}B")

    whole = catalog.index_text("", limit=400)
    full_tokens = len(whole) // 3
    check("全量索引远小于 openapi", full_tokens < 4000, f"全量索引≈{full_tokens} token（openapi≈33k）")

    spec = catalog.get(api_path(catalog, "move_robot"))
    check("move_robot 属于 dangerous", spec.tier == cat.TIER_DANGEROUS, spec.tier)
    detail = spec.detail()
    check("详情包含权限说明", "确认" in detail or "allow_write" in detail, detail[:120].replace("\n", " | "))
    check("详情列出必填参数", any(p.required and p.name in detail for p in spec.params), detail.replace("\n", " | ")[:140])

    q = catalog.get(api_path(catalog, "find_tasks_detail"))
    check("查询类 POST 归为 readonly", q.tier == cat.TIER_READONLY, q.tier)

    one = catalog.get(api_path(catalog, "agv_logs/parse"))
    check("单 Body 参数标记为 raw", one.body_style == "raw", f"body_style={one.body_style}")
    check("raw 详情提示直接传值", "不要包成对象" in one.detail(), one.detail().replace("\n", " | ")[:140])

    shell = [s for s in catalog.specs if s.path.startswith("/api/shell")]
    check("Web Shell 写接口是 dangerous",
          all(s.tier == cat.TIER_DANGEROUS for s in shell if s.method != "GET") and len(shell) >= 2,
          str([(s.api_id, s.tier) for s in shell]))
    check("Web Shell 只读接口保持 readonly（命令走 WS，AI 调不到）",
          all(s.tier == cat.TIER_READONLY for s in shell if s.method == "GET"),
          str([(s.api_id, s.tier) for s in shell if s.method == "GET"]))
    ws = [s for s in catalog.specs if s.path.startswith("/ws")]
    check("WebSocket 接口不在目录里", not ws, str([s.api_id for s in ws][:3]))

    tags = catalog.tags_summary()
    check("分组统计非空", len(tags) >= 3, str(tags[:4]))


# ────────────────────────────── policy / invoke ──────────────────────────────


def test_docs_and_limits() -> None:
    from util.ai import catalog as cat
    from util.ai import loop as agent
    from util.ai.settings import AiConfig

    section("3b. 接口说明与调用约束")

    catalog = cat.get_catalog()

    # 说明表必须真的并进索引：原来索引行只有 "Find Tasks Detail Api" 这种废话
    task = catalog.get(api_path(catalog, "find_tasks_detail"))
    check("索引行使用人工用途", "运输任务" in task.one_line(), task.one_line()[:90])
    check("详情含何时用/别用", "何时用" in task.detail() and "别用" in task.detail(),
          " | ".join(task.detail().splitlines()[:3])[:120])
    check("core 接口有说明", all(s.use for s in catalog.specs if s.core), str([s.path for s in catalog.specs if s.core and not s.use])[:100])

    # 3.x 遗留与管线接口默认不给检索（实测模型会去调 /api/map_topology/list 回答"有哪些地图"）
    legacy = [s for s in catalog.specs if s.path.startswith("/api/map_topology")]
    check("3.x 接口默认 hidden", legacy and all(s.hidden for s in legacy), str([(s.path, s.hidden) for s in legacy]))
    hits = catalog.search("地图")
    check("默认检索不到 3.x 地图接口", not any(h.path.startswith("/api/map_topology") for h in hits),
          str([h.path for h in hits][:4]))
    check("include_hidden 仍能拿到", any(s.path.startswith("/api/map_topology") for s in catalog.search("map_topology", limit=40, include_hidden=True)))

    # 对口表命中：问"车为什么不不动" 应该排到 robot_detail / find_tasks_detail
    ranked = [s.path for s in catalog.search("任务")]
    check("任务类检索优先给对口接口", any("find_tasks_detail" in p for p in ranked[:4]), str(ranked[:4]))

    prompt = agent.system_prompt(AiConfig(raw={"api_key": "k"}))
    check("系统提示含对口接口表", "/api/rcs_web/robot_detail" in prompt and "find_tasks_detail" in prompt, f"{len(prompt)} 字符")
    check("系统提示含不许乱调的约束", "why" in prompt and "不要为了" in prompt)
    check("系统提示仍然很小", len(prompt) < 3200, f"{len(prompt)} 字符 ≈ {len(prompt) // 2.6:.0f} token")

    # why 是必填参数
    item = next(t for t in agent.TOOLS if t["function"]["name"] == "call_api")
    spec = item["function"]["parameters"]["properties"]["calls"]["items"]
    check("每条调用必须填 why", set(spec["required"]) == {"path", "why"}, str(spec["required"]))

    # 调用上限：超过 max_api_calls 不再真的打接口
    big = turn(calls=[("L1", "call_api", args({"calls": [
        {"method": "GET", "path": "/api/_aitest/ping", "why": "w"},
        {"method": "GET", "path": "/api/_aitest/get_echo", "why": "w", "body": {"a": 1}},
    ]}))])
    stop = finish_stop(text="好")
    _patch_open([big, big, big, stop, stop])
    sess = agent.get_session("test-budget")
    evs = []

    async def run():
        async for ev in agent.run_turn(sess, "查", config=cfgx(max_tool_rounds=20, max_api_calls=2)):
            evs.append(ev)

    asyncio.run(run())
    skipped = [e for e in evs if e.get("skipped")]
    check("超出本轮调用上限后拦下", len(skipped) >= 1, str(skipped)[:120])
    done = [e for e in evs if e["type"] == "done"][0]
    check("上限后实际调用数不超过配置", done["api_calls"] <= 2, str(done["api_calls"]))

    # 检索次数上限：防止换关键词反复试探
    s1 = turn(calls=[("S1", "search_apis", args({"keyword": "地图"}))])
    s2 = turn(calls=[("S2", "search_apis", args({"keyword": "车辆"}))])
    s3 = turn(calls=[("S3", "search_apis", args({"keyword": "任务"}))])
    _patch_open([s1, s2, s3, stop, stop])
    sess2 = agent.get_session("test-search")
    evs2 = []

    async def run2():
        async for ev in agent.run_turn(sess2, "查", config=cfgx(max_tool_rounds=20, max_search_calls=2)):
            evs2.append(ev)

    asyncio.run(run2())
    tool_msgs = [m["content"] for m in sess2.messages if m["role"] == "tool"]
    check("第三次检索被拒并给出指令", any("检索次数已用完" in t for t in tool_msgs), str([t[:40] for t in tool_msgs]))

    # 空结果不再误导：hint 文本
    empty = catalog.index_text("肯定不存在的关键词zzz")
    check("检索无命中时劝阻继续试探", "不要再换词" in empty or "没有匹配" in empty, empty[:100])


def test_router() -> None:
    from util.ai import loop as agent
    from util.ai import router
    from util.ai.settings import AiConfig

    section("3c. 提问分流：无关问题不暴露 call_api")

    for q in ("今天天气怎么样", "帮我写个正则过滤邮箱", "量子纠缠是什么"):
        check(f"闲聊判定「{q}」", router.route(q) == "chat", router.route(q))
    for q in ("查一下 3 号车在哪", "任务跑到哪一步了", "有没有封锁区", "电量还剩多少"):
        check(f"平台判定「{q}」", router.route(q) == "platform", router.route(q))
    check("平台态追问不丢", router.route("它为什么不走了", prev_mode="platform") == "platform")
    check("短句闲聊不被长度带偏", router.route("今天天气怎么样", prev_mode="platform") == "chat")

    p_plat = agent.system_prompt(AiConfig(raw={"api_key": "k"}))
    p_chat = agent.system_prompt(AiConfig(raw={"api_key": "k"}), "chat")
    check("闲聊前缀不含接口表", "/api/rcs_web/robot_detail" not in p_chat, f"{len(p_chat)} 字符")
    check("闲聊前缀很短", len(p_chat) < 400, f"{len(p_chat)} 字符")
    check("平台前缀保持原样", "/api/rcs_web/robot_detail" in p_plat and len(p_plat) > 1500, f"{len(p_plat)} 字符")
    check("闲聊态只留检索元工具", [t["function"]["name"] for t in agent.CHAT_TOOLS] == ["search_apis"])

    # 闲聊问题：payload 里根本没有 call_api，模型想调也调不到
    answer = finish_stop(text="晴，26 度。")
    get_state = _patch_open([answer, answer])
    sess = agent.get_session("test-chat-lane")
    evs: list = []

    async def run():
        async for ev in agent.run_turn(sess, "今天天气怎么样", config=cfgx()):
            evs.append(ev)

    asyncio.run(run())
    names = [t["function"]["name"] for t in get_state()["payloads"][0]["tools"]]
    check("闲聊态 payload 不含 call_api", "call_api" not in names, str(names))
    check("闲聊态不产生任何接口调用", not [e for e in evs if e["type"] == "tool_call"])
    check("闲聊态系统前缀已切短", "/api/rcs_web/robot_detail" not in sess.messages[0]["content"])
    done = [e for e in evs if e["type"] == "done"]
    check("done 事件标明闲聊态", bool(done) and done[0]["mode"] == "chat", str(done[0].get("mode")) if done else "")

    # 兜底：闲聊态下模型自己调了 search_apis，说明这是本系统的问题 → 当场切平台态
    probe = turn(calls=[("s1", "search_apis", args({"keyword": "充电桩"}))])
    stop = finish_stop(text="已切到查询模式。")
    get_state2 = _patch_open([probe, stop, stop])
    sess2 = agent.get_session("test-chat-escalate")
    evs2: list = []

    async def run2():
        async for ev in agent.run_turn(sess2, "帮我看看这个", config=cfgx()):
            evs2.append(ev)

    asyncio.run(run2())
    payloads2 = get_state2()["payloads"]
    check("检索后下一轮拿回全部工具", len(payloads2) > 1 and len(payloads2[1]["tools"]) == 3,
          str([len(p.get("tools") or []) for p in payloads2]))
    check("切模式时给出提示",
          any(e["type"] == "notice" and "查询模式" in e.get("message", "") for e in evs2),
          str([e.get("message") for e in evs2 if e["type"] == "notice"])[:120])


def install_test_routes() -> None:
    """注册临时接口并重建目录。

    必须在所有测试段之前跑：目录现在就是白名单，没进 openapi 的路径会被
    check_policy 直接拒掉，后面的调用上限/压缩测试就打不到真实 handler 了。
    """
    from backend.app import app
    from util.ai import catalog as cat

    @app.get("/api/_aitest/ping")
    async def _ping(request: Request):  # noqa: ARG001
        return {"message": "success", "data": {"pong": True, "host": request.client.host if request.client else "?"}}

    @app.post("/api/_aitest/get_echo")
    async def _echo(payload: dict = Body(...)):
        return {"message": "success", "data": payload}

    @app.get("/api/_aitest/missing")
    async def _missing():
        raise HTTPException(status_code=404, detail="没有这条记录")

    app.openapi_schema = None          # 让新路由进 openapi
    cat.get_catalog(refresh=True)


def test_policy() -> None:
    from util.ai import catalog as cat
    from util.ai import invoke as api_invoke
    from util.ai.errors import AiError, AiPolicyBlocked
    from util.ai.settings import AiConfig

    section("3. 读写闸门")

    from backend.app import app

    catalog = cat.get_catalog()

    ro = AiConfig(raw={"allow_write": False, "require_confirm": True})
    wr = AiConfig(raw={"allow_write": True, "require_confirm": True})

    id_task = api_path(catalog, "find_tasks_detail")
    id_move = api_path(catalog, "move_robot")
    id_detail = api_path(catalog, "robot_detail", "GET")
    p1 = api_invoke.check_policy("GET", id_detail.split(" ", 1)[1], catalog.get(id_detail), ro)
    p2 = api_invoke.check_policy("POST", id_task.split(" ", 1)[1], catalog.get(id_task), ro)
    p3 = api_invoke.check_policy("POST", id_move.split(" ", 1)[1], catalog.get(id_move), ro)
    p4 = api_invoke.check_policy("POST", id_move.split(" ", 1)[1], catalog.get(id_move), wr)

    check("只读模式下 GET 放行", p1["allow"] and not p1["confirm"], str(p1))
    check("查询类 POST 放行", p2["allow"], str(p2)[:120])
    check("危险接口被归到 dangerous 档", p3["tier"] == cat.TIER_DANGEROUS, p3["tier"])
    check("危险接口在只读模式被拒", not p3["allow"], p3["reason"][:60])
    check("开 allow_write 后需要确认", p4["allow"] and p4["confirm"], str(p4))

    id_cfg = api_path(catalog, "get_config", "GET")
    p5 = api_invoke.check_policy("GET", id_cfg.split(" ", 1)[1], catalog.get(id_cfg), wr)
    check("get_config 永远被拒（含 allow_write）", not p5["allow"], p5["reason"][:60])

    p6 = api_invoke.check_policy("GET", "/api/util/whatever", None, AiConfig(raw={"deny_apis": ["/api/util/whatever"]}))
    check("deny_apis 生效", not p6["allow"], p6["reason"][:60])

    for illegal in ("http://evil.com/api/x", "https://192.168.6.21/api/x", "/ws/robot-status", "/docs", "/etc/passwd", "/api/../config.toml"):
        try:
            api_invoke.normalize_path(illegal)
            bad(f"拒绝非法路径 {illegal}", "没有抛异常")
        except (AiError, AiPolicyBlocked):
            ok(f"拒绝非法路径 {illegal}")

    # ── 目录就是白名单：藏起来 / 没进目录的接口必须调不动，不是"看不见就算了"
    shell_status = catalog.get("GET /api/shell/status")
    ps = api_invoke.check_policy("GET", "/api/shell/status", shell_status, ro)
    check("hidden 接口不可调用（以前是放行的洞）", not ps["allow"] and ps["tier"] == "not_offered",
          ps["reason"][:70])
    pu = api_invoke.check_policy("GET", "/api/util/download/x.zip", None, ro)
    check("未进目录的下载接口不可调用", not pu["allow"] and pu["tier"] == "not_offered", pu["reason"][:70])
    pl = api_invoke.check_policy("POST", "/api/user-script/run", catalog.get("POST /api/user-script/run"), wr)
    check("hidden 的脚本执行接口连 allow_write 也绕不过", not pl["allow"], pl["reason"][:70])
    po = api_invoke.check_policy("GET", "/api/shell/status", shell_status,
                                 AiConfig(raw={"allow_extra_apis": ["/api/shell/status"]}))
    check("allow_extra_apis 显式加回后可调用", po["allow"], po["reason"][:70])

    result = asyncio.run(api_invoke.call_api("GET", "/api/_aitest/ping"))
    check("进程内 GET 调通", result["ok"] and result["data"]["data"]["pong"] is True, str(result)[:160])
    client_ip = result["data"]["data"].get("host")
    print(f"       ↳ ASGITransport 来源 = {client_ip}；本机闸门 _is_localhost 判定 = "
          f"{client_ip in {'127.0.0.1', '::1', 'localhost', 'testclient'}}（AI 进程内调用因此享有本机权限，"
          f"必须靠三档闸门收紧）")

    result = asyncio.run(api_invoke.call_api("POST", "/api/_aitest/get_echo", body={"a": 1}))
    check("进程内 POST 带 JSON body 调通", result["ok"] and result["data"]["data"].get("a") == 1, str(result)[:160])

    # 目录外的路径不再"打过去拿 404"，而是根本不让调 —— 白名单必须在调用前生效
    try:
        asyncio.run(api_invoke.call_api("GET", "/api/_aitest/not_exist"))
        bad("目录外路径直接被闸门拒掉", "居然放行了")
    except AiPolicyBlocked as e:
        ok("目录外路径直接被闸门拒掉", str(e)[:70])

    # 目录内、但 handler 自己返回 404：仍然正常回状态码，不当异常
    result = asyncio.run(api_invoke.call_api("GET", "/api/_aitest/missing"))
    check("404 不抛异常而是回状态码", result["status"] == 404 and not result["ok"], str(result)[:100])

    # 显式传配置：这几条断言不能依赖开发者本机 config.toml 里 allow_write 的开关
    ro_cfg = AiConfig(raw={"allow_write": False, "require_confirm": True})
    wr_cfg = AiConfig(raw={"allow_write": True, "require_confirm": True})

    try:
        asyncio.run(api_invoke.call_api("POST", api_path(catalog, "move_robot").split(" ", 1)[1],
                                        body={"carId": "1"}, config=ro_cfg))
        bad("闸门在 invoke 层再拦一次", "居然调用成功")
    except AiPolicyBlocked as e:
        ok("闸门在 invoke 层再拦一次", str(e)[:60])

    # 纵深防御：即使 allow_write=true，没带 confirmed 也不该真把指令发出去 ——
    # 不能只指望 loop 记得走确认流程
    try:
        asyncio.run(api_invoke.call_api("POST", api_path(catalog, "move_robot").split(" ", 1)[1],
                                        body={"carId": "1"}, config=wr_cfg))
        bad("未确认时 call_api 不该放行危险接口", "居然调用成功")
    except AiPolicyBlocked as e:
        ok("未确认时 call_api 自己就拦下危险接口", str(e)[:70])

    # 用临时接口验证 confirmed=True 这条正路（不碰真实 RCS）
    @app.post("/api/_aitest/stop_probe")
    async def _stop_probe(payload: dict = Body(...)):
        return {"message": "success", "data": {"got": payload}}

    app.openapi_schema = None
    cat.get_catalog(refresh=True)
    res = asyncio.run(api_invoke.call_api("POST", "/api/_aitest/stop_probe", body={"x": 1},
                                         config=wr_cfg, confirmed=True))
    check("confirmed=True 才真正执行", res["ok"] and res["data"]["data"]["got"] == {"x": 1}, str(res)[:120])
    try:
        asyncio.run(api_invoke.call_api("POST", "/api/_aitest/stop_probe", body={"x": 1}, config=wr_cfg))
        bad("危险接口缺 confirmed 应被拦", "居然调用成功")
    except AiPolicyBlocked as e:
        ok("危险接口缺 confirmed 应被拦", str(e)[:70])

    try:
        asyncio.run(api_invoke.call_api("GET", "/api/rcms/get_config", config=wr_cfg))
        bad("DENY_ALWAYS 在 invoke 层硬拦", "居然调用成功")
    except AiPolicyBlocked as e:
        ok("DENY_ALWAYS 在 invoke 层硬拦", str(e)[:60])


# ────────────────────────────── provider ──────────────────────────────


class FakeResponse:
    def __init__(self, lines, status_code=200):
        self._lines = lines
        self.status_code = status_code

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self):
        return b'{"error":"fake"}'

    async def aclose(self):
        return None


def sse_chunks(*events) -> list[str]:
    out = []
    for ev in events:
        out.append("data: " + json.dumps(ev, ensure_ascii=False))
        out.append("")
    out.append("data: [DONE]")
    return out


def delta_chunk(text: str) -> dict:
    return {"choices": [{"delta": {"content": text}, "finish_reason": None}]}


def turn(*, text: str = "", calls=(), usage_obj: dict | None = None, reason: str = "tool_calls",
      reasoning: str = "") -> list[str]:
    """构造"模型回一轮"的完整 SSE 响应。

    :param text: 本轮的正文增量
    :param calls: [(call_id, tool_name, arguments_json_str), ...]
    :param usage_obj: 收尾 chunk 里带的 usage
    """
    events = []
    if reasoning:
        events.append({"choices": [{"delta": {"reasoning_content": reasoning}, "finish_reason": None}]})
    if text:
        events.append(delta_chunk(text))
    if calls:
        events.append(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": i, "id": cid, "function": {"name": name, "arguments": arg_str}}
                                for i, (cid, name, arg_str) in enumerate(calls)
                            ]
                        },
                        "finish_reason": None,
                    }
                ]
            }
        )
    tail = {"choices": [{"delta": {}, "finish_reason": reason}]}
    if usage_obj:
        tail["usage"] = usage_obj
    events.append(tail)
    return sse_chunks(*events)


def args(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def finish_stop(*, text: str = "") -> list[str]:
    """一轮没有工具调用、直接回答收尾。"""
    events = [delta_chunk(text)] if text else []
    events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    return sse_chunks(*events)


def tool_chunk(index: int, call_id: str, name: str, args_frag: str) -> dict:
    return {
        "choices": [
            {
                "delta": {"tool_calls": [{"index": index, "id": call_id if index else None,
                                          "function": {"name": name if index == 0 else None, "arguments": args_frag}}]},
                "finish_reason": None,
            }
        ]
    }


def test_provider() -> None:
    from util.ai import provider
    from util.ai.settings import AiConfig

    section("4. provider SSE 解析")

    lines = sse_chunks(
        delta_chunk("你"),
        delta_chunk("好"),
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 0, "id": "c0", "function": {"name": "search", "arguments": '{"ke'}}]}, "finish_reason": None},
                {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'yword":"任务"}'}}]}, "finish_reason": None},
                {"delta": {"tool_calls": [{"index": 1, "id": "c1", "function": {"name": "call_api", "arguments": '{"calls":[]}'}}]}, "finish_reason": None},
            ]
        },
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120, "prompt_tokens_details": {"cached_tokens": 80}}},
    )
    real_open = provider._open
    provider._open = lambda client, payload, config: asyncio.sleep(0, FakeResponse(lines))  # type: ignore[assignment]

    async def _collect():
        events = []
        gen = provider.stream_chat([{"role": "user", "content": "hi"}], [], config=AiConfig(raw={"api_key": "k", "model": "m"}))
        async for ev in gen:
            events.append(ev)
        return events

    try:
        events = asyncio.run(_collect())
    finally:
        provider._open = real_open  # type: ignore[assignment]

    text = "".join(e["text"] for e in events if e["type"] == "delta")
    check("content 增量拼接", text == "你好", text)
    tc = next((e for e in events if e["type"] == "tool_calls"), None)
    check("tool_calls 分片按 index 聚合", tc is not None and len(tc["calls"]) == 2, str(tc)[:120])
    if tc:
        check("参数片段还原为 dict", tc["calls"][0]["args"] == {"keyword": "任务"}, str(tc["calls"][0]["args"]))
        check("第二路工具调用 id 正确", tc["calls"][1]["id"] == "c1" and tc["calls"][1]["name"] == "call_api", str(tc["calls"][1])[:80])
    usage = next((e for e in events if e["type"] == "usage"), None)
    check("usage 含 cached 归一化", usage and usage["usage"]["prompt"] == 100 and usage["usage"]["cached"] == 80, str(usage))
    check("结束事件", events[-1]["type"] == "finish" and events[-1]["reason"] == "tool_calls", str(events[-1]))

    from util.ai.errors import AiNotConfigured

    try:
        asyncio.run(_collect_cfg({}))
        bad("缺 api_key 时报配置错误")
    except AiNotConfigured:
        ok("缺 api_key 时报配置错误")
    except Exception as e:  # noqa: BLE001
        bad("缺 api_key 时报配置错误", repr(e))


async def _collect_cfg(raw):
    from util.ai import provider
    from util.ai.settings import AiConfig

    async for _ in provider.stream_chat([{"role": "user", "content": "x"}], [], config=AiConfig(raw=raw)):
        pass


# ────────────────────────────── agent loop ──────────────────────────────


def _patch_open(turns: list[list[str]]) -> callable:
    """让 provider 依次返回预设的 SSE 分轮响应。"""
    from util.ai import provider

    state = {"i": 0, "payloads": []}

    async def fake_open(client, payload, config):  # noqa: ARG001
        idx = min(state["i"], len(turns) - 1)
        state["i"] += 1
        state["payloads"].append(payload)
        return FakeResponse(turns[idx])

    provider._open = fake_open  # type: ignore[assignment]
    return lambda: state


def cfgx(**kw):
    """带假 api_key/model 的配置：sections 5-6 只测循环逻辑，不该被配置校验挡住。"""
    from util.ai.settings import AiConfig

    return AiConfig(raw={"api_key": "fake-key", "model": "fake-model", **kw})


def test_loop_readonly() -> None:
    from util.ai import catalog as cat
    from util.ai import loop as agent
    from util.ai.settings import AiConfig

    section("5. agent 循环（只读）")

    # 先在 app 上挂好临时接口（test_policy 已注册，这里补一个超大的）
    from backend.app import app

    if not any(getattr(r, "path", "") == "/api/_aitest/fat" for r in app.routes):
        @app.get("/api/_aitest/fat")
        async def _fat():
            # 200 行、每行一条 ~150 字的日志文本：不会被噪声键/短字符串规则削掉，
            # 用来验证"结果很大时上下文仍然被压住"
            line = "AGV 定位丢失，重规划路径中，当前工位 P3，重试次数 4 "
            return {"message": "success", "data": {"rows": [{"id": i, "log": line * 5} for i in range(200)]}}
        app.openapi_schema = None
        cat.get_catalog(refresh=True)

    turn1 = turn(
        calls=[("t1", "call_api", args({"calls": [
            {"method": "GET", "path": "/api/_aitest/ping"},
            {"method": "POST", "path": "/api/_aitest/get_echo", "body": {"n": 7}, "fields": ["n"]},
            {"method": "GET", "path": "/api/_aitest/fat", "row_limit": 3},
        ]}))],
        usage_obj={"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940},
    )
    turn2 = turn(calls=[("t2", "search_apis", args({"keyword": "任务"}))])
    turn3 = turn(
        text="结论：2 台在线。",
        usage_obj={"prompt_tokens": 1500, "completion_tokens": 10, "total_tokens": 1510},
        reason="stop",
    )
    reset = _patch_open([turn1, turn2, turn3, turn3])

    sess = agent.get_session("test-readonly")
    events = []

    async def run():
        async for ev in agent.run_turn(sess, "有几台车在线？", config=cfgx(max_tool_rounds=5)):
            events.append(ev)

    asyncio.run(run())
    state = reset()

    calls = [e for e in events if e["type"] == "tool_call" and e.get("name") == "call_api"]
    results = [e for e in events if e["type"] == "tool_result"]
    deltas = "".join(e["text"] for e in events if e["type"] == "delta")
    done = [e for e in events if e["type"] == "done"]

    check("一轮发出 3 条接口调用", len(calls) == 3, str([(c["method"], c["path"]) for c in calls]))
    check("批量 calls 全部执行", len(results) >= 4, f"{len(results)} 条结果事件")
    check("流式文本原样透传", deltas == "结论：2 台在线。", deltas)
    check("结束带用量统计", bool(done) and done[0]["api_calls"] == 3, str(done[0])[:150])
    check("token 用量累计", done and done[0]["usage"]["prompt"] == 2400, str(done[0]["usage"]) if done else "")

    # 消息合法性：一个 tool_call_id 一条 tool 消息
    tool_msgs = [m for m in sess.messages if m.get("role") == "tool"]
    ids = [m["tool_call_id"] for m in tool_msgs]
    check("tool_call_id 不重复（每调用一条消息）", len(ids) == len(set(ids)), str(ids))
    assistants = [m for m in sess.messages if m.get("role") == "assistant" and m.get("tool_calls")]
    declared = {tc["id"] for a in assistants for tc in a["tool_calls"]}
    check("assistant 声明的调用都有回应", declared <= set(ids), f"缺 {declared - set(ids)}")
    agg = json.loads(tool_msgs[0]["content"])
    check("聚合结果含 3 条 payload（一个工具调用一条消息）", isinstance(agg, list) and len(agg) == 3, str(agg)[:120])
    check("每条结果标注来源接口", all("path" in a for a in agg), str([a.get("path") for a in agg])[:120])

    # 压缩真的生效
    raw = sum(e.get("raw_bytes", 0) for e in results)
    out = sum(e.get("out_bytes", 0) for e in results)
    check("接口返回被压缩后才进上下文", raw > out and raw > 1000, f"{raw}B → {out}B")
    check("系统提示远小于整份 openapi", len(sess.messages[0]["content"]) < 2000, f"{len(sess.messages[0]['content'])} 字符")

    # 第二轮请求的 payload 里，messages 应该仍然包含 tools 定义（3 个元工具）
    check("只暴露 3 个元工具", len(state["payloads"][0]["tools"]) == 3, str([t["function"]["name"] for t in state["payloads"][0]["tools"]]))

    # ── 运行过程可见性：每一步在执行前就推事件，并带轮次/参数/耗时
    meta_calls = [e for e in events if e["type"] == "tool_call" and e.get("name") == "search_apis"]
    check("检索类元工具也有执行中事件", len(meta_calls) == 1, str(meta_calls)[:120])
    api_calls_ev = [e for e in events if e["type"] == "tool_call" and e.get("name") == "call_api"]
    check("过程事件带轮次", all(e.get("round") for e in api_calls_ev), str([e.get("round") for e in api_calls_ev]))
    check("过程事件带参数摘要", any(e.get("body") or e.get("query") or e.get("fields") for e in api_calls_ev),
          str([(e.get("query"), e.get("body"), e.get("fields")) for e in api_calls_ev])[:120])
    results_all = [e for e in events if e["type"] == "tool_result"]
    check("结果事件带耗时", all(isinstance(e.get("ms"), int) for e in results_all if e.get("name") != "call_api")
          and all("ms" in e for e in results_all), str([e.get("ms") for e in results_all])[:80])

    # 重复调用省略：同一轮提问里用完全相同的参数查两次
    t_dup = turn(calls=[("t9", "call_api", args({"calls": [{"method": "GET", "path": "/api/_aitest/ping"}]}))])
    t_end = finish_stop(text="同上。")
    _patch_open([t_dup, t_dup, t_end, t_end])
    sess_dup = agent.get_session("test-dup")
    events2 = []

    async def run2():
        async for ev in agent.run_turn(sess_dup, "再查一次同样的", config=cfgx(max_tool_rounds=12)):
            events2.append(ev)

    asyncio.run(run2())
    dup = [e for e in events2 if e.get("duplicate")]
    check("相同参数的重复调用不再返回全文", len(dup) == 1, str(dup)[:120])
    last_tool = [m for m in sess_dup.messages if m.get("role") == "tool"][-1]["content"]
    check("重复调用的说明写进消息", "duplicate" in last_tool, last_tool[:120])

    # 跨轮提问不能省略：车辆状态是实时的
    _patch_open([t_dup, t_end, t_end])
    events_cross = []

    async def run3():
        async for ev in agent.run_turn(sess_dup, "现在再查一次", config=cfgx(max_tool_rounds=12)):
            events_cross.append(ev)

    asyncio.run(run3())
    check("新一轮提问会重新查询而不是复用旧结果", not any(e.get("duplicate") for e in events_cross), "")


def test_loop_reasoning() -> None:
    from util.ai import loop as agent

    section("7. 模型思考内容透传")

    stream = turn(reasoning="先看车在线数量，再查任务", text="答案", reason="stop")
    _patch_open([stream, stream])
    sess = agent.get_session("test-reasoning")
    events = []

    async def run():
        async for ev in agent.run_turn(sess, "有几台车", config=cfgx(max_tool_rounds=3)):
            events.append(ev)

    asyncio.run(run())
    reasoning = "".join(e["text"] for e in events if e["type"] == "reasoning")
    check("reasoning 事件原样透传", reasoning == "先看车在线数量，再查任务", reasoning)
    check("思考内容不进正式回答", all("先看车在线" not in (m.get("content") or "") for m in sess.messages if m["role"] == "assistant"),
          str([m.get("content") for m in sess.messages if m["role"] == "assistant"])[:120])


def test_loop_context_and_confirm() -> None:
    from util.ai import catalog as cat
    from util.ai import loop as agent
    from util.ai.settings import AiConfig

    move_path = api_path(cat.get_catalog(), "move_robot").split(" ", 1)[1]
    section("6. 上下文压缩 + 危险接口确认")

    # ── 上下文压缩：塞很多大结果，历史不应线性膨胀
    big = turn(calls=[("b1", "call_api", args({"calls": [{"method": "GET", "path": "/api/_aitest/fat", "row_limit": 30}]}))])
    small = finish_stop(text="好")
    _patch_open([big, big, big, small, small])

    sess = agent.get_session("test-context")
    cfg = cfgx(max_tool_rounds=20, max_context_chars=4000, result_budget_bytes=20000)

    async def run():
        for _ in range(3):
            async for _ev in agent.run_turn(sess, "再来一次", config=cfg):
                pass

    asyncio.run(run())
    chars = sess.est_chars()
    digested = [m for m in sess.messages if m.get("role") == "tool" and m["content"].startswith("[旧结果已摘要]")]
    check("旧工具结果被摘要化", len(digested) >= 1, f"{len(digested)} 条摘要")
    check("摘要行保留接口名与行数", digested and "/api/_aitest/fat" in digested[0]["content"] and "行" in digested[0]["content"],
          digested[0]["content"][:80] if digested else "")
    check("上下文字符数被压住", chars <= cfg.max_context_chars * 1.6, f"est={chars} 上限={cfg.max_context_chars}")
    sizes = [len(m["content"]) for m in sess.messages if m.get("role") == "tool"]
    check("保留的结果仍在预算内", all(s <= cfg.result_budget_bytes * 2 for s in sizes), str(sizes[:6]))

    # ── 确认流程：move_robot 必须先问用户
    danger = turn(calls=[("d1", "call_api", args({"calls": [
        {"method": "POST", "path": move_path, "body": {"carId": "1", "x": 100}}]}))])
    done_text = finish_stop(text="已取消")

    sess2 = agent.get_session("test-confirm")
    cfg2 = cfgx(allow_write=True, require_confirm=True, max_tool_rounds=10)
    events = []

    async def run_confirm():
        _patch_open([danger, done_text, done_text])
        async for ev in agent.run_turn(sess2, "把 1 号车挪到 100", config=cfg2):
            events.append(ev)

    asyncio.run(run_confirm())
    confirm = [e for e in events if e["type"] == "confirm_required"]
    check("危险接口触发确认中断", len(confirm) == 1, str(confirm)[:150])
    if confirm:
        check("确认事件带 method/path", confirm[0]["calls"][0]["path"] == move_path, str(confirm[0]["calls"]))
    unanswered = {tc["id"] for m in sess2.messages if m.get("role") == "assistant" and m.get("tool_calls") for tc in m["tool_calls"]} - {m["tool_call_id"] for m in sess2.messages if m.get("role") == "tool"}
    check("挂起的调用暂未回写消息", unanswered == {"d1"}, str(unanswered))
    check("会话保存了 pending", bool(sess2.pending) and sess2.pending["confirm_id"] == confirm[0]["confirm_id"], str(sess2.pending)[:80])

    events2 = []

    async def reject():
        async for ev in agent.resume_confirm(sess2, sess2.pending["confirm_id"], False, config=cfg2):
            events2.append(ev)

    asyncio.run(reject())
    last_tool = [m for m in sess2.messages if m.get("role") == "tool"][-1]["content"]
    check("拒绝后写回 cancelled", "cancelled" in last_tool, last_tool[:80])
    check("拒绝后继续产出文本", "".join(e["text"] for e in events2 if e["type"] == "delta") == "已取消", "")
    check("pending 已清理", sess2.pending is None, str(sess2.pending))

    # 只读模式下根本不该问确认，而是直接拒绝
    sess3 = agent.get_session("test-readonly-block")
    events3 = []

    async def ro_block():
        _patch_open([danger, done_text, done_text])
        async for ev in agent.run_turn(sess3, "挪车", config=cfgx(allow_write=False, max_tool_rounds=10)):
            events3.append(ev)

    asyncio.run(ro_block())
    blocked = [e for e in events3 if e["type"] == "tool_result" and not e["ok"]]
    check("只读模式直接拒绝写接口", bool(blocked) and "allow_write" in blocked[0]["brief"], str(blocked[:1])[:160])
    check("只读模式不会误挂确认", not any(e["type"] == "confirm_required" for e in events3) and sess3.pending is None, "")

    # 非法工具参数不能打断循环
    sess4 = agent.get_session("test-badargs")
    events4 = []

    async def bad_args():
        _patch_open([
            turn(calls=[("x1", "call_api", args({"calls": [{"method": "GET"}]}))]),
            finish_stop(text="参数不对，我改一下"),
        ])
        async for ev in agent.run_turn(sess4, "缺 path", config=cfgx(max_tool_rounds=6)):
            events4.append(ev)

    asyncio.run(bad_args())
    err = [e for e in events4 if e["type"] == "tool_result" and not e["ok"]]
    check("缺参数的调用被提示而不是崩溃", bool(err) and "path" in err[0]["brief"], str(err)[:120])
    check("坏参数后仍能正常收尾", "参数不对，我改一下" in "".join(e["text"] for e in events4 if e["type"] == "delta"))


# ────────────────────────────── HTTP 层 ──────────────────────────────


def test_http() -> None:
    section("8. HTTP 接口（TestClient）")

    from fastapi.testclient import TestClient

    from backend.api import assistant
    from backend.app import app
    from util.ai import loop as agent

    client = TestClient(app)

    # 本节的 POST /api/ai/config 会落盘：把 CFG_PATH 指到临时副本上，
    # 端点里的 save/reload 都只碰临时文件，测完指回来并 reload，不动本机 config.toml。
    import tempfile

    import util.core.config as core_config

    _orig_path = core_config.CFG_PATH
    _tmp_dir = Path(tempfile.mkdtemp(prefix="agvmon-ai-test-"))
    _tmp_cfg = _tmp_dir / "config.toml"
    _tmp_cfg.write_bytes(Path(_orig_path).read_bytes())
    core_config.CFG_PATH = str(_tmp_cfg)
    core_config.cfg.reload()

    r = client.get("/api/ai/config")
    body = r.json() if r.status_code == 200 else {}
    check("GET /api/ai/config 200", r.status_code == 200, f"{r.status_code} {r.text[:80]}")
    # 回归：/api/rcms/get_config 是设置页的数据源，远程访问时不能漏出模型密钥
    from backend.api.rcmsapi import _filter_sensitive, _is_sensitive_key

    check("api_key 被认定为敏感字段",
          _is_sensitive_key("api_key") and _is_sensitive_key("api_key_remote") and _is_sensitive_key("access_key"),
          "")
    leaky = {"ai": {"api_key": "sk-secret", "model": "m", "system_hint": "x"}, "rcms": {"password": "p"}}
    kept = json.dumps(_filter_sensitive(leaky), ensure_ascii=False)
    check("非本机读取 get_config 拿不到 api_key", "sk-secret" not in kept and "api_key" not in kept, kept[:120])
    check("非敏感配置仍然可见", "model" in kept and "system_hint" in kept, kept[:120])

    check("配置不回传明文 api_key", "api_key" not in body.get("data", {}) and "api_key_remote" not in body.get("data", {}),
          str(sorted(body.get("data", {})))[:160])
    check("配置含默认值参考", "defaults" in body and "result_budget_bytes" in body.get("defaults", {}))

    r = client.get("/api/ai/capabilities", params={"q": "机器人", "limit": 5})
    data = r.json().get("data", {}) if r.status_code == 200 else {}
    check("GET /api/ai/capabilities 返回目录", r.status_code == 200 and data.get("total", 0) > 100, f"{data.get('total')} 条")
    check("capabilities 带分档统计", set(data.get("tiers", {})) == {"readonly", "write", "dangerous"}, str(data.get("tiers")))
    check("capabilities 报告活跃会话数", isinstance(data.get("active_sessions"), int), str(data.get("active_sessions")))
    check("关键词检索命中", len(data.get("matched", [])) > 0, str(data.get("matched", [])[:1]))

    r = client.post("/api/ai/config", json={"values": {"temperature": "0.7", "max_tool_rounds": "3", "system_hint": "测试", "not_a_key": 1}})
    j = r.json()
    check("POST /api/ai/config 保存成功", j.get("message") == "success", str(j)[:120])
    check("非白名单键被忽略并回报", "not_a_key" in json.dumps(j.get("ignored", []), ensure_ascii=False), str(j.get("ignored")))

    from util.core.config import cfg

    check("数值按类型转换写回", cfg.get("ai.max_tool_rounds") == 3 and cfg.get("ai.temperature") == 0.7, str(cfg.get("ai"))[:140])
    check("配置真的写进了（临时）文件", "max_tool_rounds = 3" in _tmp_cfg.read_text(encoding="utf-8").replace(" ", "") or "3" in _tmp_cfg.read_text(encoding="utf-8"), "")

    # 恢复默认，避免污染开发者本机配置
    client.post("/api/ai/config", json={"values": {"temperature": DEFAULT_TEMPERATURE, "max_tool_rounds": 8, "system_hint": ""}})
    r = client.get("/api/ai/config")
    check("配置可再次读取", r.status_code == 200 and r.json()["data"]["max_tool_rounds"] == 8, str(r.json().get("data", {}).get("max_tool_rounds")))

    # 老安装的 config.toml 没有 [ai] 段 → 设置页看不到 AI 助手分区，启动时要补齐
    from util.ai.settings import ensure_ai_section

    cfg.data.pop("ai", None)
    check("缺 [ai] 段时补全并落盘", ensure_ai_section() is True and cfg.get("ai.max_tool_rounds") == 8,
          str(cfg.get("ai"))[:120])
    check("补全内容写入文件", "[ai]" in _tmp_cfg.read_text(encoding="utf-8"))
    check("再次启动不重复写盘", ensure_ai_section() is False)
    cfg.data["ai"]["api_key"] = "sk-user-keep"
    ensure_ai_section()
    check("用户已写的值不被默认值覆盖", cfg.get("ai.api_key") == "sk-user-keep", str(cfg.get("ai.api_key")))

    # chat SSE（假模型）
    from util.ai import catalog as _cat

    first_turn = turn(calls=[("h1", "get_api_schema", args({"api_id": api_path(_cat.get_catalog(), "robot_detail", "GET")}))])
    final = finish_stop(text="可以查。")
    _patch_open([first_turn, final, final])

    from util.ai.settings import AiConfig

    real_cfg = assistant.ai_config
    assistant.ai_config = lambda: AiConfig(raw={"api_key": "k", "model": "m", "max_tool_rounds": 4})
    try:
        with client.stream("POST", "/api/ai/chat", json={"message": "能查机器人详情吗", "history": [{"role": "user", "content": "在吗"}]}) as resp:
            check("POST /api/ai/chat SSE 200", resp.status_code == 200, str(resp.status_code))
            check("响应类型是 event-stream", resp.headers.get("content-type", "").startswith("text/event-stream"), resp.headers.get("content-type", ""))
            payload = [ln for ln in resp.iter_lines() if ln.startswith("data: ")]
    finally:
        assistant.ai_config = real_cfg

    events = []
    for line in payload:
        raw = line[6:]
        if raw == "[DONE]":
            continue
        try:
            events.append(json.loads(raw))
        except json.JSONDecodeError:
            pass
    types = [e["type"] for e in events]
    check("SSE 事件流完整（含 done）", "delta" in types and "tool_result" in types and "done" in types, str(types)[:160])
    done_ev = next((e for e in events if e["type"] == "done"), {})
    sid = done_ev.get("session_id")
    check("done 事件回传 session_id", bool(sid), str(sid))
    check("前端历史被接受进会话", sid is not None and any(m["content"] == "在吗" for m in agent.find_session(sid).messages), "")
    check("工具事件带 brief 摘要", any("brief" in e for e in events if e["type"] == "tool_result"))

    r = client.post("/api/ai/reset", json={"session_id": sid or "x"})
    check("POST /api/ai/reset 生效", r.status_code == 200 and agent.find_session(sid) is None, str(r.status_code))

    # 闸门
    from backend.api.assistant import evaluate_access

    ro = AiConfig(raw={"enabled": True, "allow_remote": False})
    check("本机放行", evaluate_access("127.0.0.1", {}, ro)[0])
    check("带 X-Forwarded-For 视为远程", not evaluate_access("127.0.0.1", {"x-forwarded-for": "10.1.1.1"}, ro)[0])
    check("远程默认被拒且提示怎么开", "allow_remote" in evaluate_access("10.1.1.2", {}, ro)[1], evaluate_access("10.1.1.2", {}, ro)[1][:60])
    check("禁用后一律 403", evaluate_access("127.0.0.1", {}, AiConfig(raw={"enabled": False}))[2] == 403)
    keyed = AiConfig(raw={"enabled": True, "allow_remote": True, "api_key_remote": "sec"})
    check("远程不带 key 时 401", evaluate_access("10.1.1.2", {}, keyed)[2] == 401, evaluate_access("10.1.1.2", {}, keyed)[1])
    check("远程带对 key 放行", evaluate_access("10.1.1.2", {"x-api-key": "sec"}, keyed)[0])
    check("远程带错 key 401", evaluate_access("10.1.1.2", {"x-api-key": "nope"}, keyed)[2] == 401)

    # /api/ai/* 不在 AI 可调用清单里
    r = client.get("/api/ai/capabilities", params={"q": "ai"})
    matched = r.json().get("data", {}).get("matched", [])
    check("检索不到 /api/ai/ 接口", not any("/api/ai/" in m for m in matched), str(matched[:2]))

    # 未配置 api_key 时给出可操作的错误，而不是 500
    import util.ai.provider as prov

    real_open2 = prov._open
    prov._open = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该打网络"))  # type: ignore[assignment]
    assistant.ai_config = lambda: AiConfig(raw={"api_key": "", "model": "m"})
    try:
        with client.stream("POST", "/api/ai/chat", json={"message": "hi", "session_id": "no-key"}) as resp:
            body = "".join(resp.iter_text())
    finally:
        prov._open = real_open2  # type: ignore[assignment]
        assistant.ai_config = real_cfg
        agent.drop_session("no-key")
    check("缺 key 时返回可读错误事件", "API Key" in body or "api_key" in body, body[:120].replace("\n", " "))
    check("缺 key 不返回 500", resp.status_code == 200, str(resp.status_code))

    # 还原配置路径与内存内容
    import shutil

    core_config.CFG_PATH = _orig_path
    core_config.cfg.reload()
    shutil.rmtree(_tmp_dir, ignore_errors=True)
    check("配置路径已还原", core_config.CFG_PATH == _orig_path and Path(_orig_path).exists())


def test_secret_never_shipped() -> None:
    """密钥只能留在服务端：任何配置接口都不许把值发给浏览器。

    输入框 type="password" 只是不显示，值早就在 F12 / Network 里了 —— 工厂内网
    人人能开设置页，等于共享所有系统的密码。这里用真实 handler + 真实来源 IP 验。
    """
    section("9. 密钥不下发前端")

    import shutil
    import tempfile

    import httpx

    import util.core.config as core_config
    from backend.app import app

    orig_path = core_config.CFG_PATH
    tmp_dir = Path(tempfile.mkdtemp(prefix="agvmon-secret-test-"))
    tmp_cfg = tmp_dir / "config.toml"
    tmp_cfg.write_text(
        '[ai]\n'
        'api_key = "sk-MODEL-SECRET-9f3"\n'
        'api_key_remote = "REMOTE-SECRET-77"\n'
        'model = "m"\n'
        '[rcms]\n'
        'password = "RCMS-SECRET-1"\n'
        '[user_script]\n'
        'api_key = "SCRIPT-SECRET-2"\n',
        encoding="utf-8",
    )
    core_config.CFG_PATH = str(tmp_cfg)
    core_config.cfg.reload()

    async def fetch(host: str, url: str, *, method: str = "GET", json_body=None):
        transport = httpx.ASGITransport(app=app, client=(host, 40000))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            r = await c.request(method, url, json=json_body)
            return r.status_code, r.text

    try:
        secrets = ("sk-MODEL-SECRET-9f3", "REMOTE-SECRET-77", "RCMS-SECRET-1", "SCRIPT-SECRET-2")

        code, text = asyncio.run(fetch("127.0.0.1", "/api/rcms/get_config"))
        check("本机读全量配置 200", code == 200, f"{code} {text[:80]}")
        check("本机也拿不到任何明文密钥", not any(s in text for s in secrets),
              str([s for s in secrets if s in text]))
        body = json.loads(text)
        check("敏感键仍保留（设置页要渲染）", "api_key" in body.get("data", {}).get("ai", {}), str(body.get("data", {}).get("ai"))[:120])
        check("secrets_set 告诉前端哪些已配置", "ai.api_key" in body.get("secrets_set", []), str(body.get("secrets_set"))[:140])
        check("非敏感值照常下发", body.get("data", {}).get("ai", {}).get("model") == "m", text[:100])

        code, text = asyncio.run(fetch("127.0.0.1", "/api/rcms/get_config?key=ai.api_key"))
        check("按键单取也拿不到密钥", code == 200 and not any(s in text for s in secrets), text[:120])

        code, text = asyncio.run(fetch("127.0.0.1", "/api/rcms/get_config?keys=ai,rcms"))
        check("按段批量取也拿不到密钥", not any(s in text for s in secrets), text[:120])

        code, text = asyncio.run(fetch("10.99.99.99", "/api/rcms/get_config"))
        check("远程读配置连敏感键都没有", "api_key" not in text and not any(s in text for s in secrets), text[:120])

        code, text = asyncio.run(fetch("127.0.0.1", "/api/ai/config"))
        check("AI 配置接口不含密钥", not any(s in text for s in secrets) and '"api_key"' not in text, text[:120])
        check("AI 配置只回配没配", '"api_key_set":true' in text.replace(" ", ""), text[:160])

        # 保存时留空 = 不改，绝不能把已存的密钥抹掉（读回来是空串，直接回写就毁了）
        code, text = asyncio.run(fetch("127.0.0.1", "/api/rcms/update_config", method="POST",
                                       json_body={"ai.api_key": "", "ai.model": "m2"}))
        check("留空的敏感项被跳过", "ai.api_key" in json.loads(text).get("unchanged_secrets", []), text[:140])
        check("留空不抹掉已存密钥", core_config.cfg.get("ai.api_key") == "sk-MODEL-SECRET-9f3",
              str(core_config.cfg.get("ai.api_key")))
        check("同批的非敏感项照常写入", core_config.cfg.get("ai.model") == "m2", str(core_config.cfg.get("ai.model")))

        asyncio.run(fetch("127.0.0.1", "/api/rcms/update_config", method="POST",
                          json_body={"ai.api_key": "sk-NEW-KEY"}))
        check("显式填新值才真的改", core_config.cfg.get("ai.api_key") == "sk-NEW-KEY", str(core_config.cfg.get("ai.api_key")))
        asyncio.run(fetch("127.0.0.1", "/api/rcms/update_config", method="POST",
                          json_body={"ai.api_key": None}))
        check("显式 null 才清空", core_config.cfg.get("ai.api_key") in (None, ""), str(core_config.cfg.get("ai.api_key")))
    finally:
        core_config.CFG_PATH = orig_path
        core_config.cfg.reload()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_offline_and_limits() -> None:
    """离线现场：先探连通性再调接口；被上限截断时必须给用户一个说明。"""
    section("10. 离线预检与上限说明")

    import util.core.config as core_config
    from util.ai import invoke as api_invoke
    from util.ai import loop as agent
    from util.ai import provider
    from util.ai import upstream
    from util.ai.errors import AiUpstreamDown

    # ── 预检本身：拿一个肯定没人监听的端口当"不可达的上游"
    up = upstream.Upstream("RCS", "127.0.0.1", 9)   # discard 端口，本机基本不开
    upstream.forget()
    reachable, detail = asyncio.run(upstream.probe(up, timeout=0.4))
    check("连不上的上游被判为不可达", not reachable, detail)
    check("不可达结论进了缓存", upstream.cached(up) is not None, str(upstream.cached(up)))

    orig_host = core_config.cfg.get("rcms.host")
    core_config.cfg.set("rcms.host", "http://127.0.0.1:9")
    try:
        target = upstream.target_for("/api/rcs_web/robot_detail")
        check("rcs_web 路径能解析出上游", target is not None and target.port == 9, str(target))
        check("本机接口不做预检", upstream.target_for("/api/util/system") is None)

        real_open = provider._open
        try:
            asyncio.run(api_invoke.call_api("GET", "/api/rcs_web/robot_detail",
                                            config=cfgx(upstream_probe=True, probe_timeout_s=0.4)))
            bad("上游不可达时 call_api 直接拒", "居然发出去了")
        except AiUpstreamDown as e:
            ok("上游不可达时 call_api 直接拒", str(e)[:70])
            check("异常带得上游名", e.upstream == "RCS", e.upstream)
        except Exception as e:  # noqa: BLE001
            bad("上游不可达时 call_api 直接拒", f"{type(e).__name__}: {e}")

        # 模型连着调同一个系统的三个接口：应当只在第一次探测，后面直接短路，
        # 而且不扣调用额度 —— 否则离线现场八轮全耗在超时上，一句结论都没有。
        upstream.forget()
        calls = [("c1", "call_api", args({"calls": [
            {"method": "GET", "path": "/api/rcs_web/robot_detail", "why": "看车"},
            {"method": "POST", "path": "/api/rcs_web/find_tasks_detail", "why": "看任务"},
        ]}))]
        again = turn(calls=[("c2", "call_api", args({"calls": [
            {"method": "GET", "path": "/api/rcs_web/robot_detail", "why": "再看车"},
        ]}))])
        state = _patch_open([turn(calls=calls), again, finish_stop(text="连不上 RCS，查不到。")])
        sess = agent.get_session("test-offline")
        evs = []

        async def run():
            async for ev in agent.run_turn(sess, "车为什么不动",
                                           config=cfgx(max_tool_rounds=6, max_api_calls=6,
                                                       upstream_probe=True, probe_timeout_s=0.4)):
                evs.append(ev)

        asyncio.run(run())
        provider._open = real_open  # type: ignore[assignment]

        downs = [e for e in evs if e.get("upstream_down")]
        check("不可达的调用被标记出来", len(downs) >= 2, str(downs)[:140])
        notices = [e for e in evs if e["type"] == "notice"]
        check("前端收到离线说明", any("连不上" in n["message"] for n in notices), str(notices)[:140])
        done = [e for e in evs if e["type"] == "done"][0]
        check("不可达不扣调用额度", done["api_calls"] == 0, str(done["api_calls"]))
        check("done 里带上不可达的上游", "RCS" in done.get("upstreams_down", {}), str(done.get("upstreams_down")))
        check("没有把轮次耗光", done["rounds"] <= 4, str(done["rounds"]))
        check("模型仍然给了结论", any(e["type"] == "delta" and "连不上" in e["text"] for e in evs), "")
    finally:
        core_config.cfg.set("rcms.host", orig_host)
        upstream.forget()

    # ── 轮次上限：必须解释，并且再要一次不带工具的收尾回答
    one = turn(calls=[("r1", "call_api", args({"calls": [
        {"method": "GET", "path": "/api/_aitest/ping", "why": "w"},
    ]}))])
    # 每轮换一个 query，绕开"同参数去重"，让轮次真的被用满
    rounds = [turn(calls=[(f"r{i}", "call_api", args({"calls": [
        {"method": "GET", "path": "/api/_aitest/ping", "query": {"i": i}, "why": "w"},
    ]}))]) for i in range(3)]
    state = _patch_open([*rounds, finish_stop(text="已查到的结论：服务正常。")])
    sess2 = agent.get_session("test-roundcap")
    evs2 = []

    async def run2():
        async for ev in agent.run_turn(sess2, "查", config=cfgx(max_tool_rounds=3, max_api_calls=99)):
            evs2.append(ev)

    asyncio.run(run2())
    provider._open = real_open  # type: ignore[assignment]

    notices2 = [e for e in evs2 if e["type"] == "notice"]
    check("轮次用尽时给出说明", any("max_tool_rounds" in n["message"] for n in notices2), str(notices2)[:160])
    check("说明里告诉用户去哪调", any("设置" in n["message"] for n in notices2), str(notices2)[:120])
    done2 = [e for e in evs2 if e["type"] == "done"][0]
    check("done 里带上被哪个上限截断", "轮次" in done2.get("limit_hit", ""), str(done2.get("limit_hit")))
    check("上限后仍产出收尾回答", any(e["type"] == "delta" and "结论" in e["text"] for e in evs2),
          str([e.get("text") for e in evs2 if e["type"] == "delta"])[:120])
    last_payload = state()["payloads"][-1]
    check("收尾那次请求不再带工具", not last_payload.get("tools"), str(last_payload.get("tools"))[:60])

    # ── 接口次数上限也要有说明
    two = turn(calls=[("b1", "call_api", args({"calls": [
        {"method": "GET", "path": "/api/_aitest/ping", "why": "w"},
        {"method": "POST", "path": "/api/_aitest/get_echo", "why": "w", "body": {"a": 1}},
        {"method": "GET", "path": "/api/_aitest/ping", "query": {"x": 1}, "why": "w"},
    ]}))])
    _patch_open([two, finish_stop(text="好")])
    sess3 = agent.get_session("test-apicap")
    evs3 = []

    async def run3():
        async for ev in agent.run_turn(sess3, "查", config=cfgx(max_tool_rounds=6, max_api_calls=2)):
            evs3.append(ev)

    asyncio.run(run3())
    provider._open = real_open  # type: ignore[assignment]
    check("接口次数用尽时给出说明",
          any(e["type"] == "notice" and "max_api_calls" in e["message"] for e in evs3),
          str([e for e in evs3 if e["type"] == "notice"])[:160])


DEFAULT_TEMPERATURE = 0.2


def main() -> int:
    t0 = time.time()
    print("AI 助手 P1 冒烟测试（离线：假模型 + 临时接口，不需要 Redis/RCMS）")
    try:
        install_test_routes()
        test_shrink()
        test_catalog()
        test_router()
        test_docs_and_limits()
        test_policy()
        test_provider()
        test_loop_readonly()
        test_loop_reasoning()
        test_loop_context_and_confirm()
        test_http()
        test_secret_never_shipped()
        test_offline_and_limits()
    except Exception as e:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        FAILED.append(f"运行中断: {e}")
    print(f"\n通过 {len(PASSED)} 项，失败 {len(FAILED)} 项，用时 {time.time() - t0:.1f}s")
    for f in FAILED:
        print(f"  ✗ {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
