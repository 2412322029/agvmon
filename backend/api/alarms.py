"""告警显示接口（对齐监控客户端告警中心/告警信息条）。

- ``GET  /api/alarms/list``    查询告警（按地图/模块/状态/等级/关键字过滤）
- ``GET  /api/alarms/summary`` 持续告警摘要与连接状态
- ``POST /api/alarms/refresh`` 立即拉取一次平台告警与机器人实时告警
- ``POST /api/alarms/clear``   清空本地告警表（不回写服务端）
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query

from util.net.alarm_service import get_alarm_service

alarm_router = APIRouter(prefix="/alarms", tags=["alarms"])


def _ensure_service():
    # 告警服务随实时数据进程（EXMQ）启停，这里只取状态，不隐式启动
    return get_alarm_service()


@alarm_router.get("/list")
def list_alarms(
    map_code: str = Query("", description="地图代码，空为全部地图"),
    module: int | None = Query(None, description="告警模块：1 设备 2 服务 4 电梯 11 充电桩"),
    status: int | None = Query(None, description="状态：1 持续 0 解除"),
    level: int | None = Query(None, description="等级：1 严重 2 一般"),
    keyword: str = Query("", description="来源/类型/描述关键字"),
    limit: int = Query(1000, ge=1, le=1000),
):
    service = _ensure_service()
    return service.list_payload(
        map_code=map_code,
        module=module,
        status=status,
        level=level,
        keyword=keyword,
        limit=limit,
    )


@alarm_router.get("/summary")
def alarm_summary():
    service = _ensure_service()
    payload = service.realtime_payload()
    payload["stats"] = service.stats()
    return {"success": True, **payload}


@alarm_router.post("/refresh")
def refresh_alarms():
    service = _ensure_service()
    service.refresh_now()
    payload = service.list_payload(limit=1000)
    payload["stats"] = service.stats()
    return payload


@alarm_router.post("/clear")
def clear_alarms(payload: dict = Body(default_factory=dict)):
    service = _ensure_service()
    guids = payload.get("guids") if isinstance(payload, dict) else None
    if isinstance(guids, list):
        cleared = service.clear([str(item) for item in guids])
    else:
        cleared = service.clear()
    return {"success": True, "cleared": cleared}