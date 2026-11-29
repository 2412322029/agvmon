"""AI 模块的公共异常。"""

from __future__ import annotations


class AiError(Exception):
    """AI 助手相关的通用错误，消息直接给模型或用户看，所以要写清楚。"""


class AiNotConfigured(AiError):
    """缺少 api_key / base_url / model 等必要配置。"""


class AiPolicyBlocked(AiError):
    """被读写闸门拒绝调用某个接口。"""
