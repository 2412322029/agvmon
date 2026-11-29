"""OpenAPI → AI 工具目录。

FastAPI 已经把 132 条路径 / 150 个 operation 的元信息暴露在 ``app.openapi()`` 里，
所以 AI 能调用什么**不需要再维护一份手写清单**，直接从 OpenAPI 生成，接口一改
目录自动跟着变。

省 token 的关键：完整 schema 约 100 KB（≈33k token），绝不能整体塞进提示。这里
把每个端点压成一行索引（方法 + 路径 + 一句话说明 + 参数名），并把"业务危险等级"
标在行尾；模型先用 ``search_apis`` 按关键词捞候选，再用 ``get_api_schema`` 取单个
端点的详细参数，最后 ``call_api`` 执行 —— 只有真正用到的接口才会进入上下文。
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any

from util.ai.errors import AiError

# 命中这些 glob 的路径不进目录：文件下载 / 图片流 / SSE 进度流 / 整张地图原文，
# 对语言模型没有意义（或动辄几百 KB），而且返回的不是 JSON。
_SKIP_PATH_GLOBS = (
    "*/download", "*/download/*", "*/download_file", "*/yuv2pngfile", "*/castor_cam_get_yuv",
    "*/stream_download", "*/get_dmdtx_all_size", "*/upload", "*/raw", "*/raw/*",
    "*/changelog", "*/background", "*/redis", "*/logbak/extract", "*/logbak/remote",
    "*/chat/*", "*/ws/*",
    "/api/ai/*",  # AI 助手自己的接口不能进清单，否则模型会调自己造成递归
)

# 明确禁止 AI 调用的路径（凭据、进程生命周期）。这一档不受 allow_write 影响，永远拒绝。
DENY_ALWAYS = (
    "/api/rcms/get_config",   # 返回 rcms/agv/EXMQ 明文密码
    "/api/util/restart",      # 重启服务
    "/api/rcms/update_config",
    "/api/agv/connect",
    "/api/agv/disconnect",
)

# 三档权限的默认规则，均可在 config.toml [ai] 里覆盖。
# 一律写成 "*/动作名"，不绑定 router 挂载前缀，改 prefix 也不会失效。
#   readonly_post: 命中则视为"查询"，只读模式下也允许
#   write:         需要 allow_write = true
#   dangerous:     需要 allow_write = true 且用户逐次确认
DEFAULT_READONLY_POST = (
    "*/find_*", "*/get_*", "*/check_*", "*/list*", "*/query", "*/search",
    "*/parse", "*/batch_parse", "*/ls", "*/remote_files", "*/decode_*",
    "*/remote_file_view", "*/usage", "*/map_elements", "*/amr_types",
    "*/valid_robot_num", "*/wcs_get_other_devices", "*/getPort", "*/sessions",
    "*/sessions/*", "*/local", "*/peers", "*/bssid-map", "*/pio", "*/pio_local",
    "*/wcs_task_state", "*/exception_logs/query", "*/system", "*/version",
)
DEFAULT_WRITE = ("*",)
DEFAULT_DANGEROUS = (
    # 动车 / 派单 / 取消任务
    "*/move_robot", "*/cancel_move_robot", "*/stopagv", "*/freeagv", "*/lift_amr",
    "*/cancel_trans_tasks", "*/forceCancelTask", "*/resumeAction", "*/transport",
    "*/saveport", "*/rm_tdcl", "*/find_remove_agv", "*/remove_agv_status",
    # 起停后台任务、写数据、改配置、装更新、开壳
    "*/start_*", "*/stop_*", "*/add_exception_logs", "*/update_config", "*/restart",
    "*/login", "*/login2", "*/background", "*/expire/*", "*/api/shell/*", "*/api/update/*",
    "*/api/user-script/*", "*/log_parser/clean/*", "*/notify", "*/encode_dmdtx_file",
)

# 少数 GET 其实会改状态（本项目沿用"动词即路径"的老写法），这些不按只读放行。
GET_MUTATORS = (
    "/api/agv/disconnect",         # 断开 AGV SSH 会话
    "/api/rcs_web/login2",         # 登录 RCS Web，会换 session
    "/api/agv/encode_dmdtx_file",  # 在服务端生成文件
)

TIER_READONLY = "readonly"
TIER_WRITE = "write"
TIER_DANGEROUS = "dangerous"

# 返回非 JSON 正文的响应类型 → 标记为 binary，call_api 会拒绝或截断
_BINARY_MEDIA = ("text/event-stream", "application/octet-stream", "image/", "video/", "audio/")


@dataclass
class Param:
    name: str
    location: str          # query / path / header / body
    type: str
    required: bool
    description: str = ""
    default: Any = None
    enum: list[Any] = field(default_factory=list)

    def brief(self) -> str:
        text = f"{self.name}({self.type}"
        if self.required:
            text += ",必填"
        elif self.default not in (None, ""):
            text += f",默认{self.default!r}"
        if self.enum:
            text += "|可选:" + "/".join(str(e) for e in self.enum[:8])
        return text + ")"


@dataclass
class ApiSpec:
    method: str
    path: str
    summary: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    params: list[Param] = field(default_factory=list)
    body_style: str = "none"        # none / object / raw
    tier: str = TIER_READONLY
    binary: bool = False

    @property
    def api_id(self) -> str:
        return f"{self.method} {self.path}"

    def one_line(self) -> str:
        """索引行：约 40~70 字符。"""
        names = ",".join(p.name for p in self.params if p.required) or "-"
        mark = "" if self.tier == TIER_READONLY else ("[写]" if self.tier == TIER_WRITE else "[危]")
        binary = "[流]" if self.binary else ""
        return f"{self.method} {self.path}{mark}{binary} {self.summary[:48]} 参数:{names}"

    def detail(self) -> str:
        """详情文本：get_api_schema 的返回内容。"""
        lines = [self.api_id]
        if self.summary:
            lines.append(f"说明: {self.summary}")
        if self.description:
            lines.append(f"细节: {self.description[:400]}")
        if self.tier != TIER_READONLY:
            need = "需要 allow_write=true，且每次都要用户确认" if self.tier == TIER_DANGEROUS else "需要 allow_write=true"
            lines.append(f"权限: {need}")
        if self.binary:
            lines.append("注意: 该接口返回流/二进制，不建议通过 AI 调用")
        query = [p for p in self.params if p.location == "query"]
        pathp = [p for p in self.params if p.location == "path"]
        if pathp:
            lines.append("path: " + " ".join(p.brief() for p in pathp))
        if query:
            lines.append("query: " + " ".join(p.brief() for p in query))
        if self.body_style == "object":
            body = [p for p in self.params if p.location == "body"]
            lines.append("body(json对象): " + (" ".join(p.brief() for p in body) if body else "见返回结构"))
        elif self.body_style == "raw":
            body = [p for p in self.params if p.location == "body"]
            one = body[0] if body else None
            tip = f"body 直接传该值本身（{one.brief()}），不要包成对象" if one else "body 直接传原始值"
            lines.append(f"body(非对象): {tip}")
        else:
            lines.append("body: 无")
        return "\n".join(lines)


class Catalog:
    """从 OpenAPI 文档构建的只读工具目录。"""

    def __init__(self, doc: dict, *, rules: dict[str, tuple[str, ...]] | None = None):
        self._rules = rules or {}
        self.components = doc.get("components", {}).get("schemas", {})
        self.specs: list[ApiSpec] = []
        self._build(doc)

    # ---------------- 构建 ----------------
    def _build(self, doc: dict) -> None:
        for path, item in sorted((doc.get("paths") or {}).items()):
            if not path.startswith("/api/"):
                continue
            if any(fnmatch.fnmatch(path, g) for g in _SKIP_PATH_GLOBS):
                continue
            for method, op in item.items():
                if method not in ("get", "post", "put", "delete", "patch"):
                    continue
                if not isinstance(op, dict):
                    continue
                spec = self._spec(method.upper(), path, op)
                if spec is not None:
                    self.specs.append(spec)
        self._by_id = {s.api_id: s for s in self.specs}

    def _spec(self, method: str, path: str, op: dict) -> ApiSpec | None:
        params: list[Param] = []
        for p in op.get("parameters") or []:
            p, _ = self._deref(p, set(), 0)
            schema = p.get("schema") or {}
            schema, _ = self._deref(schema, set(), 0)
            params.append(
                Param(
                    name=p.get("name", "?"),
                    location=p.get("in", "query"),
                    type=_type_of(schema),
                    required=bool(p.get("required")),
                    description=_clean_text(p.get("description") or schema.get("description") or ""),
                    default=schema.get("default"),
                    enum=list(schema.get("enum") or [])[:8],
                )
            )

        body_style, desc = self._body(op, params)
        binary = _is_binary(op)
        spec = ApiSpec(
            method=method,
            path=path,
            summary=_clean_text(op.get("summary") or op.get("operationId") or ""),
            description=_clean_text((op.get("description") or "")[:600]),
            tags=tuple(op.get("tags") or ()),
            params=params,
            body_style=body_style,
            binary=binary,
        )
        spec.tier = self._tier(method, path, body_style, desc)
        return spec

    def _body(self, op: dict, params: list[Param]) -> tuple[str, str]:
        """解析 requestBody，把字段摊平成 Param（body 位置）。"""
        rb = op.get("requestBody")
        if not rb:
            return "none", ""
        rb, _ = self._deref(rb, set(), 0)
        content = (rb.get("content") or {})
        schema = content.get("application/json", {}).get("schema") or {}
        schema, _ = self._deref(schema, set(), 0)
        props = schema.get("properties")
        if isinstance(props, dict) and props:
            required = set(schema.get("required") or [])
            for name, raw in props.items():
                s, _ = self._deref(raw, set(), 0)
                params.append(
                    Param(
                        name=name,
                        location="body",
                        type=_type_of(s),
                        required=name in required,
                        description=_clean_text(s.get("description") or ""),
                        default=s.get("default"),
                        enum=list(s.get("enum") or [])[:8],
                    )
                )
            return "object", ""
        if schema:
            one = Param(
                name="body",
                location="body",
                type=_type_of(schema),
                required=bool(rb.get("required")),
                description=_clean_text(schema.get("description") or "单个 Body 参数，直接传值"),
                enum=list(schema.get("enum") or [])[:8],
            )
            params.append(one)
            return "raw", one.name
        return "object", ""

    def _tier(self, method: str, path: str, body_style: str, _desc: str) -> str:
        if path in DENY_ALWAYS:
            return TIER_DANGEROUS
        # GET 默认视为只读，除非它本身会改状态 —— 否则清单里一半接口都要用户确认，
        # AI 连"看一眼 shell 会话列表"都做不到。
        if method == "GET" and path not in GET_MUTATORS:
            return TIER_READONLY
        if any(fnmatch.fnmatch(path, g) for g in self._rule("dangerous", DEFAULT_DANGEROUS)):
            return TIER_DANGEROUS
        if method in ("DELETE", "PATCH"):
            return TIER_DANGEROUS
        if any(fnmatch.fnmatch(path, g) for g in self._rule("readonly_post", DEFAULT_READONLY_POST)):
            return TIER_READONLY
        return TIER_WRITE

    def _rule(self, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        value = self._rules.get(key)
        if not value:
            return default
        return tuple(value)

    def _deref(self, node: Any, seen: set[str], depth: int) -> tuple[Any, bool]:
        """就地展开 ``$ref``，带环保护。"""
        if not isinstance(node, dict):
            return node, False
        ref = node.get("$ref")
        if isinstance(ref, str):
            name = ref.rsplit("/", 1)[-1]
            if name in seen or depth > 5:
                return {"type": "object", "description": f"(递归引用 {name})"}, True
            target = self.components.get(name)
            if target is None:
                return {"type": "object"}, True
            return self._deref(target, seen | {name}, depth + 1)
        out = {}
        for k, v in node.items():
            if k in ("example", "examples", "title", "xml", "extensions"):
                continue
            if isinstance(v, dict):
                out[k] = self._deref(v, seen, depth)[0]
            elif isinstance(v, list):
                out[k] = [self._deref(i, seen, depth)[0] if isinstance(i, dict) else i for i in v]
            else:
                out[k] = v
        return out, False

    # ---------------- 查询 ----------------
    @property
    def count(self) -> int:
        return len(self.specs)

    def tags_summary(self) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for s in self.specs:
            for t in (s.tags or ("其他",)):
                counts[t] = counts.get(t, 0) + 1
        return sorted(counts.items(), key=lambda kv: -kv[1])

    def get(self, api_id: str) -> ApiSpec | None:
        text = re.sub(r"\s+", " ", (api_id or "").strip())
        if not text:
            return None
        # 只有方法名可以大写，路径大小写敏感（/api/user-script 与 /api/user_script 不同）
        if " " in text and re.match(r"^[A-Za-z]+ ", text):
            method, path = text.split(" ", 1)
            key = f"{method.upper()} {path.strip()}"
        else:
            key = text
        spec = self._by_id.get(key)
        if spec:
            return spec
        tail = key.split(" ", 1)[-1].rstrip("/")
        method_hint = key.split(" ")[0] if " " in key else ""
        cands = [s for s in self.specs if s.path.rstrip("/") == tail]
        if method_hint:
            cands = [s for s in cands if s.method == method_hint.upper()] or cands
        return cands[0] if cands else None

    def search(self, keyword: str = "", *, limit: int = 18, tag: str = "", tier: str = "") -> list[ApiSpec]:
        """按关键词打分排序。空关键词返回全部（受 limit 限制），供分组浏览。"""
        terms = [t.lower() for t in re.split(r"[\s,，/]+", keyword) if t]
        out = []
        for s in self.specs:
            if tag and tag.lower() not in " ".join(s.tags).lower():
                continue
            if tier and s.tier != tier:
                continue
            score = _score(s, terms) if terms else 1
            if terms and score <= 0:
                continue
            out.append((score, s))
        out.sort(key=lambda kv: (-kv[0], kv[1].path))
        return [s for _, s in out[:limit]]

    def index_text(self, keyword: str = "", *, limit: int = 18, tag: str = "", tier: str = "") -> str:
        specs = self.search(keyword, limit=limit, tag=tag, tier=tier)
        if not specs:
            return "没有匹配的接口。换个关键词，或用 list_tags 看看有哪些分组。"
        return "\n".join(s.one_line() for s in specs)


def _score(spec: ApiSpec, terms: list[str]) -> int:
    path = spec.path.lower()
    summary = spec.summary.lower()
    desc = spec.description.lower()
    tags = " ".join(spec.tags).lower()
    pnames = " ".join(p.name.lower() + " " + p.description.lower() for p in spec.params)
    total = 0
    for t in terms:
        if t in path:
            total += 10
        if t in summary:
            total += 7
        if t in desc:
            total += 3
        if t in tags:
            total += 3
        if t in pnames:
            total += 4
    return total


def _type_of(schema: dict) -> str:
    if not isinstance(schema, dict):
        return "any"
    if "type" in schema:
        t = schema["type"]
        if t == "array":
            item = schema.get("items") or {}
            return f"array<{_type_of(item) if isinstance(item, dict) else 'any'}>"
        if t == "object" and schema.get("properties"):
            return "object"
        return t
    if "anyOf" in schema:
        parts = [_type_of(s) for s in schema["anyOf"] if isinstance(s, dict)]
        return "|".join(p for p in parts if p != "null") or "any"
    if "properties" in schema:
        return "object"
    if "items" in schema:
        return "array"
    return "any"


def _is_binary(op: dict) -> bool:
    for resp in (op.get("responses") or {}).values():
        if not isinstance(resp, dict):
            continue
        for media in (resp.get("content") or {}):
            if any(media.startswith(b) or media == b for b in _BINARY_MEDIA):
                return True
    return False


def _clean_text(text: str) -> str:
    """去掉换行和 markdown 噪声，控制长度。"""
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()[:300]


_cache: Catalog | None = None


def get_catalog(*, refresh: bool = False) -> Catalog:
    """构建并缓存目录（进程内一次）。"""
    global _cache
    if _cache is None or refresh:
        from util.ai.settings import ai_config

        doc = _openapi_doc()
        _cache = Catalog(doc, rules=ai_config().tool_rules)
    return _cache


def _openapi_doc() -> dict:
    from backend.app import app

    doc = app.openapi()
    if not isinstance(doc, dict):
        raise AiError("无法读取 OpenAPI 文档")
    return doc
