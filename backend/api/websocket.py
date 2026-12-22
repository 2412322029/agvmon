import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta

import orjson
from fastapi import WebSocket
from fastapi.websockets import WebSocketDisconnect

from backend.api import rcmsapi
from util.core.config import cfg, r
from util.core.realtime_keys import get_robot_map, normalize_map, project_tag
from util.net.rcs_udp_monitor import get_block_cells, get_block_cells_all

logger = logging.getLogger(__name__)

WEBSOCKET_CONNECTIONS_KEY = "websocket_connections"

redis_client = None
local_connections: dict[WebSocket, str] = {}


def ws_add_connection(ws: WebSocket) -> str:
    conn_id = str(uuid.uuid4())
    conn_data = {
        "id": conn_id,
        "connect_time": datetime.now().isoformat(),
        "client_host": ws.client.host if ws.client else "",
        "client_port": ws.client.port if ws.client else 0,
        "user_agent": ws.headers.get("user-agent", ""),
        # 前端随机生成的本机标识，用于在连接详情里认出“自己”
        "client_id": (ws.query_params.get("client", "") or "")[:64],
    }
    r.hset(WEBSOCKET_CONNECTIONS_KEY, conn_id, orjson.dumps(conn_data))
    r.expire(WEBSOCKET_CONNECTIONS_KEY, 60)
    local_connections[ws] = conn_id
    return conn_id


def ws_remove_connection(conn_id: str):
    r.hdel(WEBSOCKET_CONNECTIONS_KEY, conn_id)


def ws_get_connection_count() -> int:
    return r.hlen(WEBSOCKET_CONNECTIONS_KEY)


def ws_get_all_connections() -> dict:
    connections = r.hgetall(WEBSOCKET_CONNECTIONS_KEY)
    result = {}
    for conn_id, data in connections.items():
        conn_id_str = conn_id.decode("utf-8")
        try:
            data_dict = orjson.loads(data.decode("utf-8"))
            data_dict["connect_time"] = datetime.fromisoformat(
                data_dict["connect_time"]
            )
            result[conn_id_str] = data_dict
        except (orjson.JSONDecodeError, ValueError):
            continue
    return result


def ws_detail_gen():
    connections = ws_get_all_connections()
    ret = []
    for conn_id, data in connections.items():
        connect_time = data.get("connect_time", "")
        if isinstance(connect_time, datetime):
            connect_time = connect_time.strftime("%Y-%m-%d %H:%M:%S")
        ret.append(
            {
                "conn_id": conn_id[:8],
                "client_state": "CONNECTED",
                "host:port": f"{data.get('client_host', '')}:{data.get('client_port', '')}",
                "ua": data.get("user_agent", ""),
                "client_id": data.get("client_id", ""),
                "connect_time": connect_time,
            }
        )
    return ret


def ws_safe_remove(ws: WebSocket, conn_id: str):
    try:
        ws_remove_connection(conn_id)
    except Exception:
        pass


def ws_refresh_connection(conn_id: str):
    r.expire(WEBSOCKET_CONNECTIONS_KEY, 60)


def del_without_error(websocket):
    try:
        del local_connections[websocket]
    except Exception:
        pass


last_websocket_activity = datetime.now()

# 跟踪ZeroMQ进程是否已经因为超时而停止
zeromq_stopped_due_to_timeout = False


async def start_realtime_management_task():
    """启动实时数据进程管理定时任务（按 [realtime] source 配置）。"""
    global last_websocket_activity, zeromq_stopped_due_to_timeout
    timeout = cfg.get("zmq_auto_kill_timedelta")
    while True:
        try:
            await asyncio.sleep(10)

            idle_time = datetime.now() - last_websocket_activity
            has_active_websocket = ws_get_connection_count() > 0

            should_stop_due_to_idle = (
                idle_time > timedelta(minutes=timeout) and not has_active_websocket
            )

            try:
                # 该函数会同步解析 RCS UDP 监控地址（网络 IO），必须放到线程池，
                # 否则会阻塞事件循环，所有 HTTP / WebSocket 请求一起卡住。
                await asyncio.to_thread(
                    rcmsapi.check_and_manage_realtime_process,
                    has_active_websocket,
                    timeout=idle_time > timedelta(minutes=timeout),
                )
                if should_stop_due_to_idle:
                    if not zeromq_stopped_due_to_timeout:
                        print(
                            f"系统已空闲 {idle_time.total_seconds() / 60:.1f} 分钟且无活跃连接，停止实时数据进程"
                        )
                        zeromq_stopped_due_to_timeout = True
                else:
                    if zeromq_stopped_due_to_timeout:
                        zeromq_stopped_due_to_timeout = False
            except Exception as e:
                print(f"定时检查管理实时数据进程时出错: {e}")

        except Exception as e:
            print(f"实时数据管理任务出错: {e}")
            await asyncio.sleep(10)


# 兼容旧名称
start_zeromq_management_task = start_realtime_management_task


def _decode_optional_json(raw, default):
    """解析可选的 Redis JSON 值；缺失或损坏时返回默认值，不影响其他字段合并。"""
    if not raw:
        return default
    try:
        return orjson.loads(raw.decode("utf-8"))
    except (orjson.JSONDecodeError, UnicodeDecodeError):
        return default


# 位置/朝向/速度变化频繁，单独高频推送；任务、路径、封锁区等低频全量推送。
POSE_INTERVAL_SECONDS = 0.2
DETAIL_INTERVAL_SECONDS = 2.0


def _robot_pose(robot_id: str, status: dict) -> dict | None:
    """提取位置/朝向/速度；缺坐标时返回 None，交给全量消息处理。"""
    pos = status.get("position")
    if not isinstance(pos, dict):
        pos = {}
    try:
        x = float(pos.get("x", status.get("x")))
        y = float(pos.get("y", status.get("y")))
    except (TypeError, ValueError):
        return None
    try:
        h = float(pos.get("h", status.get("direction", 0)) or 0)
    except (TypeError, ValueError):
        h = 0.0
    try:
        speed = float(status.get("speed") or 0)
    except (TypeError, ValueError):
        speed = 0.0
    return {"id": robot_id, "x": x, "y": y, "h": h, "speed": speed}


async def _send_to_all(message: str) -> None:
    for ws in list(local_connections.keys()):
        try:
            await ws.send_text(message)
        except Exception:
            conn_id = local_connections.get(ws)
            if conn_id:
                ws_safe_remove(ws, conn_id)
            del_without_error(ws)


# 切换过地图的机器人：UDP 实时源只覆盖一张地图，改用 RCS API 定时刷新
MAP_SWITCH_REFRESH_SECONDS = 10.0
_map_switch_refreshed_at: dict[str, float] = {}


async def refresh_map_switched_robots(rdstag: str) -> None:
    """为切换过地图的机器人补充实时状态。

    单地图实时源不会上报新车所在地图的状态，用 RCS ``robot/query`` 定期
    刷新，保证页面上的地图归属、在线状态和位置不会停留在切换前的快照。
    其它实时源已覆盖该车时自动停用，并清理切换提示。
    """
    try:
        keys = await asyncio.to_thread(r.keys, f"{rdstag}:MAP_SWITCH:*")
    except Exception as exc:
        logger.warning("读取切换地图提示失败: %s", exc)
        return
    if not keys:
        return
    from backend.api.rcswebapi import _switch_status_record
    from util.net.rcs_udp_monitor import _write_robot_status

    now = time.monotonic()
    for key in keys:
        key_str = key.decode("utf-8") if isinstance(key, bytes) else str(key)
        robot_id = key_str.rsplit(":", 1)[-1]
        if now - _map_switch_refreshed_at.get(robot_id, 0.0) < MAP_SWITCH_REFRESH_SECONDS:
            continue
        _map_switch_refreshed_at[robot_id] = now
        try:
            map_code = await asyncio.to_thread(get_robot_map, robot_id, rdstag)
            raw = None
            if map_code:
                raw = await asyncio.to_thread(
                    r.hget, f"{rdstag}:{map_code}:ROBOT_STATUS", robot_id
                )
            else:
                for key in await asyncio.to_thread(
                    r.keys, f"{rdstag}:*:ROBOT_STATUS"
                ):
                    raw = await asyncio.to_thread(r.hget, key, robot_id)
                    if raw:
                        break
            if raw:
                current = orjson.loads(raw)
                fresh = time.time() - float(current.get("received_at") or 0) < 30
                if current.get("source") != "rcs_api" and fresh:
                    await asyncio.to_thread(r.delete, key_str)
                    continue
            record = await asyncio.to_thread(_switch_status_record, robot_id, "")
            if record:
                await asyncio.to_thread(_write_robot_status, rdstag, record)
        except Exception as exc:
            logger.warning("刷新切换地图机器人 %s 失败: %s", robot_id, exc)


async def broadcast_robot_status(rdstag: str | None = None):
    """广播机器人状态数据到所有连接的客户端。

    每 ``POSE_INTERVAL_SECONDS`` 只推送发生变化的 x/y/朝向/速度（ROBOT_POSE），
    每 ``DETAIL_INTERVAL_SECONDS`` 推送一次完整状态（ROBOT_STATUS，含任务、路径、
    封锁区）。差异推送显著减少带宽和前端整表刷新。

    Redis key 为 ``<项目 id>:<地图代码>:ROBOT_STATUS``；这里把所有地图合并成
    一份机器人快照推给前端（前端再按地图筛选），同一机器人只取 ROBOT_MAP
    指向的地图。
    """
    raw_cache: dict[str, bytes] = {}
    pose_cache: dict[str, tuple[float, float, float, float]] = {}
    detail_every = max(1, round(DETAIL_INTERVAL_SECONDS / POSE_INTERVAL_SECONDS))
    tick = 0
    while True:
        try:
            if not local_connections:
                raw_cache.clear()
                pose_cache.clear()
                tick = 0
                await asyncio.sleep(POSE_INTERVAL_SECONDS)
                continue

            tag = rdstag or project_tag()
            robot_status: dict[bytes, bytes] = {}
            robot_maps: dict[str, str] = {}
            robot_map_hash = r.hgetall(f"{tag}:ROBOT_MAP")
            for status_key in r.keys(f"{tag}:*:ROBOT_STATUS"):
                name = (
                    status_key.decode("utf-8", "ignore")
                    if isinstance(status_key, (bytes, bytearray))
                    else str(status_key)
                )
                parts = name.split(":")
                map_code = parts[1] if len(parts) >= 3 and parts[2] == "ROBOT_STATUS" else ""
                for robot_id, status_json in r.hgetall(status_key).items():
                    known_map = robot_map_hash.get(robot_id)
                    if isinstance(known_map, (bytes, bytearray)):
                        known_map = known_map.decode("utf-8", "ignore")
                    if known_map and str(known_map).strip().upper() != map_code:
                        continue
                    robot_status[robot_id] = status_json
                    robot_maps[robot_id.decode("utf-8")] = map_code

            # ---- 高频差异：位置 / 朝向 / 速度 ----
            pose_updates: list[dict] = []
            seen: set[str] = set()
            for robot_id, status_json in robot_status.items():
                robot_id_str = robot_id.decode("utf-8")
                seen.add(robot_id_str)
                if raw_cache.get(robot_id_str) == status_json:
                    continue
                raw_cache[robot_id_str] = status_json
                try:
                    status = orjson.loads(status_json)
                except (orjson.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(status, dict):
                    continue
                pose = _robot_pose(robot_id_str, status)
                if pose is None:
                    continue
                signature = (pose["x"], pose["y"], pose["h"], pose["speed"])
                if pose_cache.get(robot_id_str) == signature:
                    continue
                pose_cache[robot_id_str] = signature
                pose_updates.append(pose)

            for rid in list(pose_cache):
                if rid not in seen:
                    pose_cache.pop(rid, None)
            for rid in list(raw_cache):
                if rid not in seen:
                    raw_cache.pop(rid, None)

            if pose_updates:
                await _send_to_all(
                    orjson.dumps(
                        {
                            "type": "ROBOT_POSE",
                            "timestamp": time.time(),
                            "data": pose_updates,
                        }
                    ).decode("utf-8")
                )

            # ---- 低频全量：任务、路径、封锁区、连接详情 ----
            tick += 1
            if tick % detail_every == 0:
                await refresh_map_switched_robots(tag)
                robots = {}
                if robot_status:
                    robot_ids = [
                        robot_id.decode("utf-8") for robot_id in robot_status.keys()
                    ]
                    default_map = normalize_map(None)
                    task_info_keys = [
                        f"{tag}:{robot_maps.get(rid) or default_map}:TASK_INFO_REQ:{rid}"
                        for rid in robot_ids
                    ]
                    robot_path_keys = [
                        f"{tag}:{robot_maps.get(rid) or default_map}:ROBOT_PATH:{rid}"
                        for rid in robot_ids
                    ]
                    block_cell_keys = [
                        f"{tag}:{robot_maps.get(rid) or default_map}:TRP_BLOCK_CELL:{rid}"
                        for rid in robot_ids
                    ]

                    task_info_results = r.mget(task_info_keys)
                    robot_path_results = r.mget(robot_path_keys)
                    block_cell_results = r.mget(block_cell_keys)

                    for idx, (robot_id, status_json) in enumerate(robot_status.items()):
                        robot_id_str = robot_id.decode("utf-8")
                        try:
                            status = orjson.loads(status_json.decode("utf-8"))
                            robots[robot_id_str] = status
                            robots[robot_id_str].update(
                                {
                                    "taskinfo": _decode_optional_json(
                                        task_info_results[idx], {}
                                    ),
                                    "paths": _decode_optional_json(
                                        robot_path_results[idx], {}
                                    ),
                                    "block_cell": _decode_optional_json(
                                        block_cell_results[idx], {}
                                    ),
                                }
                            )
                        except (orjson.JSONDecodeError, UnicodeDecodeError):
                            continue

                # RCS 4.x 封锁区来自实时进程的 UDP 快照；同时监控多张地图时按地图分开发送
                block_cells = get_block_cells(tag)
                block_cells_by_map = get_block_cells_all(tag)

                # 告警：持续告警列表 + 摘要 + 配置（随全量快照一起推送）
                try:
                    from util.net.alarm_service import get_alarm_service

                    alarm_payload = get_alarm_service().realtime_payload()
                except Exception as exc:
                    logger.warning("读取告警快照失败: %s", exc)
                    alarm_payload = {
                        "alarms": [],
                        "summary": {"active_count": 0, "by_map": {}},
                        "config": {"alarm_tip": 1, "alarm_clear_time": 30},
                        "server_time": time.time(),
                    }

                # 充电桩 / 道路封锁锁格 / 发布流量 / 有效车数（UDP 实时源写入，
                # EXMQ 等数据源没有这些 key 时返回空对象，不影响已有字段）
                monitor_maps = {normalize_map(None)}
                monitor_maps.update(m for m in robot_maps.values() if m)
                chargers_by_map: dict = {}
                road_lock_cells_by_map: dict = {}
                throughput_by_map: dict = {}
                valid_robot_num_by_map: dict = {}
                for map_code in sorted(monitor_maps):
                    raw = r.get(f"{tag}:{map_code}:CHARGER_STATUS")
                    if raw:
                        data = _decode_optional_json(raw, None)
                        if isinstance(data, dict):
                            chargers_by_map[map_code] = data
                    raw = r.get(f"{tag}:{map_code}:TRP_BLOCK_CELL:-2")
                    if raw:
                        data = _decode_optional_json(raw, None)
                        if isinstance(data, dict):
                            road_lock_cells_by_map[map_code] = data
                    raw = r.get(f"{tag}:{map_code}:THROUGHPUT")
                    if raw:
                        data = _decode_optional_json(raw, None)
                        if isinstance(data, dict):
                            throughput_by_map[map_code] = data
                    raw = r.get(f"{tag}:{map_code}:VALID_ROBOT_NUM")
                    if raw:
                        data = _decode_optional_json(raw, None)
                        if isinstance(data, dict):
                            valid_robot_num_by_map[map_code] = data

                await _send_to_all(
                    orjson.dumps(
                        {
                            "type": "ROBOT_STATUS",
                            "timestamp": time.time(),
                            "data": robots,
                            "blockCells": block_cells,
                            "blockCellsByMap": block_cells_by_map,
                            "chargersByMap": chargers_by_map,
                            "roadLockCellsByMap": road_lock_cells_by_map,
                            "throughputByMap": throughput_by_map,
                            "validRobotNumByMap": valid_robot_num_by_map,
                            "alarms": alarm_payload.get("alarms", []),
                            "alarmSummary": alarm_payload.get("summary", {}),
                            "alarmConfig": alarm_payload.get("config", {}),
                            "serverTime": alarm_payload.get("server_time", time.time()),
                            "active_connections": ws_get_connection_count(),
                            "active_connections_detail": ws_detail_gen(),
                        }
                    ).decode("utf-8")
                )

            await asyncio.sleep(POSE_INTERVAL_SECONDS)

        except Exception as e:
            logger.fatal(f"广播机器人状态时出错: {e}")
            raise e


async def websocket_robot_status_endpoint(websocket: WebSocket, rdstag):
    """机器人状态WebSocket接口"""
    await websocket.accept()
    
    conn_id = ws_add_connection(websocket)
    global last_websocket_activity
    last_websocket_activity = datetime.now()
    global zeromq_stopped_due_to_timeout
    zeromq_stopped_due_to_timeout = False

    try:
        result = rcmsapi.check_and_manage_realtime_process(True)
        print(f"新的WebSocket连接，当前连接数: {ws_get_connection_count()}")
        print(f"实时数据进程状态: {result['message']}")
    except Exception as e:
        print(f"管理实时数据进程时出错: {e}")

    try:
        # robot_status = r.hgetall(f"{rdstag}:ROBOT_STATUS")
        # robots = {}
        # for robot_id, status_json in robot_status.items():
        #     robot_id_str = robot_id.decode("utf-8")
        #     try:
        #         status = orjson.loads(status_json.decode("utf-8"))
        #         robots[robot_id_str] = status
        #     except orjson.JSONDecodeError:
        #         continue

        # await websocket.send_text(
        #     orjson.dumps({"timestamp": time.time(), "data": robots}).decode("utf-8")
        # )

        while True:
            try:
                rsv = await asyncio.wait_for(websocket.receive_text(), timeout=20)
                if rsv == "heartbeat":
                    last_websocket_activity = datetime.now()
                    ws_refresh_connection(conn_id)
            except asyncio.TimeoutError:
                await websocket.send_text(
                    orjson.dumps({"type": "heartbeat"}).decode("utf-8")
                )
            except WebSocketDisconnect:
                logger.info(
                    f"WebSocket连接断开，当前连接数: {ws_get_connection_count()}"
                )
                ws_safe_remove(websocket, conn_id)
                if websocket in local_connections:
                    del_without_error(websocket)
                break
            except Exception as e:
                logger.error(f"接收WebSocket消息时出错: {e}")
                ws_safe_remove(websocket, conn_id)
                if websocket in local_connections:
                    del_without_error(websocket)
                break

    except Exception as e:
        print(f"WebSocket连接出错: {e}")
        ws_safe_remove(websocket, conn_id)
        if websocket in local_connections:
            del_without_error(websocket)
        print(f"WebSocket连接异常断开，当前连接数: {ws_get_connection_count()}")

        if ws_get_connection_count() > 0:
            last_websocket_activity = datetime.now()

        try:
            await websocket.close()
        except Exception:
            pass
