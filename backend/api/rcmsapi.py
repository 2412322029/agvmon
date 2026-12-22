import asyncio
import logging
import multiprocessing
import socket
from typing import Any, Dict

import orjson
from fastapi import APIRouter, Body, Request
from pydantic import BaseModel, Field

# from backend.api.rcswebapi import refresh_rcs_api
from util.core.access import can_manage
from util.core.config import cfg, r
from util.core.process import pid_is_running, terminate_pid

# 导入异常日志数据库
from .exception_log import ExceptionLogDB

# 配置multiprocessing使用spawn方式启动子进程，使子进程独立于父进程
try:
    multiprocessing.set_start_method("spawn")
except RuntimeError:
    pass  # 如果已经设置过则跳过

from util.net.rcms_api import RcmsApi

logger = logging.getLogger(__name__)

# 创建RcmsApi实例
rapi = RcmsApi()
# 启动时只加载轻量缓存；完整拓扑地图由 /sharemapdata 等接口按需读取，
# 避免 12MB 的 sharemapdata_dict.json 常驻内存（解析后可达数十 MB）。
rapi.build_from_cache(include_map=False)

# 工具函数：获取Redis实例和rdstag
def get_redis_and_rdstag():
    """实时数据 Redis 第一层前缀：当前项目 id。"""
    from util.core.realtime_keys import project_tag

    return project_tag()


# 实时状态数据源：zeromq（RCS 机器人消息端口）/ exmq（RCS EXMQ MQTT）/
# udp（RCS 监控 UDP RCS$ 流，无需 MQTT 账号）
REALTIME_SOURCES = ("zeromq", "exmq", "udp")
DEFAULT_REALTIME_SOURCE = "zeromq"
SOURCE_LABELS = {
    "zeromq": "ZeroMQ",
    "exmq": "EXMQ",
    "udp": "UDP 监控流",
}


def source_label(source: str | None) -> str:
    return SOURCE_LABELS.get(source or "", source or DEFAULT_REALTIME_SOURCE)


def get_configured_realtime_source() -> str:
    """读取 [realtime] source。

    空值才回退默认值；未知值原样返回，由启动流程明确报错，避免把拼错的
    数据源静默降级成 ZeroMQ 去连错误的端口。
    """
    source = str(cfg.get("realtime.source") or "").strip().lower()
    return source or DEFAULT_REALTIME_SOURCE


# 工具函数：检查进程是否存在
def is_process_running(pid):
    """检查进程是否正在运行（Windows 不能使用 os.kill(pid, 0)）。"""
    return pid_is_running(pid)


# 全局变量用于跟踪实时更新进程状态
current_realtime_process = None
current_realtime_source = None
# 兼容旧变量名
zeromq_process_started = False
current_zeromq_process = None


def _sync_legacy_globals():
    global zeromq_process_started, current_zeromq_process
    running = bool(
        current_realtime_process and current_realtime_process.is_alive()
    )
    zeromq_process_started = running
    current_zeromq_process = current_realtime_process


def sync_alarm_service(running: bool | None = None) -> None:
    """告警聚合服务跟随实时数据进程（EXMQ 等）一起启停。"""
    try:
        if running is None:
            running, _, _, _, _ = check_and_clean_zombie_process()
        from util.net.alarm_service import get_alarm_service

        service = get_alarm_service()
        if running:
            service.ensure_started()
        else:
            service.stop()
    except Exception as exc:
        print(f"同步告警服务状态失败: {exc}")


# 全局函数，用于在子进程中启动Map_info_update（ZeroMQ 数据源）
def start_map_update_process():
    # ZeroMQ 实时进程不在地图页使用，延迟导入避免 Web 主进程常驻 zmq
    from util.net.zeromq import Map_info_update
    from util.net.rcms_api import RcmsApi

    fresh_rapi = RcmsApi()
    fresh_rapi.build_from_cache(include_map=False)
    Map_info_update(fresh_rapi, show_count=False)


# 工具函数：获取程序信息
def get_program_info():
    """从Redis获取程序信息"""
    rdstag = get_redis_and_rdstag()
    program_info_key = f"{rdstag}:program_info"
    existing_info = r.get(program_info_key)

    if existing_info:
        try:
            info_data = orjson.loads(existing_info)
            existing_pid = info_data.get("pid")
            return r, program_info_key, info_data, existing_pid
        except orjson.JSONDecodeError:
            # 格式错误的信息应被删除
            r.delete(program_info_key)
            return r, program_info_key, None, None

    return r, program_info_key, None, None


# 工具函数：检查并清理僵尸进程信息
def check_and_clean_zombie_process():
    """检查并清理僵尸进程信息，返回进程是否正在运行"""
    r, program_info_key, info_data, existing_pid = get_program_info()

    if info_data and existing_pid:
        if is_process_running(existing_pid):
            return True, info_data, existing_pid, r, program_info_key
        else:
            # 进程不存在，僵尸进程信息已被清理
            r.delete(program_info_key)
            return False, None, None, r, program_info_key

    return False, None, None, r, program_info_key


def _validate_source_config(source: str) -> str | None:
    """启动前校验数据源配置，返回错误文本或 None。"""
    if source == "udp":
        from util.net.rcs_udp_monitor import get_configured_targets

        if not get_configured_targets(force_refresh=True):
            return "无法解析 UDP 监控地址（请确认 RCS「服务器」页有对应地图的实例，或填写 rcms.monitor_udp_host）"
        return None
    if source != "exmq":
        return None
    host = str(cfg.get("EXMQ.host") or "").strip()
    if not host:
        return "EXMQ host 未配置"
    try:
        port = int(cfg.get("EXMQ.port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not (0 < port < 65536):
        return f"EXMQ port 非法: {cfg.get('EXMQ.port')!r}"
    if not str(cfg.get("EXMQ.topic") or "").strip():
        return "EXMQ topic 未配置"
    return None


def _spawn_realtime_process(target: str) -> dict:
    """按数据源启动子进程，返回统一的结果结构。"""
    global current_realtime_process, current_realtime_source

    if target == "exmq":
        # 直接以 EXMQ 订阅循环为目标，避免子进程构建 RCMS 缓存
        from util.net.exmq import Exmq_info_update

        process = multiprocessing.Process(
            target=Exmq_info_update,
            kwargs={"show_count": False},
            daemon=True,
        )
    elif target == "udp":
        # 常驻接收 RCS$ 监控流，同样不需要构建 RCMS 缓存
        from util.net.rcs_udp_monitor import Udp_info_update

        process = multiprocessing.Process(
            target=Udp_info_update,
            kwargs={"show_count": False},
            daemon=True,
        )
    else:
        process = multiprocessing.Process(
            target=start_map_update_process,
            args=(),
            daemon=True,
        )

    process.start()
    current_realtime_process = process
    current_realtime_source = target
    _sync_legacy_globals()
    sync_alarm_service(True)
    return {
        "message": f"{source_label(target)} 实时更新进程已启动",
        "pid": process.pid,
        "source": target,
        "success": True,
    }


def ensure_realtime_started(source: str | None = None) -> dict:
    """确保指定数据源的实时更新进程已启动；切换数据源时先停旧进程。"""
    global current_realtime_process, current_realtime_source

    target = str(source or get_configured_realtime_source()).strip().lower()
    if target not in REALTIME_SOURCES:
        return {
            "message": (
                f"错误: 不支持的实时数据源 {target}"
                f"（可选：{' / '.join(REALTIME_SOURCES)}）"
            ),
            "pid": None,
            "source": target,
            "success": False,
        }

    # 1) 本进程启动的子进程仍在运行
    if current_realtime_process and current_realtime_process.is_alive():
        if current_realtime_source == target:
            sync_alarm_service(True)
            return {
                "message": f"{source_label(target)} 实时更新进程已存在",
                "pid": current_realtime_process.pid,
                "source": target,
                "success": True,
            }
        old_label = source_label(current_realtime_source)
        ensure_realtime_stopped()
        started = _spawn_realtime_process(target)
        started["message"] = f"已停止 {old_label} 进程；{started['message']}"
        return started

    current_realtime_process = None
    current_realtime_source = None

    # 2) Redis 中记录了运行中的进程（可能是手动 CLI 启动）
    running, info, pid, _, program_info_key = check_and_clean_zombie_process()
    if running:
        running_source = (info or {}).get("source", DEFAULT_REALTIME_SOURCE)
        if running_source == target:
            sync_alarm_service(True)
            return {
                "message": f"{source_label(target)} 实时更新进程已存在",
                "pid": pid,
                "source": target,
                "success": True,
            }
        host = (info or {}).get("hostname")
        if host and host != socket.gethostname():
            sync_alarm_service(True)
            return {
                "message": (
                    f"错误: 运行中的 {source_label(running_source)} 进程位于其他主机"
                    f"（{host}），请手动停止"
                ),
                "pid": pid,
                "source": running_source,
                "success": False,
            }
        terminate_pid(pid)
        r.delete(program_info_key)
        print(
            f"已停止运行中的 {source_label(running_source)} 进程（PID={pid}），"
            f"切换为 {source_label(target)}"
        )

    # 3) 校验目标数据源配置
    error = _validate_source_config(target)
    if error:
        return {
            "message": f"错误: {error}",
            "pid": None,
            "source": target,
            "success": False,
        }

    return _spawn_realtime_process(target)


def _terminate_tracked_process():
    """终止本进程记录的子进程并清空引用。"""
    global current_realtime_process, current_realtime_source

    proc = current_realtime_process
    if proc and proc.is_alive():
        try:
            proc.terminate()
            proc.join(timeout=5)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=2)
        except Exception as e:
            print(f"终止实时更新进程时出错: {e}")

    current_realtime_process = None
    current_realtime_source = None
    _sync_legacy_globals()


def ensure_realtime_stopped() -> dict:
    """停止当前实时更新进程（不区分数据源）。"""
    global current_realtime_process, current_realtime_source

    stopped_pid = None
    if current_realtime_process and current_realtime_process.is_alive():
        stopped_pid = current_realtime_process.pid
    _terminate_tracked_process()

    # 兜底：Redis 中记录的进程可能是 CLI 手动启动或本进程引用丢失
    rdstag = get_redis_and_rdstag()
    program_info_key = f"{rdstag}:program_info"
    running, info, pid, _, _ = check_and_clean_zombie_process()
    remote_host = None
    if running and pid:
        host = (info or {}).get("hostname")
        if not host or host == socket.gethostname():
            terminate_pid(pid)
            stopped_pid = stopped_pid or pid
        else:
            remote_host = host
            print(f"跳过其他主机的进程（{host}, PID={pid}）")

    current_realtime_process = None
    current_realtime_source = None
    _sync_legacy_globals()

    if remote_host:
        return {
            "message": f"运行中的实时更新进程位于其他主机（{remote_host}），未停止",
            "pid": pid,
            "source": (info or {}).get("source"),
            "success": False,
        }

    r.delete(program_info_key)
    sync_alarm_service(False)

    if stopped_pid:
        print(f"实时更新进程已停止（PID={stopped_pid}）")
        return {
            "message": f"实时更新进程已停止（PID={stopped_pid}）",
            "pid": stopped_pid,
            "source": None,
            "success": True,
        }
    return {
        "message": "未找到正在运行的实时更新进程，已停止",
        "pid": None,
        "source": None,
        "success": True,
    }


# 兼容旧接口：按配置的数据源启动/停止
def ensure_zeromq_started():
    return ensure_realtime_started()


def ensure_zeromq_stopped():
    return ensure_realtime_stopped()


def check_and_manage_realtime_process(has_active_websocket=False, timeout=False):
    """检查并管理实时更新进程状态（按配置的数据源）。"""
    running, info, _, _, _ = check_and_clean_zombie_process()
    configured = get_configured_realtime_source()

    if configured not in REALTIME_SOURCES:
        return {
            "message": (
                f"错误: 不支持的实时数据源 {configured}"
                f"（可选：{' / '.join(REALTIME_SOURCES)}）"
            ),
            "source": configured,
        }

    if has_active_websocket:
        if running:
            running_source = (info or {}).get("source", DEFAULT_REALTIME_SOURCE)
            if running_source == configured:
                sync_alarm_service(True)
                return {
                    "message": f"{source_label(configured)} 实时更新进程已在运行",
                    "source": running_source,
                }
            if cfg.get("zmq_auto"):
                print(
                    f"检测到数据源配置变更（{running_source} -> {configured}），"
                    "切换实时更新进程"
                )
                return ensure_realtime_started()
            sync_alarm_service(True)
            return {
                "message": (
                    f"运行中的数据源 {source_label(running_source)} 与配置 "
                    f"{source_label(configured)} 不一致，且自动启停已禁用"
                ),
                "source": running_source,
            }
        if cfg.get("zmq_auto"):
            print(
                f"检测到活跃的WebSocket连接，启动 {source_label(configured)} 实时更新进程"
            )
            return ensure_realtime_started()
        sync_alarm_service(False)
        return {"message": "实时自动启停管理已禁用"}

    # 如果没有WebSocket连接，空闲超时后停止进程
    if running and timeout:
        return ensure_realtime_stopped()
    sync_alarm_service(bool(running))

    return {"message": "实时更新进程状态正常"}


# 兼容旧接口
def check_and_manage_zeromq_process(has_active_websocket=False, timeout=False):
    return check_and_manage_realtime_process(has_active_websocket, timeout)


rcms_router = APIRouter(
    prefix="/rcms",
    tags=["rcms"],
)


@rcms_router.delete("/remove_agv_status")
def remove_agv_status(robot_id: str):
    """删除AGV的过期状态redis记录"""
    if not robot_id:
        return {"message": "AGV ID不能为空", "success": False}
    from util.core.realtime_keys import clear_robot_map, get_robot_map

    rdstag = get_redis_and_rdstag()
    map_code = get_robot_map(robot_id, rdstag)
    num_deleted = 0
    if map_code:
        num_deleted += r.hdel(f"{rdstag}:{map_code}:ROBOT_STATUS", robot_id)
        for data_type in ("ROBOT_PATH", "TASK_INFO_REQ", "TRP_BLOCK_CELL"):
            r.delete(f"{rdstag}:{map_code}:{data_type}:{robot_id}")
    else:
        for key in r.keys(f"{rdstag}:*:ROBOT_STATUS"):
            num_deleted += r.hdel(key, robot_id)
    clear_robot_map(robot_id, rdstag)
    return {"message": f"AGV状态已删除，共删除 {num_deleted} 条记录", "success": True}


@rcms_router.get("/get_agv_path")
def get_agv_path(robot_id: str):
    """获取指定AGV的路径"""
    if not robot_id:
        return {"message": "AGV ID不能为空", "success": False}
    from util.core.realtime_keys import get_robot_map

    rdstag = get_redis_and_rdstag()
    path = None
    map_code = get_robot_map(robot_id, rdstag)
    if map_code:
        path = r.get(f"{rdstag}:{map_code}:ROBOT_PATH:{robot_id}")
    if not path:
        for key in r.keys(f"{rdstag}:*:ROBOT_PATH:{robot_id}"):
            path = r.get(key)
            if path:
                break
    if not path:
        return {"message": "AGV路径不存在", "success": False}
    return {"path": orjson.loads(path), "success": True, "message": "AGV路径获取成功"}


@rcms_router.get("/get_valid_robot_num")
def get_valid_robot_num():
    """获取有效AGV数量（按地图汇总）"""
    try:
        total = 0
        found = False
        for key in r.keys(f"{get_redis_and_rdstag()}:*:VALID_ROBOT_NUM"):
            raw = r.get(key)
            if not raw:
                continue
            found = True
            data = orjson.loads(raw)
            total += int(data["ValidRobots"]["@Count"])
        if not found:
            return {"message": "AGV有效数量不存在", "success": False}
    except Exception as e:
        return {"message": "AGV有效数量获取失败", "errors": [str(e)], "success": False}
    return {
        "valid_robot_num": total,
        "success": True,
        "message": "AGV有效数量获取成功",
    }


@rcms_router.get("/get_charge_info")
def get_charge_info_api():
    """获取AGV充电信息"""
    try:
        data = r.get(get_redis_and_rdstag() + ":CHARGE_INFO")
        if not data:
            return {"message": "AGV充电信息不存在", "success": False}
        data = orjson.loads(data)
    except Exception as e:
        return {"message": "AGV充电信息获取失败", "errors": [str(e)], "success": False}
    return {
        "data": data,
        "success": True,
    }

@rcms_router.get("/get_block_cell_info")
def get_block_cell_info_api():
    """获取封锁区域信息（最近一次手动刷新/实时快照，Redis 为空时回退磁盘缓存）"""
    try:
        from util.net.rcs_udp_monitor import get_block_cells, get_block_cells_all

        by_map = get_block_cells_all()
        data = get_block_cells()
        if not data:
            data = next(iter(by_map.values()), {})
        if not data:
            return {"message": "封锁区域信息不存在", "success": False}
        return {
            "data": data,
            "byMap": by_map,
            "success": True,
        }
    except Exception as e:
        return {"message": "封锁区域信息获取失败", "errors": [str(e)], "success": False}


@rcms_router.post("/refresh_block_cell")
async def refresh_block_cell_api():
    """手动刷新封锁区：立即通过 RCS 监控 UDP 采样一次并写入缓存。"""
    try:
        from util.net.rcs_udp_monitor import refresh_block_cells

        result = await asyncio.to_thread(refresh_block_cells)
    except Exception as e:
        return {"message": str(e), "success": False, "data": {}}
    return {
        "message": result.get("message", ""),
        "success": bool(result.get("success")),
        "data": result.get("data") or {},
        "sampled": result.get("sampled", 0),
    }
@rcms_router.get("/find_remove_agv")
def find_remove_agv_api():
    """查找排除AGV列表以及原因"""
    try:
        if not rapi.maplist:
            rapi.find_map_list_by_rcs_code("")
        map_code = (rapi.maplist or [{}])[0].get("code", "")
        retmsg = rapi.find_remove_agv(map_code)
    except Exception as e:
        return {"message": str(e), "errors": [str(e)], "success": False}
    return {"message": "排除AGV列表获取成功", "data": retmsg, "success": True}

@rcms_router.get("/build_from_cache")
def build_rcms_from_cache_api():
    try:
        retmsg = rapi.build_from_cache()
        # 完整拓扑 JSON 已验证可读；Web 进程只需要轻量结构，避免常驻数十 MB
        rapi.sharemapdata_dict = {}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}
    if retmsg:
        return {"message": "error", "errors": retmsg}
    else:
        return {"message": "RCMS cache built successfully"}


@rcms_router.get("/build_from_raw")
def build_rcms_from_raw_api():
    try:
        rapi.build_from_raw()
        # 缓存已写入磁盘，Web 进程不再保留完整拓扑 JSON
        rapi.sharemapdata_dict = {}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}
    retmsg = []
    for i in [
        rapi.rcsdata,
        rapi.maplist,
        rapi.devicelist,
        rapi.displaytype,
        rapi.alarmtype,
    ]:
        if not i:
            retmsg.append(f"数据为空: {i}")
    if retmsg:
        return {"message": "error", "errors": retmsg}
    else:
        return {"message": "RCMS raw data built successfully"}


@rcms_router.get("/genmap")
def genmap_api():
    """生成地图图片（PNG + SVG，仅 3.x XML 地图支持）"""
    try:
        rapi.load_map_from_cache(load_dict=False)
        if not isinstance(rapi.sharemapdata, str):
            return {
                "message": "RCS 4.x 地图为拓扑 JSON，暂不支持生成 3.x 风格地图图片",
                "success": False,
            }
        rapi.genmapimage()
        return {"message": "success"}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.post("/saveport")
async def saveport_api():
    """保存 bufferPort / machinePort 到缓存"""
    from util.net.rcs_web_api import RcsWebApi

    try:
        async with RcsWebApi() as rcs_api:
            await rcs_api.saveallport()
        return {"message": "success"}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.post("/transport")
def transport_api():
    """从缓存 bufferPort / machinePort 生成 cmsindexmap"""
    from util.net.rcs_web_api import RcsWebApi

    try:
        RcsWebApi().transport()
        return {"message": "success"}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


# 获取共享地图数据
@rcms_router.get("/sharemapdata")
def get_sharemapdata_api():
    if not rapi.sharemapdata:
        # 离线时优先使用本地缓存，避免每次都等 RCS 连接超时
        rapi.load_map_from_cache(load_dict=False)
    if not rapi.sharemapdata:
        try:
            if not rapi.maplist:
                rapi.find_map_list_by_rcs_code("")
            map_code = cfg.get("rcms.map_code") or (
                (rapi.maplist or [{}])[0].get("code", "")
            )
            if map_code:
                # 只保留页面需要的轻量结构，不缓存完整拓扑 JSON
                rapi.get_share_map_data_info(map_code, keep_dict=False)
        except Exception as e:
            return {"message": str(e), "success": False}
    if isinstance(rapi.sharemapdata, str):
        from util.codec.xml2json import safe_lxml_parse

        return safe_lxml_parse(xml_string=rapi.sharemapdata)
    return rapi.sharemapdata


@rcms_router.get("/maplist")
def get_maplist_api():
    if not rapi.maplist:
        try:
            rapi.find_map_list_by_rcs_code("")
        except Exception as e:
            return {"message": str(e), "success": False}
    return rapi.maplist


@rcms_router.post("/start_realtime_map_update")
def start_realtime_map_update(source: str | None = None):
    """启动实时数据进程（默认按 [realtime] source 配置）。"""
    return ensure_realtime_started(source)


@rcms_router.post("/stop_realtime_map_update")
def stop_realtime_map_update():
    """停止实时数据进程（ZeroMQ / EXMQ 均可）。"""
    return ensure_realtime_stopped()


@rcms_router.post("/start_zeromq_map_update")
def start_zeromq_map_update(map_index: int = 0, interval: float = 0.01):
    """兼容旧接口：启动配置中指定的实时数据进程"""
    return ensure_realtime_started()


@rcms_router.post("/stop_zeromq_map_update")
def stop_zeromq_map_update(map_index: int = 0):
    """兼容旧接口：停止实时数据进程"""
    return ensure_realtime_stopped()


@rcms_router.get("/realtime_program_info")
def get_realtime_program_info():
    """获取实时数据进程信息"""
    _, info_data, _, _, _ = check_and_clean_zombie_process()
    configured_source = get_configured_realtime_source()
    running_source = (info_data or {}).get("source") if info_data else None
    base = {
        "configured_source": configured_source,
        "running_source": running_source,
        "sources": list(REALTIME_SOURCES),
        "zmq_auto": cfg.get("zmq_auto"),
        "zmq_auto_kill_timedelta": cfg.get("zmq_auto_kill_timedelta"),
    }
    # 同时监控的各张地图及其 RCS UDP 监控地址（按地图从服务器管理页解析）。
    # 只读缓存、后台刷新：RCS 不可达时不能把状态接口拖住十几秒。
    targets: dict[str, tuple[str, int]] = {}
    try:
        from util.net.rcs_udp_monitor import get_configured_targets

        targets = get_configured_targets(block=False)
    except Exception as e:
        base["udp_target_error"] = str(e)
    if not targets and info_data:
        # 自动解析暂不可用时，用运行中的实时进程写下的地址兜底
        extra = info_data.get("extra") or {}
        for item in extra.get("targets") or []:
            if not isinstance(item, dict):
                continue
            host = str(item.get("host") or "").strip()
            try:
                port = int(item.get("port") or 0)
            except (TypeError, ValueError):
                continue
            if host and 0 < port < 65536:
                targets[str(item.get("map_code") or "")] = (host, port)
    base["udp_targets"] = [
        {"map_code": code, "host": address[0], "port": address[1]}
        for code, address in sorted(targets.items())
    ]
    base["monitor_maps"] = [code for code in sorted(targets) if code]

    if info_data:
        return {"message": "程序信息获取成功", "info": info_data, **base}
    return {"message": "未找到程序信息", "info": None, **base}


@rcms_router.get("/zeromq_program_info")
def get_zeromq_program_info():
    """兼容旧接口：获取实时数据进程信息"""
    return get_realtime_program_info()


# 创建异常日志数据库实例
exception_db = ExceptionLogDB()


# Pydantic模型定义
class ExceptionLogCreate(BaseModel):
    agv_id: str = Field(..., description="小车ID")
    problem_description: str = Field(..., description="问题描述")
    agv_status: str = Field(None, description="小车状态")
    remarks: str = Field(None, description="备注")


class ExceptionLogUpdate(BaseModel):
    agv_id: str = Field(None, description="小车ID")
    problem_description: str = Field(None, description="问题描述")
    agv_status: str = Field(None, description="小车状态")
    remarks: str = Field(None, description="备注")


class ExceptionLogQuery(BaseModel):
    id: int = Field(None, description="日志ID")
    agv_id: str = Field(None, description="小车ID")
    keyword: str = Field(None, description="关键词搜索")
    start_date: str = Field(None, description="开始日期")
    end_date: str = Field(None, description="结束日期")
    agv_status: str = Field(None, description="小车状态")
    page: int = Field(None, description="页码")
    page_size: int = Field(None, description="每页大小")


# 异常日志相关API接口
@rcms_router.get("/exception_logs/{log_id}")
def get_exception_log(log_id: int):
    """根据ID获取单条异常日志"""
    try:
        log = exception_db.get_exception_log(log_id)
        if log:
            return {"message": "success", "data": log}
        else:
            return {"message": "error", "errors": ["Log not found"]}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.post("/add_exception_logs")
def add_exception_log(log_data: ExceptionLogCreate):
    """添加异常日志"""
    try:
        # 确保必需字段非空
        agv_id = log_data.agv_id if log_data.agv_id else ""
        problem_description = (
            log_data.problem_description
            if log_data.problem_description
            else "无问题描述"
        )

        log_id = exception_db.add_exception_log(
            agv_id, problem_description, log_data.agv_status, log_data.remarks
        )
        return {"message": "success", "data": {"id": log_id}}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.put("/exception_logs/{log_id}")
def update_exception_log(log_id: int, log_data: ExceptionLogUpdate):
    """更新异常日志"""
    try:
        success = exception_db.update_exception_log(
            log_id,
            log_data.agv_id,
            log_data.problem_description,
            log_data.agv_status,
            log_data.remarks,
        )
        if success:
            return {"message": "success", "data": {"updated": True}}
        else:
            return {"message": "error", "errors": ["Log not found or update failed"]}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.delete("/exception_logs/{log_id}")
def delete_exception_log(log_id: int):
    """删除异常日志"""
    try:
        success = exception_db.delete_exception_log(log_id)
        if success:
            return {"message": "success", "data": {"deleted": True}}
        else:
            return {"message": "error", "errors": ["Log not found or deletion failed"]}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.delete("/exception_logs/agv/{agv_id}")
def delete_exception_logs_by_agv(agv_id: str):
    """删除指定小车的所有异常日志"""
    try:
        deleted_count = exception_db.delete_exception_logs_by_agv(agv_id)
        return {"message": "success", "data": {"deleted_count": deleted_count}}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.get("/exception_logs")
def query_exception_logs_get(
    id: int = None,
    agv_id: str = None,
    keyword: str = None,
    start_date: str = None,
    end_date: str = None,
    agv_status: str = None,
    page: int = None,
    page_size: int = None,
):
    """统一查询异常日志（传统查询方式，兼容原有接口）"""
    try:
        # 如果指定了具体的ID，则获取单条记录
        if id is not None:
            log = exception_db.get_exception_log(id)
            if log:
                return {
                    "message": "success",
                    "data": {
                        "data": [log],
                        "total_count": 1,
                        "page": 1,
                        "page_size": 1,
                        "total_pages": 1,
                    },
                }
            else:
                return {"message": "error", "errors": ["Log not found"]}
        else:
            # 使用统一查询接口
            logs = exception_db.query_exception_logs(
                agv_id=agv_id,
                keyword=keyword,
                start_date=start_date,
                end_date=end_date,
                agv_status=agv_status,
                page=page,
                page_size=page_size,
            )
            return {"message": "success", "data": logs}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


@rcms_router.post("/exception_logs/query")
def query_exception_logs_post(log_data: ExceptionLogQuery):
    """统一查询异常日志（使用请求体传递参数）"""
    try:
        # 如果指定了具体的ID，则获取单条记录
        if log_data.id is not None:
            log = exception_db.get_exception_log(log_data.id)
            if log:
                return {
                    "message": "success",
                    "data": {
                        "data": [log],
                        "total_count": 1,
                        "page": 1,
                        "page_size": 1,
                        "total_pages": 1,
                    },
                }
            else:
                return {"message": "error", "errors": ["Log not found"]}
        else:
            # 使用统一查询接口，处理可能的空值情况
            logs = exception_db.query_exception_logs(
                agv_id=log_data.agv_id if log_data.agv_id else None,
                keyword=log_data.keyword if log_data.keyword else None,
                start_date=log_data.start_date if log_data.start_date else None,
                end_date=log_data.end_date if log_data.end_date else None,
                agv_status=log_data.agv_status if log_data.agv_status else None,
                page=log_data.page if log_data.page else 1,
                page_size=log_data.page_size if log_data.page_size else 10,
            )
            return {"message": "success", "data": logs}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


class ConfigUpdate(BaseModel):
    key: str = Field(..., description="配置项键")
    value: Any = Field(..., description="配置项值")


@rcms_router.post("/update_config")
def update_config(
    request: Request,
    config_data: Dict[str, Any] = Body([], description="配置项键值对"),
):
    """动态更新配置项（仅允许本机或白名单 IP 访问）"""
    if not _can_manage_config(request):
        return {"message": "error", "errors": ["仅允许本机或白名单 IP 修改配置"]}

    try:
        was_initialized = bool(cfg.get("project.initialized"))
        initializing = bool(config_data.get("project.initialized")) and not was_initialized
        skipped = []
        for key, value in config_data.items():
            if _is_sensitive_key(str(key).split(".")[-1]) and value == "":
                # 空串一律视为"没改"：旧页面仍可能按老的"敏感字段回空"逻辑提交，
                # 不能把它们当成"清空密码"。真要清除某项，请显式传 null。
                skipped.append(key)
                continue
            if _is_sensitive_key(str(key).split(".")[-1]) and value is None:
                value = ""
            cfg.set(key, value)
        cfg.save()
        cfg.reload()
        if initializing:
            from util.codec.dataparse import refresh_project_amr_status_defs
            from util.codec.map_arguments import refresh_project_map_arguments

            for name, refresh in (
                ("AMR 状态映射", refresh_project_amr_status_defs),
                ("地图参数", refresh_project_map_arguments),
            ):
                try:
                    refresh(timeout=5.0)
                except Exception as exc:
                    logger.warning("项目初始化时获取%s失败，使用默认显示: %s", name, exc)
        # global rapi
        # rapi = RcmsApi(host=cfg.get_with_reload("rcms.host"))
        # rapi.build_from_cache()
        # refresh_rcs_api()

        return {"message": "success", "unchanged_secrets": skipped}
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}


SENSITIVE_KEY_PATTERNS = [
    "password", "passwd", "pwd", "secret", "token",
    # 原来这四项之外的都不过滤：新加的 [ai] api_key / 用户脚本 api_key 会被
    # 直接明文发给任何能打开设置页的局域网客户端。
    "api_key", "apikey", "access_key", "private_key", "credential", "authorization",
]


def _is_sensitive_key(key: str) -> bool:
    """判断配置键是否为敏感字段"""
    key_lower = key.lower()
    return any(p in key_lower for p in SENSITIVE_KEY_PATTERNS)


def _filter_sensitive(data):
    """递归丢弃敏感字段（远程访问时用，键都不给）"""
    if isinstance(data, dict):
        return {
            k: _filter_sensitive(v)
            for k, v in data.items()
            if not _is_sensitive_key(k)
        }
    if isinstance(data, list):
        return [_filter_sensitive(item) for item in data]
    return data


def _collect_secrets(data, prefix="", acc=None):
    """收集哪些敏感键有值，``secrets_set`` 给设置页做"未设置"占位提示。"""
    if acc is None:
        acc = []
    if isinstance(data, dict):
        for k, v in data.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if _is_sensitive_key(str(k)):
                if v not in (None, "", [], {}):
                    acc.append(path)
            else:
                _collect_secrets(v, path, acc)
    elif isinstance(data, list):
        for item in data:
            _collect_secrets(item, prefix, acc)
    return acc


def _can_manage_config(request: Request) -> bool:
    """判断请求是否有权读写配置：本机，或 [admin] allowed_hosts 中的来源 IP。

    白名单与网页重启共用（见 util.core.config.admin_allowed_hosts）。带转发头
    （X-Forwarded-For / X-Real-IP / Forwarded）的请求不按本机放行：反代哪怕跑在
    本机，来源也是别的客户端，不能继承明文密码下发与改配置这两道闸门。
    白名单来源按显式授权处理，即使带转发头也按客户端 IP 匹配。
    """
    client_host = request.client.host if request.client else None
    return can_manage(client_host, request.headers)


@rcms_router.get("/get_config")
def get_config(
    request: Request,
    key: str | None = None,
    keys: str | None = None,
):
    """获取配置项。敏感字段（密码/密钥）只在本机或白名单 IP 下发明文，其他远程连键都不给。"""
    try:
        can_write = _can_manage_config(request)
        if keys:
            key_list = [k.strip() for k in keys.split(",") if k.strip()]
            config_data = {}
            for k in key_list:
                config_data[k] = cfg.get(k)
            # 非本机/白名单连键都不给（老行为）
            if not can_write:
                return {
                    "message": "success",
                    "data": _filter_sensitive(config_data),
                    "can_write": False,
                }
            return {
                "message": "success",
                "data": config_data,
                "secrets_set": _collect_secrets(config_data),
                "can_write": True,
            }

        if key:
            if _is_sensitive_key(key.split(".")[-1]) and not can_write:
                return {"message": "error", "errors": ["无权限查看此配置项"]}
            value = cfg.get(key)
            if not can_write:
                value = _filter_sensitive(value)
            return {"message": "success", "data": {key: value}, "can_write": can_write}

        if not can_write:
            return {
                "message": "success",
                "data": _filter_sensitive(cfg.data),
                "can_write": False,
            }
        return {
            "message": "success",
            "data": cfg.data,
            "secrets_set": _collect_secrets(cfg.data),
            "can_write": True,
        }
    except Exception as e:
        return {"message": "error", "errors": [str(e)]}
