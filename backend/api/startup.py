import asyncio
import json
import logging
import threading

from fastapi import FastAPI

from backend.api.other import cleanup_expired_files
from backend.api.rcmsapi import rapi
from backend.api.websocket import broadcast_robot_status, start_realtime_management_task
from util.core.config import cfg
from util.net.gossip import get_local_info, get_node, stop_default

logger = logging.getLogger("gossip.state")

# 通知桥接：gossip 线程 -> asyncio WebSocket 广播
gossip_notification_queue: asyncio.Queue = asyncio.Queue(maxsize=200)

# 启动时创建的后台任务，停机时需要先取消，避免 shutdown_event 停掉 gossip 后
# 这些循环又调用 get_node() 把 gossip 重新拉起来。
_background_tasks: list[asyncio.Task] = []


def _track_task(task: asyncio.Task) -> asyncio.Task:
    _background_tasks.append(task)
    return task


def _on_gossip_notification(notif: dict):
    """由 gossip 接收线程调用，将通知入队到 asyncio 侧。"""
    try:
        gossip_notification_queue.put_nowait(
            {"type": "gossip_notification", "data": notif}
        )
    except asyncio.QueueFull:
        pass


def _on_bssid_map_changed(entries: list[dict]):
    """由 gossip 线程调用，将 BSSID 地图变更入队到 asyncio 侧。"""
    try:
        gossip_notification_queue.put_nowait(
            {"type": "bssid_map_update", "data": {"entries": entries}}
        )
    except asyncio.QueueFull:
        pass


async def _broadcast_gossip_notifications():
    """asyncio 后台任务：从队列读取消息并广播到所有 WebSocket 客户端。"""
    from backend.api.gossip import gossip_manager
    while True:
        try:
            msg = await gossip_notification_queue.get()
            payload = json.dumps(msg)
            await gossip_manager.broadcast_to_all(payload)
        except asyncio.CancelledError:
            break
        except Exception:
            pass


async def _broadcast_gossip_state():
    """asyncio 后台任务：每 3 秒推送节点列表和本机信息。"""
    from backend.api.gossip import gossip_manager
    while True:
        try:
            await asyncio.sleep(3)
            node = get_node()
            # 本机信息（含客户端列表）
            local = get_local_info(node._hostname, node._node_id)
            with node._clients_lock:
                local["extra"]["clients"] = list(node._connected_clients)
            await gossip_manager.broadcast_to_all(json.dumps({
                "type": "local_info_update",
                "data": local,
            }))
            # BSSID 位置映射
            await gossip_manager.broadcast_to_all(json.dumps({
                "type": "bssid_map_update",
                "data": {"entries": node.get_bssid_map()},
            }))
            # 在线节点
            peers_data = [
                {
                    "node_id": p.node_id,
                    "hostname": p.hostname,
                    "ip": p.ip,
                    "ssid": p.ssid,
                    "bssid": p.bssid,
                    "rx_rate": p.rx_rate,
                    "tx_rate": p.tx_rate,
                    "signal": p.signal,
                    "rssi": p.rssi,
                    "web_port": p.web_port,
                    "version": p.version,
                    "build_time": p.build_time,
                    "git_hash": p.git_hash,
                    "age": round(p.age, 1),
                    "extra": p.extra,
                }
                for p in node.peers
            ]
            await gossip_manager.broadcast_to_all(json.dumps({
                "type": "peer_list_update",
                "data": {"peers": peers_data},
            }))
        except asyncio.CancelledError:
            break
        except Exception:
            pass


async def _trim_idle_log_memory():
    """日志分析空闲后清空解析缓存并归还内存，避免解析过的大日志一直占着。"""
    from util.core import sysmon

    while True:
        try:
            await asyncio.sleep(10)
            if await asyncio.to_thread(sysmon.maybe_release_idle_log_memory):
                logger.info("日志分析已空闲，已清理解析缓存并归还内存")
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("清理日志分析缓存失败: %s", exc)


def _cleanup_legacy_realtime():
    """升级到项目 id 前缀后，停掉旧版本按 RCS 地址记录的实时进程并清快照。"""
    try:
        import socket

        from util.core.config import r
        from util.core.process import pid_is_running, terminate_pid
        from util.core.realtime_keys import clear_project_realtime, project_tag

        host = str(cfg.get("rcms.host") or "").strip()
        if "://" not in host:
            return
        legacy = host.split("://", 1)[1].split("/", 1)[0].replace(":", "-")
        if not legacy or legacy == project_tag():
            return
        info_key = f"{legacy}:program_info"
        raw = r.get(info_key)
        if raw:
            info = json.loads(raw)
            pid = info.get("pid")
            hostname = info.get("hostname")
            if pid and pid_is_running(pid) and (
                not hostname or hostname == socket.gethostname()
            ):
                terminate_pid(pid)
                logger.info("已停止旧版实时数据进程 PID=%s（迁移到项目 id 前缀）", pid)
            r.delete(info_key)
        clear_project_realtime(legacy)
    except Exception:
        logger.exception("清理旧版实时数据前缀失败")


# 应用启动时的事件处理
def setup_startup_event(app: FastAPI):
    """设置应用启动事件"""
    @app.on_event("startup")
    async def startup_event():
        """应用启动时的事件处理"""
        # Clean up expired files on startup
        cleanup_expired_files()

        # 项目级配置：首次启用时把当前 config.toml 迁移为默认项目（名称为
        # 默认项目），并注册保存钩子，之后任何配置保存都会同步到当前项目文件。
        try:
            from util.core.projects import ensure_projects

            index = ensure_projects()
            logging.getLogger("agvmon.startup").info(
                "项目配置已就绪：当前项目 id=%s，共 %d 个项目",
                index.get("current_id"),
                len(index.get("projects") or []),
            )
        except Exception:
            logging.getLogger("agvmon.startup").exception("项目配置初始化失败，按单一 config.toml 运行")

        # 老安装的 config.toml 里没有新增的 [ai] 段，设置页会整个看不到「AI 助手」分区；
        # 这里按默认值补齐（只补缺，不覆盖用户已写的值）。
        try:
            from util.ai.settings import ensure_ai_section

            if ensure_ai_section():
                logging.getLogger("agvmon.startup").info("已为 config.toml 补全 [ai] 默认配置")
        except Exception:
            logging.getLogger("agvmon.startup").exception("补全 [ai] 配置失败，AI 助手仍按内置默认值工作")

        # 老安装补全 [agv_control] 段，设置页才能看到分组并修改默认控制账号
        try:
            from util.net.agv_control import ensure_agv_control_section

            if ensure_agv_control_section():
                logging.getLogger("agvmon.startup").info("已为 config.toml 补全 [agv_control] 默认配置")
        except Exception:
            logging.getLogger("agvmon.startup").exception("补全 [agv_control] 配置失败，AGV 控制仍按内置默认值工作")

        # 旧版本实时数据按 RCS 地址做前缀；升级后停掉旧进程并清掉旧快照，
        # 避免新前缀下又起一个进程、MQTT/UDP 双份写入。
        _cleanup_legacy_realtime()

        # 封锁区缓存旧版本放在 data/，启动时迁到 cache/。
        try:
            from util.net.rcs_udp_monitor import migrate_block_cell_cache

            migrate_block_cell_cache()
        except Exception:
            logging.getLogger("agvmon.startup").exception("迁移封锁区缓存失败")

        try:
            from util.core.sysmon import ensure_log_cache_setting

            if ensure_log_cache_setting():
                logging.getLogger("agvmon.startup").info("已补充日志缓存回收配置 log_cache_idle_seconds")
        except Exception:
            logging.getLogger("agvmon.startup").exception("补充日志缓存回收配置失败，仍使用内置默认 180 秒")

        # 启动广播任务（每次循环按当前项目 id 读取，切换项目后无需重启也能用新前缀）
        _background_tasks.clear()
        task = _track_task(asyncio.create_task(broadcast_robot_status()))
        task.set_name("broadcast_robot_status")
        # 告警聚合服务不随 Web 进程常驻，跟随 EXMQ 等实时数据进程启停
        # （见 rcmsapi.ensure_realtime_started / ensure_realtime_stopped）
        # t/ask.result
        # 启动实时数据进程管理任务（ZeroMQ / EXMQ 由 [realtime] source 决定）
        # print(f"cfg.get('zmq_auto'): {cfg.get('zmq_auto')}")``
        if cfg.get("zmq_auto"):
            _track_task(asyncio.create_task(start_realtime_management_task()))
        try:
            from backend.api.rcmsapi import sync_alarm_service

            sync_alarm_service()
        except Exception:
            logging.getLogger(__name__).exception("同步告警聚合服务状态失败")
        # 只刷新轻量缓存；完整拓扑地图按需加载，避免重复解析大 JSON
        rapi.build_from_cache(include_map=False)

        # 封锁区由前端「刷新封锁区」按钮触发一次 UDP 采样（source=exmq），
        # 或由 source=udp 的常驻进程持续接收；这里不再定时采样或常驻监听。

        # 启动 gossip 节点（独立线程）
        threading.Thread(
            target=lambda: get_node(),
            daemon=True,
            name="gossip-main",
        ).start()

        # 注册通知回调和广播任务
        def _wire_gossip():
            import time as _time
            _time.sleep(0.5)  # 等待 gossip 线程启动
            node = get_node()
            node.on_notification = _on_gossip_notification
            node.on_bssid_map_changed = _on_bssid_map_changed

        threading.Thread(target=_wire_gossip, daemon=True, name="gossip-wire").start()

        notif_task = _track_task(asyncio.create_task(_broadcast_gossip_notifications()))
        notif_task.set_name("gossip-notification-broadcast")

        state_task = _track_task(asyncio.create_task(_broadcast_gossip_state()))
        state_task.set_name("gossip-state-broadcast")

        trim_task = _track_task(asyncio.create_task(_trim_idle_log_memory()))
        trim_task.set_name("idle-log-memory-trim")

    @app.on_event("shutdown")
    async def shutdown_event():
        # 先取消后台循环，再停 gossip；否则循环里的 get_node() 会在
        # stop_default() 之后把 gossip 单例重新启动。
        tasks = [t for t in _background_tasks if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        _background_tasks.clear()

        stop_default()
        # 关闭所有 TCP 客户端会话（管理 → TCP 客户端）
        try:
            from util.net.tcp_client import tcp_clients

            await tcp_clients.close_all()
        except Exception:
            pass
