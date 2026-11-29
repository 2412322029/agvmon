"""AI 模块的公共异常。"""

from __future__ import annotations


class AiError(Exception):
    """AI 助手相关的通用错误，消息直接给模型或用户看，所以要写清楚。"""


class AiNotConfigured(AiError):
    """缺少 api_key / base_url / model 等必要配置。"""


class AiPolicyBlocked(AiError):
    """被读写闸门拒绝调用某个接口。"""


class AiUpstreamDown(AiError):
    """接口依赖的外部系统（RCS/WCS）连不上。

    单独立一个类型，是为了让 loop 把它和"参数写错"区分开：参数错该改参数重试，
    上游不通则整个系统的接口本次都别再调了，否则只会把轮次耗光。
    """

    def __init__(self, message: str, *, upstream: str = "", label: str = "", detail: str = ""):
        super().__init__(message)
        self.upstream = upstream
        self.label = label
        self.detail = detail
