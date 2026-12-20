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

from util.ai import api_docs
from util.ai.api_docs import docs_for
from util.ai.errors import AiError

# 命中这些 glob 的路径不进目录：文件下载 / 图片流 / SSE 进度流 / 整张地图原文，
# 对语言模型没有意义（或动辄几百 KB），而且返回的不是 JSON。
_SKIP_PATH_GLOBS = (
    "*/download", "*/download/*", "*/download_file", "*/castor_cam_get_yuv",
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
    "*/analyze_local", "*/analyze_remote",
    "*/wcs_task_state", "*/exception_logs/query", "*/system", "*/version",
)
DEFAULT_WRITE = ("*",)
DEFAULT_DANGEROUS = (
    # 动车 / 派单 / 取消任务 / 绑定关系
    "*/move_robot", "*/cancel_move_robot", "*/cancel_robot_task", "*/stopagv", "*/freeagv", "*/lift_amr",
    "*/cancel_task_chain", "*/transport", "*/generate_task", "*/bind_storage_carrier",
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

# 目录即白名单：不在目录里（被 _SKIP_PATH_GLOBS 排除的二进制/流式/超大接口）
# 或标了 hidden（前端管线、3.x 遗留）的接口，AI **既看不到也调不到**。
# 只"藏"不"拦"是自欺欺人 —— 路径是公开的，/docs 里全写着，模型换个写法就能命中。
# 确实需要放开时用 [ai] allow_extra_apis 显式加 glob，而不是靠模型猜。
def is_offered(spec: ApiSpec | None, *, allow_extra: tuple[str, ...] = ()) -> bool:
    """这个接口是否对 AI 开放（可检索 = 可调用，同一个判定）。"""
    if spec is None:
        return False
    if not spec.hidden:
        return True
    return any(fnmatch.fnmatch(spec.path, g) for g in allow_extra)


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
    # 来自 api_docs 的人工说明（模型主要靠这些判断该不该调）
    use: str = ""
    when: str = ""
    avoid: str = ""
    needs: str = ""
    risk: str = ""
    pair: tuple[str, ...] = ()
    core: bool = False
    hidden: bool = False

    @property
    def api_id(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def label(self) -> str:
        """索引行里代表"这是干什么的"那句话。"""
        return self.use or self.description or self.summary

    def one_line(self) -> str:
        """索引行：约 60~90 字符，模型据此决定要不要看详情。"""
        names = ",".join(p.name for p in self.params if p.required) or "-"
        mark = "" if self.tier == TIER_READONLY else ("[写]" if self.tier == TIER_WRITE else "[危]")
        binary = "[流]" if self.binary else ""
        star = "*" if self.core else ""
        return f"{self.method} {self.path}{mark}{binary}{star} {self.label[:66]} 必传:{names}"

    def detail(self) -> str:
        """详情文本：get_api_schema 的返回内容。"""
        lines = [self.api_id]
        if self.summary and self.summary != self.label:
            lines.append(f"接口: {self.summary}")
        if self.label:
            lines.append(f"用途: {self.label}")
        if self.when:
            lines.append(f"何时用: {self.when}")
        if self.avoid:
            lines.append(f"别用/改用: {self.avoid}")
        if self.needs:
            lines.append(f"前置: {self.needs}")
        if self.risk:
            lines.append(f"风险: {self.risk}")
        if self.pair:
            lines.append(f"常搭配: {'、'.join(self.pair)}")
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

    def __init__(
        self,
        doc: dict,
        *,
        rules: dict[str, tuple[str, ...]] | None = None,
        legacy_enabled: bool = False,
    ):
        self._rules = rules or {}
        self._legacy_enabled = legacy_enabled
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
        self._apply_docs(spec)
        return spec

    def _apply_docs(self, spec: ApiSpec) -> None:
        """把 api_docs 里的人工说明并进来。"""
        doc = docs_for(spec.path)
        spec.use = doc.get("use", "")
        spec.when = doc.get("when", "")
        spec.avoid = doc.get("avoid", "")
        spec.needs = doc.get("needs", "")
        spec.risk = doc.get("risk", "")
        spec.pair = tuple(doc.get("pair") or ())
        spec.core = bool(doc.get("core"))
        # hidden = 不进检索池（省 token、防误调）。它**不再是安全边界**：
        # 能不能调由 tier 规则决定，见 invoke.check_policy 与 DEFAULT_ALLOW_EXTRA。
        spec.hidden = any(
            fnmatch.fnmatch(spec.path, g) for g in self._rule("hidden", api_docs.HIDDEN_PATHS)
        ) or (not self._legacy_enabled and any(
            fnmatch.fnmatch(spec.path, g) for g in api_docs.LEGACY_PATHS
        ))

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
        # DENY_ALWAYS 不再在这里变成 dangerous：那是"绝对禁止"，不是"确认后可用"，
        # 混进三档里会让 allow_write=true 顺手把它放过。绝对禁止只在
        # invoke.check_policy 一处判。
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

    def search(
        self,
        keyword: str = "",
        *,
        limit: int = 18,
        tag: str = "",
        tier: str = "",
        include_hidden: bool = False,
    ) -> list[ApiSpec]:
        """按关键词打分排序。空关键词返回全部（受 limit 限制），供分组浏览。

        默认跳过 hidden（纯前端管线接口、以及 4.x 现场的 3.x 遗留接口）——
        候选越少，模型越不会拿着不相干的接口乱试。
        """
        terms = [t.lower() for t in re.split(r"[\s,，/]+", keyword) if t]
        out = []
        for s in self.specs:
            if s.hidden and not include_hidden:
                continue
            if tag and tag.lower() not in " ".join(s.tags).lower():
                continue
            if tier and s.tier != tier:
                continue
            score = _score(s, terms) if terms else (2 if s.core else 1)
            if terms and score <= 0:
                continue
            out.append((score, s))
        out.sort(key=lambda kv: (-kv[0], kv[1].path))
        return [s for _, s in out[:limit]]

    def index_text(
        self,
        keyword: str = "",
        *,
        limit: int = 18,
        tag: str = "",
        tier: str = "",
        include_hidden: bool = False,
    ) -> str:
        specs = self.search(keyword, limit=limit, tag=tag, tier=tier, include_hidden=include_hidden)
        if not specs:
            return (
                "没有匹配的接口。系统里对口接口大概长这样："
                + "、".join(t for t, _ in self.tags_summary()[:6])
                + "；再确认一次问题需要哪类数据，或者直接告诉用户没有这个能力，不要继续换词试探。"
            )
        return "\n".join(s.one_line() for s in specs)


def _score(spec: ApiSpec, terms: list[str]) -> int:
    path = spec.path.lower()
    # 人工说明比自动生成的 "Find Tasks Detail Api" 有信息量得多，命中它才排得上号
    label = spec.label.lower()
    guided = " ".join(
        t for t in (spec.when, spec.avoid, spec.needs, " ".join(spec.pair)) if t
    ).lower()
    tags = " ".join(spec.tags).lower()
    pnames = " ".join(p.name.lower() + " " + p.description.lower() for p in spec.params)
    total = 0
    for t in terms:
        if t in path:
            total += 10
        if t in label:
            total += 8
        if t in guided:
            total += 6
        if t in spec.description.lower():
            total += 3
        if t in tags:
            total += 3
        if t in pnames:
            total += 4
    if total and spec.core:
        total += 5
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
_cache_key: Any = None


def get_catalog(*, refresh: bool = False) -> Catalog:
    """构建并缓存目录。缓存键带上 legacy_apis —— 它是行为开关，不是可选项。"""
    global _cache, _cache_key
    from util.ai.settings import ai_config

    config = ai_config()
    key = (config.legacy_apis, tuple(sorted(config.tool_rules.items())))
    if _cache is None or refresh or _cache_key != key:
        _cache = Catalog(_openapi_doc(), rules=config.tool_rules, legacy_enabled=config.legacy_apis)
        _cache_key = key
    return _cache


def _openapi_doc() -> dict:
    from backend.app import app

    doc = app.openapi()
    if not isinstance(doc, dict):
        raise AiError("无法读取 OpenAPI 文档")
    return doc
