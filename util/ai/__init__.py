"""AI 助手能力包。

设计要点（与方案一致）：不额外写一套"AI 专用接口"，而是把 FastAPI 已有的
150 个 REST 端点当作工具来源，靠 **渐进披露 + 返回体压缩** 把每次请求的固定
开销从 ~33k token 压到 ~1.2k token。

模块划分::

    shrink.py    返回体压缩 / 凭据掩码 / 字节预算（省 token 的主力）
    catalog.py   OpenAPI → 工具目录（索引、关键词检索、单接口 schema）
    invoke.py    进程内 ASGITransport 调用 + 三档读写闸门
    provider.py  OpenAI 兼容 /chat/completions 流式客户端（只依赖 httpx）
    loop.py      agent 循环：工具轮次、历史压缩、确认中断、用量统计
"""

from util.ai.errors import AiError, AiNotConfigured, AiPolicyBlocked

__all__ = ["AiError", "AiNotConfigured", "AiPolicyBlocked"]
