"""管理操作来源判定：本机，或 config.toml [admin] allowed_hosts 中的 IP。

不依赖 FastAPI，便于接口层之外复用；传入的 headers 只需支持 ``get``。
"""

from util.core.config import admin_allowed_hosts

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def is_forwarded(headers) -> bool:
    """请求是否带反向代理转发头。"""
    return bool(
        headers.get("x-forwarded-for")
        or headers.get("x-real-ip")
        or headers.get("forwarded")
    )


def can_manage(client_host: str | None, headers) -> bool:
    """是否有权执行管理操作（重启服务、读写/切换配置）。

    白名单来源按显式授权处理，即使带转发头也按客户端 IP 匹配；本机来源则要求
    不带转发头——同机反代会把所有外部来源都变成 127.0.0.1，直接放行等于闸门失效。
    """
    if not client_host:
        return False
    if client_host in admin_allowed_hosts():
        return True
    if is_forwarded(headers):
        return False
    return client_host in LOCAL_HOSTS