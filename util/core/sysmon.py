"""列出当前运行的 Python 进程与内存占用（仅标准库）。

Windows 用 Toolhelp32Snapshot 枚举进程、psapi 读工作集；Linux 读 /proc；
其他 Unix 退回 ``ps``。冻结打包后的 AGVmon（Nuitka）进程名是 ``agvmon*``，
也一并视为 Python 进程。
"""

from __future__ import annotations

import gc
import os
import sys
import time
from collections import deque

_MB = 1048576.0


def _looks_like_python(name: str) -> bool:
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not base:
        return False
    return base.startswith("python") or base.startswith("agvmon")


def _role(pid: int, ppid: int, current: int) -> str:
    if pid == current:
        return "当前服务"
    if ppid == current:
        return "服务子进程"
    return "Python 进程"


def _entry(pid, ppid, name, rss, cpu, started, current) -> dict:
    name = str(name or "").replace("\\", "/").rsplit("/", 1)[-1] or f"pid {pid}"
    return {
        "pid": int(pid),
        "ppid": int(ppid),
        "name": name,
        "rss_mb": round(max(rss, 0) / _MB, 1),
        "cpu_seconds": round(max(cpu, 0.0), 1),
        "started_at": (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))
            if started > 0
            else ""
        ),
        "role": _role(pid, ppid, current),
        "is_current": int(pid) == current,
    }


def _windows_processes(current: int, only_tree: bool = False) -> list[dict]:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    class FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", wintypes.DWORD),
            ("dwHighDateTime", wintypes.DWORD),
        ]

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    def _filetime_seconds(ft: FILETIME) -> float:
        return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7

    def _details(pid: int) -> tuple[int, float, float]:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return 0, 0.0, 0.0
        try:
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            rss = 0
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                rss = int(pmc.WorkingSetSize)

            creation = FILETIME()
            exited = FILETIME()
            kernel = FILETIME()
            user = FILETIME()
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                cpu = _filetime_seconds(kernel) + _filetime_seconds(user)
                started = _filetime_seconds(creation) - 11644473600
            else:
                cpu, started = 0.0, 0.0
            return rss, cpu, started
        finally:
            kernel32.CloseHandle(handle)

    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    invalid = ctypes.c_void_p(-1).value
    if not snapshot or snapshot == invalid:
        return []

    found = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            ppid = int(entry.th32ParentProcessID)
            name = entry.szExeFile
            if pid and (
                pid == current
                or ppid == current
                or (not only_tree and _looks_like_python(name))
            ):
                rss, cpu, started = _details(pid)
                found.append(_entry(pid, ppid, name, rss, cpu, started, current))
            entry.dwSize = ctypes.sizeof(entry)
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def _linux_processes(current: int, only_tree: bool = False) -> list[dict]:
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):
        page_size = 4096
    try:
        clock_ticks = os.sysconf("SC_CLK_TCK")
    except (AttributeError, OSError, ValueError):
        clock_ticks = 100
    try:
        with open("/proc/uptime", encoding="ascii") as f:
            uptime = float(f.read().split()[0])
    except (OSError, ValueError):
        uptime = 0.0

    found = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return found

    now = time.time()
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        base = f"/proc/{name}"
        try:
            with open(f"{base}/cmdline", "rb") as f:
                raw_cmd = f.read()
            with open(f"{base}/stat", encoding="ascii", errors="ignore") as f:
                stat = f.read()
        except OSError:
            continue
        cmd = raw_cmd.replace(b"\0", b" ").decode("utf-8", "ignore").strip()
        image = cmd.split(" ", 1)[0] if cmd else ""

        try:
            rest = stat[stat.rfind(")") + 2:].split()
            ppid = int(rest[1])
            cpu = (int(rest[11]) + int(rest[12])) / clock_ticks
            started = now - max(uptime - int(rest[19]) / clock_ticks, 0.0)
            rss = int(rest[21]) * page_size
        except (IndexError, ValueError):
            continue
        if not (
            pid == current
            or ppid == current
            or (not only_tree and (_looks_like_python(image) or _looks_like_python(cmd)))
        ):
            continue
        found.append(_entry(pid, ppid, image or f"pid {pid}", rss, cpu, started, current))
    return found


def _ps_processes(current: int, only_tree: bool = False) -> list[dict]:
    import subprocess

    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,rss=,comm="],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except Exception:
        return []
    found = []
    for line in out.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid, ppid, rss_kb = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        name = parts[3].strip()
        if pid == current or ppid == current or (not only_tree and _looks_like_python(name)):
            found.append(_entry(pid, ppid, name, rss_kb * 1024, 0.0, 0.0, current))
    return found


def python_processes(only_tree: bool = False) -> list[dict]:
    """当前主机上运行的 Python / AGVmon 进程，按当前服务、子进程、内存排序。

    ``only_tree=True`` 时只返回本进程与直接子进程，用于服务自身内存面板。
    """
    current = os.getpid()
    try:
        if sys.platform == "win32":
            items = _windows_processes(current, only_tree)
        elif os.path.isdir("/proc"):
            items = _linux_processes(current, only_tree)
        else:
            items = _ps_processes(current, only_tree)
    except Exception:
        items = []

    order = {"当前服务": 0, "服务子进程": 1, "Python 进程": 2}
    items.sort(key=lambda p: (order.get(p["role"], 9), -p["rss_mb"], p["pid"]))
    return items


def _deep_size(root, budget: int = 200000) -> int:
    """估算对象图占用（只展开 dict/list/tuple/set/deque）。"""
    seen: set[int] = set()
    stack = [root]
    total = 0
    visited = 0
    while stack and visited < budget:
        obj = stack.pop()
        oid = id(obj)
        if oid in seen:
            continue
        seen.add(oid)
        visited += 1
        try:
            total += sys.getsizeof(obj, 0)
        except Exception:
            continue
        if isinstance(obj, dict):
            stack.extend(obj.keys())
            stack.extend(obj.values())
        elif isinstance(obj, (list, tuple, set, frozenset, deque)):
            stack.extend(obj)
    return total


def _gc_heap_size() -> int:
    """当前进程内被 GC 跟踪对象的浅层总大小。"""
    total = 0
    for obj in gc.get_objects():
        try:
            total += sys.getsizeof(obj, 0)
        except Exception:
            continue
    return total


def _component(key: str, label: str, description: str, size: int) -> dict:
    return {
        "key": key,
        "label": label,
        "description": description,
        "bytes": int(size),
        "mb": round(size / _MB, 1),
    }


_COMPONENT_CACHE: dict = {"at": 0.0, "data": None}
_COMPONENT_TTL_SECONDS = 5.0


def service_components(rss_bytes: int = 0, limit: int = 4) -> list[dict]:
    """主进程内存构成：业务缓存 + 其他 Python 对象 + 解释器/依赖库。

    业务缓存按对象图估算；剩余 Python 堆与原生运行时分别归入后两项，
    三项之和等于进程 RSS。
    """
    now = time.monotonic()
    cached = _COMPONENT_CACHE.get("data")
    if cached and now - float(_COMPONENT_CACHE.get("at") or 0) < _COMPONENT_TTL_SECONDS:
        measured = [dict(c) for c in cached]
    else:
        measured: list[dict] = []

        def add(key: str, label: str, description: str, *objects) -> None:
            try:
                size = sum(_deep_size(obj) for obj in objects)
            except Exception:
                size = 0
            measured.append(_component(key, label, description, size))

        try:
            from backend.api.rcmsapi import rapi

            add(
                "map_data",
                "地图数据",
                "地图点线、sharemapdata 与地图元素",
                rapi.mapdata,
                rapi.sharemapdata,
                rapi.sharemapdata_dict,
                rapi.maplinedata,
            )
            add(
                "rcms_base",
                "RCS 基础数据",
                "机器人列表、地图列表、告警与显示类型",
                rapi.rcsdata,
                rapi.rabbitmqdata,
                rapi.maplist,
                rapi.alarmtype,
                rapi.devicelist,
                rapi.displaytype,
            )
        except Exception:
            pass

        try:
            from backend.api.json_topology import _AMR_TYPES

            add("amr_types", "AMR 类型缓存", "机器人类型与状态映射", _AMR_TYPES)
        except Exception:
            pass

        try:
            from backend.api.store_cache import _SITE_STATUS_CACHE

            add("site_status", "站点状态缓存", "仓库站点状态查询结果", _SITE_STATUS_CACHE)
        except Exception:
            pass

        try:
            from util.ai.loop import _SESSIONS

            size = _deep_size(_SESSIONS)
            for session in _SESSIONS.values():
                size += _deep_size([
                    getattr(session, "messages", None),
                    getattr(session, "pending", None),
                    getattr(session, "down_upstreams", None),
                    getattr(session, "usage", None),
                    getattr(session, "_seen_calls", None),
                ])
            measured.append(_component("ai_sessions", "AI 会话", "对话上下文与工具调用记录", size))
        except Exception:
            pass

        try:
            import backend.api.webshell as webshell

            add(
                "webshell",
                "WebShell 终端",
                "终端会话元数据、输出缓冲与连接",
                webshell._sessions_buf,
                webshell._sessions_meta,
                webshell._active_client,
            )
        except Exception:
            pass

        try:
            from util.net import exmq, gossip, rcs_udp_monitor

            add(
                "realtime_cache",
                "实时源缓存",
                "EXMQ / UDP / Gossip 的进程内缓存",
                exmq._online_times,
                rcs_udp_monitor._robot_types,
                rcs_udp_monitor._offline_robot_map_cache,
                gossip._wifi_cache,
            )
        except Exception:
            pass

        try:
            from backend.api import websocket as wsapi

            add(
                "websocket",
                "WebSocket 连接",
                "机器人状态推送连接表",
                wsapi.local_connections,
            )
        except Exception:
            pass

        _COMPONENT_CACHE["at"] = now
        _COMPONENT_CACHE["data"] = [dict(c) for c in measured]

    components = [dict(c) for c in measured]
    business_bytes = sum(c["bytes"] for c in components)
    python_heap = max(_gc_heap_size(), business_bytes)
    components.append(
        _component(
            "other_python",
            "其他 Python 对象",
            "dict / list / str 等未归入业务缓存的对象",
            max(python_heap - business_bytes, 0),
        )
    )
    components.append(
        _component(
            "runtime",
            "解释器 / 依赖库",
            "Python 解释器、原生依赖与未计入 Python 堆的内存",
            max(int(rss_bytes) - python_heap, 0),
        )
    )
    for item in components:
        item["percent"] = round(item["bytes"] / rss_bytes * 100, 1) if rss_bytes else 0
    components.sort(key=lambda c: -c["bytes"])
    top = [
        item
        for item in components
        if item["key"] in ("other_python", "runtime") or item["bytes"] >= 65536
    ]
    return top[: max(1, limit)]


# --------------------------------------------------------------------------- #
# 日志分析缓存与内存归还
# --------------------------------------------------------------------------- #

_LOG_ACTIVITY_PREFIXES = (
    "/api/log_parser",
    "/api/rcd",
    "/api/evt_sens",
    "/api/hk",
    "/api/wpa",
)
_LOG_MEMORY = {"last_activity": 0.0, "last_trim": 0.0}
DEFAULT_LOG_CACHE_IDLE_SECONDS = 180.0


def log_cache_idle_seconds() -> float:
    """日志缓存空闲回收阈值（秒），配置项 log_cache_idle_seconds；<=0 表示关闭自动回收。"""
    try:
        from util.core.config import cfg

        raw = cfg.get("log_cache_idle_seconds")
        if raw is None or raw == "":
            return DEFAULT_LOG_CACHE_IDLE_SECONDS
        return float(raw)
    except (TypeError, ValueError):
        return DEFAULT_LOG_CACHE_IDLE_SECONDS
    except Exception:
        return DEFAULT_LOG_CACHE_IDLE_SECONDS


def ensure_log_cache_setting() -> bool:
    """老配置缺少 log_cache_idle_seconds 时补默认值，让设置页可以直接改。"""
    try:
        from util.core.config import cfg

        if cfg.get("log_cache_idle_seconds") is not None:
            return False
        cfg.set("log_cache_idle_seconds", int(DEFAULT_LOG_CACHE_IDLE_SECONDS))
        cfg.save()
        cfg.reload()
        return True
    except Exception:
        return False


def mark_log_activity(path: str) -> None:
    """记录日志分析相关请求，供空闲回收任务判断是否仍在用。"""
    if path and path.startswith(_LOG_ACTIVITY_PREFIXES):
        _LOG_MEMORY["last_activity"] = time.monotonic()


def _release_log_caches() -> bool:
    """清空日志解析结果缓存；下次打开会重新解析，用时间换内存。"""
    released = False

    try:
        from backend.api import evt_sens

        with evt_sens._lock:
            if evt_sens._cache or evt_sens._cache_sizes or evt_sens._laser_blob_cache:
                evt_sens._cache.clear()
                evt_sens._cache_sizes.clear()
                evt_sens._laser_blob_cache.clear()
                released = True
    except Exception:
        pass

    try:
        from backend.api import rcd_log as rcd_api

        if rcd_api._handles:
            rcd_api._handles.clear()
            released = True
    except Exception:
        pass

    try:
        from backend.api import hk_map

        if hk_map._handles:
            for handle in list(hk_map._handles.values()):
                try:
                    handle.close()
                except Exception:
                    pass
            hk_map._handles.clear()
            released = True
        if hk_map._laser_handles:
            hk_map._laser_handles.clear()
            released = True
    except Exception:
        pass

    try:
        from backend.api import wpa_log

        with wpa_log._lock:
            if wpa_log._cache:
                wpa_log._cache.clear()
                released = True
    except Exception:
        pass

    try:
        from util.codec import evt_log, rcd_mapping

        for mod, names in (
            (rcd_mapping, ("_MAPPING", "_APP_CONFIG", "_TITLE_TRANSLATIONS", "_CONTROL_CHART", "_DIGIT_MEAN", "_WARNINGS")),
            (evt_log, ("_WARNINGS", "_EMBEDDED")),
        ):
            for name in names:
                if getattr(mod, name, None) is not None:
                    setattr(mod, name, None)
                    released = True
    except Exception:
        pass

    return released


def trim_process_memory() -> None:
    """回收已释放的堆内存，并归还操作系统工作集。"""
    gc.collect()
    gc.collect()
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
            psapi.EmptyWorkingSet.restype = wintypes.BOOL
            psapi.EmptyWorkingSet(kernel32.GetCurrentProcess())
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        try:
            import ctypes

            libc = ctypes.CDLL("libc.so.6")
            libc.malloc_trim(0)
        except Exception:
            pass


def release_log_memory() -> dict:
    """清空日志分析缓存并立即释放内存；可在离开日志页或空闲时调用。"""
    released = _release_log_caches()
    trim_process_memory()
    _LOG_MEMORY["last_trim"] = time.monotonic()
    _COMPONENT_CACHE["data"] = None
    return {"released": released}


def maybe_release_idle_log_memory(idle_seconds: float | None = None) -> bool:
    """日志分析请求空闲超过阈值（默认读取配置，默认 180 秒）后，自动清缓存并归还内存。"""
    if idle_seconds is None:
        idle_seconds = log_cache_idle_seconds()
    try:
        idle_seconds = float(idle_seconds)
    except (TypeError, ValueError):
        idle_seconds = DEFAULT_LOG_CACHE_IDLE_SECONDS
    if idle_seconds <= 0:
        return False
    last = _LOG_MEMORY["last_activity"]
    if last <= _LOG_MEMORY["last_trim"]:
        return False
    if time.monotonic() - last < idle_seconds:
        return False
    release_log_memory()
    return True
