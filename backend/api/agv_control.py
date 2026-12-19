"""AGV 直连控制接口 —— 「工具 → AGV 控制」页面的 REST + WebSocket 后端。

REST（统一挂在 ``/api/agv-control`` 前缀下）::

    GET    /api/agv-control/config                     # 默认配置（不返回密码明文）
    POST   /api/agv-control/probe                      # 只读探测 9000 端口
    GET    /api/agv-control/sessions                   # 会话列表
    POST   /api/agv-control/sessions                   # 新建会话并连接
    GET    /api/agv-control/sessions/{sid}             # 会话快照
    DELETE /api/agv-control/sessions/{sid}             # 删除会话（同时断开）
    POST   /api/agv-control/sessions/{sid}/connect     # 连接/重连
    POST   /api/agv-control/sessions/{sid}/disconnect  # 主动断开（不自动重连）
    POST   /api/agv-control/sessions/{sid}/move        # 运动（租约；前端按住续发）
    POST   /api/agv-control/sessions/{sid}/release     # 松开/停止运动
    POST   /api/agv-control/sessions/{sid}/stop        # 停止
    POST   /api/agv-control/sessions/{sid}/estop       # 急停
    POST   /api/agv-control/sessions/{sid}/action      # lift/light/charge/avd
    POST   /api/agv-control/sessions/{sid}/capability  # 新协议能力 JSON（msgType 3）
    POST   /api/agv-control/sessions/{sid}/actuator    # 旧协议执行器（可按住 lease_ms）
    POST   /api/agv-control/sessions/{sid}/release-actuator
    POST   /api/agv-control/sessions/{sid}/raw         # 原始帧
    GET    /api/agv-control/sessions/{sid}/log         # 增量日志
    DELETE /api/agv-control/sessions/{sid}/log         # 清空日志

WebSocket::

    /ws/agv-control/{sid}

    服务端推送：snapshot / state / log / telemetry / command / motion /
                actuator_hold / tick / alert / error / heartbeat / cleared
    客户端可发：``ping``、``snapshot``、``clear``、
                ``{"type":"move","vx":100,"vy":0,"rot":0,"lease_ms":900}``、
                ``{"type":"release_motion"}``、
                ``{"type":"actuator","code":1314,"value":1,"lease_ms":900}``、
                ``{"type":"release_actuator"}``
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from util.core.logger import logger
from util.net.agv_control import (
    AgvControlError,
    ProbeError,
    agv_sessions,
    app_config,
    probe_agv,
)

agv_control_router = APIRouter(prefix="/agv-control", tags=["agv-control"])

# 控制通道断开后等待一小段时间再销毁会话，避免短暂网络抖动误删
_SESSION_IDLE_DESTROY_SECONDS = 5.0
_pending_destroy: dict[str, asyncio.TimerHandle] = {}


def _cancel_pending_destroy(session_id: str) -> None:
    handle = _pending_destroy.pop(session_id, None)
    if handle is not None:
        handle.cancel()


def _schedule_session_destroy(session_id: str) -> None:
    _cancel_pending_destroy(session_id)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    def _fire() -> None:
        _pending_destroy.pop(session_id, None)
        session = agv_sessions.get(session_id)
        if session is None or session.subscriber_count > 0:
            return

        async def _destroy() -> None:
            with contextlib.suppress(Exception):
                removed = await asyncio.to_thread(agv_sessions.remove, session_id)
                if removed:
                    logger.info(f"AGV 控制会话 {session_id} 已无客户端连接，自动销毁")

        loop.create_task(_destroy())

    _pending_destroy[session_id] = loop.call_later(
        _SESSION_IDLE_DESTROY_SECONDS, _fire
    )


# ----------------------------------------------------------------------
# 请求模型
# ----------------------------------------------------------------------
class ProbeRequest(BaseModel):
    host: str = Field(..., description="AGV IP 或主机名")
    timeout: float | None = Field(None, ge=0.5, le=30, description="探测超时（秒）")


class CreateSessionRequest(BaseModel):
    host: str = Field(..., description="AGV IP 或主机名")
    name: str | None = Field(None, description="显示名称，缺省为 IP")
    username: str | None = Field(None, description="控制登录用户名；留空使用配置文件默认值")
    password: str | None = Field(None, description="控制登录密码；留空使用配置文件默认值")
    protocol: Literal["auto", "new", "old"] = Field("auto", description="协议选择")
    auto_reconnect: bool | None = Field(None, description="断线后是否自动重连；留空使用默认")
    connect: bool = Field(True, description="创建后是否立即连接")


class MoveRequest(BaseModel):
    vx: int = Field(0, description="前进/后退速度（mm/s，正为前进）")
    vy: int = Field(0, description="横移速度（正为左移/协议 vel_y）")
    rot: int = Field(0, description="旋转速度（omg/rotVel）")
    lease_ms: int | None = Field(None, ge=100, le=5000, description="运动租约（毫秒）")
    duration: float | None = Field(None, gt=0, le=30, description="固定持续时间（秒，可选）")


class ActionRequest(BaseModel):
    action: str = Field(..., description="lift_up / lift_down / pod_light_on / ...")


class CapabilityRequest(BaseModel):
    cmd_type: str = Field(..., description="能力模板指令，如 PARAM_EXECUTE_LIFT_UP")
    params: dict[str, str] = Field(default_factory=dict, description="附加参数键值")
    repeat: int = Field(1, ge=1, le=100, description="重复发送次数（长按）")
    interval: float = Field(0.1, ge=0.0, le=5.0, description="重复间隔（秒）")


class ActuatorRequest(BaseModel):
    code: int = Field(..., description="执行器 msgType，如 0x522(1314)")
    value: int = Field(..., description="执行器 value")
    duration: float | None = Field(None, ge=0, le=10, description="持续发送时长（秒）")
    lease_ms: int | None = Field(None, ge=100, le=5000, description="按住租约（毫秒）")


class RawRequest(BaseModel):
    msg_type: int = Field(..., description="消息类型")
    frame_json: str = Field("{}", alias="json", description="新协议 JSON 载荷")
    value: int = Field(0, description="旧协议原始 value")

    model_config = {"populate_by_name": True}


def _error(message: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail=message)


def _require(session_id: str):
    try:
        return agv_sessions.require(session_id)
    except AgvControlError as exc:
        raise _error(str(exc), 404) from exc


# ----------------------------------------------------------------------
# REST 接口
# ----------------------------------------------------------------------
@agv_control_router.get("/config")
async def get_control_config():
    """前端默认配置（用户名、端口、限速等；不返回默认密码明文）。"""
    return {"success": True, "config": app_config()}


@agv_control_router.post("/probe")
async def probe_device(payload: ProbeRequest):
    """只读探测 AGV 控制端口（TCP 9000），不登录。"""
    try:
        info = await asyncio.to_thread(probe_agv, payload.host, payload.timeout)
    except ProbeError as exc:
        raise _error(str(exc), 400) from exc
    except Exception as exc:  # noqa: BLE001
        raise _error(f"探测失败：{exc}", 400) from exc
    return {"success": True, "probe": info}


@agv_control_router.get("/sessions")
async def list_sessions():
    return {"success": True, "sessions": agv_sessions.list()}


@agv_control_router.post("/sessions")
async def create_session(payload: CreateSessionRequest):
    try:
        session = agv_sessions.create(
            payload.host,
            name=payload.name,
            username=payload.username or None,
            password=payload.password or None,
            protocol=payload.protocol,
            auto_reconnect=payload.auto_reconnect,
        )
    except AgvControlError as exc:
        raise _error(str(exc)) from exc

    if payload.connect:
        session.start()
        snapshot = await asyncio.to_thread(session.wait_initial)
    else:
        snapshot = session.snapshot()
    success = snapshot["state"] == "connected"
    error = "" if success else snapshot.get("last_error") or snapshot.get("note") or ""
    return {
        "success": success,
        "error": error,
        "session": snapshot,
        "log": session.log_entries(limit=200),
    }


@agv_control_router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    session = _require(session_id)
    return {"success": True, "session": session.snapshot()}


@agv_control_router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    _cancel_pending_destroy(session_id)
    removed = await asyncio.to_thread(agv_sessions.remove, session_id)
    if not removed:
        raise _error(f"会话不存在: {session_id}", 404)
    return {"success": True, "message": "会话已删除"}


@agv_control_router.post("/sessions/{session_id}/connect")
async def connect_session(session_id: str):
    session = _require(session_id)
    session.start()
    snapshot = await asyncio.to_thread(session.wait_initial)
    success = snapshot["state"] == "connected"
    error = "" if success else snapshot.get("last_error") or snapshot.get("note") or ""
    return {"success": success, "error": error, "session": snapshot}


@agv_control_router.post("/sessions/{session_id}/disconnect")
async def disconnect_session(session_id: str):
    session = _require(session_id)
    snapshot = await asyncio.to_thread(session.disconnect)
    return {"success": True, "session": snapshot}


@agv_control_router.post("/sessions/{session_id}/move")
async def move_session(session_id: str, payload: MoveRequest):
    session = _require(session_id)
    try:
        result = await asyncio.to_thread(
            session.set_motion,
            payload.vx,
            payload.vy,
            payload.rot,
            lease_ms=payload.lease_ms,
            duration=payload.duration,
        )
    except AgvControlError as exc:
        raise _error(str(exc)) from exc
    return {
        "success": True,
        "motion": result.get("motion"),
        "detail": result.get("detail", ""),
        "session": session.snapshot(),
    }


@agv_control_router.post("/sessions/{session_id}/release")
async def release_motion(session_id: str):
    session = _require(session_id)
    result = await asyncio.to_thread(session.release_motion, "前端松开")
    return {"success": True, **result, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/stop")
async def stop_session(session_id: str):
    session = _require(session_id)
    cmd = await asyncio.to_thread(session.stop)
    return {"success": bool(cmd.get("ok")), "command": cmd, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/estop")
async def estop_session(session_id: str):
    session = _require(session_id)
    cmd = await asyncio.to_thread(session.estop)
    return {"success": bool(cmd.get("ok")), "command": cmd, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/action")
async def action_session(session_id: str, payload: ActionRequest):
    session = _require(session_id)
    cmd = await asyncio.to_thread(session.action, payload.action)
    return {"success": bool(cmd.get("ok")), "command": cmd, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/capability")
async def capability_session(session_id: str, payload: CapabilityRequest):
    session = _require(session_id)
    cmd = await asyncio.to_thread(
        session.capability,
        payload.cmd_type,
        payload.params,
        payload.repeat,
        payload.interval,
    )
    return {"success": bool(cmd.get("ok")), "command": cmd, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/actuator")
async def actuator_session(session_id: str, payload: ActuatorRequest):
    session = _require(session_id)
    try:
        if payload.lease_ms is not None:
            result = await asyncio.to_thread(
                session.actuator,
                payload.code,
                payload.value,
                lease_ms=payload.lease_ms,
            )
            return {"success": True, **result, "session": session.snapshot()}
        cmd = await asyncio.to_thread(
            session.actuator,
            payload.code,
            payload.value,
            duration=payload.duration,
        )
    except AgvControlError as exc:
        raise _error(str(exc)) from exc
    return {"success": bool(cmd.get("ok")), "command": cmd, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/release-actuator")
async def release_actuator(session_id: str):
    session = _require(session_id)
    result = await asyncio.to_thread(session.release_actuator, "前端松开")
    return {"success": True, **result, "session": session.snapshot()}


@agv_control_router.post("/sessions/{session_id}/raw")
async def raw_session(session_id: str, payload: RawRequest):
    session = _require(session_id)
    cmd = await asyncio.to_thread(
        session.raw, payload.msg_type, payload.frame_json, payload.value
    )
    return {"success": bool(cmd.get("ok")), "command": cmd, "session": session.snapshot()}


@agv_control_router.get("/sessions/{session_id}/log")
async def get_log(
    session_id: str,
    after_seq: int = Query(0, ge=0, description="只返回序号大于该值的记录"),
    limit: int = Query(400, ge=1, le=2000, description="最多返回条数"),
):
    session = _require(session_id)
    entries = session.log_entries(after_seq=after_seq, limit=limit)
    return {
        "success": True,
        "session": session.snapshot(),
        "log": entries,
        "last_seq": session.snapshot()["last_seq"],
    }


@agv_control_router.delete("/sessions/{session_id}/log")
async def clear_log(session_id: str):
    session = _require(session_id)
    session.clear_log()
    return {"success": True, "message": "记录已清空"}


# ----------------------------------------------------------------------
# WebSocket 端点
# ----------------------------------------------------------------------
async def _handle_ws_message(websocket: WebSocket, session, message: dict) -> None:
    msg_type = str(message.get("type") or "").lower()

    if msg_type in ("ping", ""):
        await websocket.send_json({"type": "pong"})
        return

    if msg_type == "snapshot":
        await websocket.send_json(
            {
                "type": "snapshot",
                "data": session.snapshot(),
                "log": session.log_entries(limit=400),
            }
        )
        return

    if msg_type == "clear":
        session.clear_log()
        return

    if msg_type == "move":
        try:
            try:
                vx = int(message.get("vx") or 0)
                vy = int(message.get("vy") or 0)
                rot = int(message.get("rot") or 0)
                lease_ms = message.get("lease_ms")
                duration = message.get("duration")
                await asyncio.to_thread(
                    session.set_motion,
                    vx,
                    vy,
                    rot,
                    lease_ms=int(lease_ms) if lease_ms is not None else None,
                    duration=float(duration) if duration is not None else None,
                )
            except (TypeError, ValueError) as exc:
                raise AgvControlError(f"运动参数无效：{exc}", code="BAD_PARAM", retryable=False) from exc
        except AgvControlError as exc:
            await websocket.send_json({"type": "error", "message": exc.message})
        return

    if msg_type in ("release_motion", "release"):
        with contextlib.suppress(Exception):
            await asyncio.to_thread(session.release_motion, "前端松开")
        return

    if msg_type == "actuator":
        try:
            try:
                code = int(message.get("code"))
                value = int(message.get("value"))
            except (TypeError, ValueError) as exc:
                raise AgvControlError("执行器参数无效", code="BAD_PARAM", retryable=False) from exc
            lease_ms = message.get("lease_ms")
            if lease_ms is not None:
                await asyncio.to_thread(
                    session.actuator, code, value, lease_ms=int(lease_ms)
                )
            else:
                await asyncio.to_thread(
                    session.actuator,
                    code,
                    value,
                    duration=(
                        float(message.get("duration"))
                        if message.get("duration") is not None
                        else None
                    ),
                )
        except AgvControlError as exc:
            await websocket.send_json({"type": "error", "message": exc.message})
        return

    if msg_type == "release_actuator":
        with contextlib.suppress(Exception):
            await asyncio.to_thread(session.release_actuator, "前端松开")
        return

    await websocket.send_json(
        {"type": "error", "message": f"不支持的消息类型: {msg_type}"}
    )


async def websocket_agv_control_endpoint(websocket: WebSocket, session_id: str) -> None:
    """AGV 控制会话实时通道：推送状态/日志/遥测/指令反馈，并接收运动续租指令。"""
    session = agv_sessions.get(session_id)
    if session is None:
        await websocket.accept()
        await websocket.send_json(
            {"type": "error", "message": f"会话不存在: {session_id}"}
        )
        await websocket.close(code=4404)
        return

    await websocket.accept()
    queue = session.subscribe_exclusive()
    if queue is None:
        await websocket.send_json(
            {
                "type": "error",
                "code": "SESSION_OCCUPIED",
                "message": "该会话已被其他客户端连接，无法同时控制",
            }
        )
        await websocket.close(code=4409)
        return
    session.bind_loop(asyncio.get_running_loop())
    _cancel_pending_destroy(session_id)

    await websocket.send_json(
        {
            "type": "snapshot",
            "data": session.snapshot(),
            "log": session.log_entries(limit=400),
        }
    )

    async def _pump() -> None:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=25)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat"})
                continue
            await websocket.send_json(event)

    async def _reader() -> None:
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                await websocket.send_json(
                    {"type": "error", "message": "消息必须是 JSON 对象"}
                )
                continue
            await _handle_ws_message(websocket, session, message)

    pump_task = asyncio.create_task(_pump())
    pump_task.set_name(f"agvctl-ws-pump-{session_id}")
    reader_task = asyncio.create_task(_reader())
    reader_task.set_name(f"agvctl-ws-reader-{session_id}")

    try:
        done, pending = await asyncio.wait(
            {pump_task, reader_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        for task in done:
            if task.cancelled():
                continue
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                logger.debug(f"AGV 控制 WebSocket 会话 {session_id} 结束: {exc}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"AGV 控制 WebSocket 处理异常 ({session_id}): {exc}")
    finally:
        for task in (pump_task, reader_task):
            if not task.done():
                task.cancel()
        session.unsubscribe(queue)
        if session.subscriber_count == 0 and agv_sessions.get(session_id) is session:
            _schedule_session_destroy(session_id)
        with contextlib.suppress(Exception):
            await websocket.close()