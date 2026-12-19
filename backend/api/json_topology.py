"""RCS 4.x 拓扑地图 JSON 接口。

RCS 4.x 导出的拓扑地图是 JSON（``mapInfo`` / ``pointList`` / ``edgeList`` / ``areaList``），
通过 ``GET /rcs/rcms/web/elcMap/exportContent?code=<mapCode>`` 获取，并缓存到
``projects/<项目 id>/cache/<mapCode>/map.json``。缓存目录名只表示存放位置，
真正的地图代码以 ``mapInfo.mapCode`` 为准。

本模块只负责「列出 + 取原文」：

- ``GET /api/json_topology/list``             列出 RCS 4.x 地图（失败时回退本地缓存）
- ``GET /api/json_topology/version?map_id=...`` 只取地图版本号（供前端对比浏览器缓存）
- ``GET /api/json_topology/raw?map_id=...``   读取指定地图 JSON 原文
- ``POST /api/json_topology/refresh``         重新导出当前地图并刷新车型缓存
- ``GET /api/json_topology/map_elements``     地图元素代码 → 名称
- ``GET /api/json_topology/amr_types``        机器人类型 → 名称 / 类别 / 尺寸

JSON 的解析、渲染、实时机器人叠加、地码生成都在前端完成，
见 ``web/src/composables/topologyJson.js`` 与 ``web/src/views/MapMonitorView.vue``。
"""

from __future__ import annotations

import json
import logging
import pathlib
import re
import socket
import threading
import time
from datetime import datetime
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from util.core.config import cfg
from util.core.projects import cache_root as project_cache_root
from util.net.rcs4_api import Rcs4Api

logger = logging.getLogger(__name__)

json_topology_router = APIRouter(prefix="/json_topology", tags=["json_topology"])

_BASE = pathlib.Path(__file__).parent.parent.parent
# 缓存根目录：projects/<项目 id>/cache/<任意目录>/<任意名>.json
# 单文件上限，避免误把超大文件当地图读取
_MAX_SIZE = 128 * 1024 * 1024
# 只读文件头做类型判断（mapInfo / pointList 都在文件开头）
_HEAD_BYTES = 8192
# RCS 4.x 查询客户端（懒加载，复用登录态）
_API4: Rcs4Api | None = None
_API4_LOCK = threading.Lock()
_MAP_FETCH_LOCK = threading.Lock()
# AMR 类型（尺寸）变化很少，缓存 10 分钟，避免每次打开地图页都登录查询
_AMR_TYPES: dict[str, dict] = {}
_AMR_TYPES_AT = 0.0
_AMR_TYPES_TTL = 600.0
_AMR_TYPES_LOCK = threading.Lock()
# 这些 JSON 也包含 mapInfo/pointList，但不是独立地图文件
_SKIP_NAMES = {"sharemapdata_dict.json", "mapdata.json"}
# 离线时先探测 RCS 是否可达，避免每次打开地图都等 HTTP 连接超时（约 20 秒）
_RCS_PROBE_TIMEOUT = 1.2


def _rcs_target() -> tuple[str, int] | None:
    """返回 RCS 服务的主机/端口（用于快速可达性探测）。"""
    host = str(cfg.get("rcms.host") or cfg.get("rcms.rcms_rest_api") or "").strip()
    if not host:
        return None
    if "://" not in host:
        host = "https://" + host
    try:
        parts = urlsplit(host)
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname:
        return None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return parts.hostname, port


def _rcs_reachable() -> bool:
    """TCP 探测 RCS 是否可达；不可达时各接口直接走本地缓存。"""
    target = _rcs_target()
    if target is None:
        return False
    try:
        with socket.create_connection(target, timeout=_RCS_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def _get_api4() -> Rcs4Api:
    global _API4
    if _API4 is None:
        with _API4_LOCK:
            if _API4 is None:
                _API4 = Rcs4Api()
    return _API4


def _looks_like_json_topology(path: pathlib.Path) -> bool:
    """粗略判断是否为 RCS2000 拓扑地图 JSON（只读文件头）"""
    if path.suffix.lower() != ".json":
        return False
    try:
        with path.open("rb") as fp:
            head = fp.read(_HEAD_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return False
    # edgeList 在 pointList 之后，可能远在文件后段，这里只检查文件头能看到的特征
    return '"pointList"' in head and '"mapInfo"' in head


def _iter_map_files() -> list[pathlib.Path]:
    """递归扫描缓存目录，按修改时间倒序返回 JSON 拓扑地图"""
    root = project_cache_root()
    if not root.is_dir():
        return []
    found: list[pathlib.Path] = []
    for path in root.rglob("*.json"):
        try:
            if (
                not path.is_file()
                or path.name in _SKIP_NAMES
                or path.stat().st_size > _MAX_SIZE
            ):
                continue
        except OSError:
            continue
        if _looks_like_json_topology(path):
            found.append(path)
    found.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return found


def _read_head(path: pathlib.Path) -> str:
    try:
        with path.open("rb") as fp:
            return fp.read(_HEAD_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return ""


def _extract_text(head: str, key: str) -> str:
    match = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]*)"', head)
    return match.group(1) if match else ""


def _display_path(path: pathlib.Path) -> str:
    """相对仓库根的展示路径；项目目录在打包后可能不在代码根下。"""
    try:
        return path.relative_to(_BASE).as_posix()
    except ValueError:
        return str(path)


def _describe(path: pathlib.Path) -> dict:
    rel = path.relative_to(project_cache_root())
    rel_posix = rel.as_posix()
    head = _read_head(path)
    # 地图代码以 mapInfo.mapCode 为准；目录名只是缓存位置，不作为代码
    map_code = _extract_text(head, "mapCode")
    version = _extract_text(head, "version")
    host = _configured_host_label()
    # 地图代码缺失时用所在目录名兜底；目录名只是展示用，不影响地码
    display = map_code or path.parent.name or path.stem
    name = f"{display} · {host}" if host else display
    stat = path.stat()
    return {
        "id": rel_posix,
        "path": _display_path(path),
        "name": name,
        "host": host,
        "mapCode": map_code,
        "version": version,
        "size": stat.st_size,
        "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
    }


def _resolve(map_id: str) -> pathlib.Path:
    """把 ``map_id``（缓存内相对路径）解析为文件，防目录穿越"""
    raw = (map_id or "").strip().replace("\\", "/")
    pure = pathlib.PurePosixPath(raw)
    if not raw or pure.is_absolute() or ".." in pure.parts:
        raise HTTPException(status_code=400, detail="非法地图 ID")
    if not raw.lower().endswith(".json"):
        raise HTTPException(status_code=400, detail="仅支持 .json 拓扑地图文件")

    root = project_cache_root().resolve()
    target = (project_cache_root() / pure).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=403, detail="地图路径越界")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"未找到地图文件: {raw}")
    if not _looks_like_json_topology(target):
        raise HTTPException(status_code=404, detail=f"不是拓扑地图 JSON: {raw}")
    return target


def _configured_host_label() -> str:
    host = str(cfg.get("rcms.host") or cfg.get("rcms.rcms_rest_api") or "").strip()
    if "://" in host:
        host = host.split("://", 1)[1]
    return host.rstrip("/")


def _live_map_entries() -> tuple[list[dict], str | None]:
    """从 RCS 4.x 查询地图列表；失败时返回 (None, 错误信息)。"""
    if not _rcs_reachable():
        logger.info("RCS 4.x 不可达，地图列表直接使用本地缓存")
        return [], "RCS 服务不可达，已使用本地缓存地图"
    try:
        maps = _get_api4().find_map_list()
    except Exception as exc:  # 网络/登录失败时回退本地缓存
        logger.warning("获取 RCS 4.x 地图列表失败: %s", exc)
        return [], str(exc)

    host = _configured_host_label()
    now = datetime.now().isoformat(timespec="seconds")
    files = []
    for code, name in sorted(maps.items()):
        files.append(
            {
                "id": f"rcs4:{code}",
                "path": "",
                "name": f"{code} · {host}" if host else code,
                "host": host,
                "mapCode": code,
                "mapName": name,
                "version": "",
                "size": None,
                "mtime": now,
                "source": "rcs4",
            }
        )
    return files, None


def _cached_map_path(map_code: str) -> pathlib.Path:
    safe_code = re.sub(r"[^A-Za-z0-9_.-]", "_", map_code) or "map"
    return project_cache_root() / safe_code / "map.json"


def _any_cached_map(map_code: str) -> pathlib.Path | None:
    """在任意缓存目录中查找同代码地图（切换过 RCS 地址后仍能离线使用）。"""
    safe_code = re.sub(r"[^A-Za-z0-9_.-]", "_", map_code) or "map"
    candidates: list[pathlib.Path] = []
    for path in project_cache_root().glob(f"*/{safe_code}/map.json"):
        try:
            if path.is_file() and _looks_like_json_topology(path):
                candidates.append(path)
        except OSError:
            continue
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def _fetch_live_map(map_code: str) -> pathlib.Path:
    """获取 RCS 4.x 地图并缓存为 map.json；失败时回退已有缓存。"""
    target = _cached_map_path(map_code)
    if not _rcs_reachable():
        cached = target if target.is_file() else _any_cached_map(map_code)
        if cached is not None and _looks_like_json_topology(cached):
            logger.info("RCS 4.x 不可达，地图 %s 使用本地缓存 %s", map_code, cached)
            return cached
        raise HTTPException(
            status_code=503, detail=f"RCS 服务不可达，且本地没有地图 {map_code} 的缓存"
        )

    with _MAP_FETCH_LOCK:
        try:
            content = _get_api4().export_map_content(map_code)
        except Exception as exc:
            cached = target if target.is_file() else _any_cached_map(map_code)
            if cached is not None and _looks_like_json_topology(cached):
                logger.warning(
                    "获取 RCS 4.x 地图 %s 失败，使用本地缓存 %s: %s",
                    map_code,
                    cached,
                    exc,
                )
                return cached
            raise HTTPException(
                status_code=502, detail=f"获取 RCS 4.x 地图 {map_code} 失败: {exc}"
            ) from exc

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name("map.json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fp:
            json.dump(content, fp, ensure_ascii=False)
        tmp_path.replace(target)
    return target


@json_topology_router.get("/list")
def list_json_topology_maps():
    """列出 RCS 4.x 地图；接口不可用时回退本地缓存（按修改时间倒序）。"""
    live, error = _live_map_entries()
    if live:
        return {
            "files": live,
            "count": len(live),
            "source": "rcs4",
            "offline": False,
            "error": error,
        }

    files = []
    for path in _iter_map_files():
        try:
            files.append(_describe(path))
        except OSError:
            continue
    files.sort(key=lambda item: item["mtime"], reverse=True)
    return {
        "files": files,
        "count": len(files),
        "source": "cache",
        "offline": True,
        "error": error,
    }


@json_topology_router.get("/version")
def get_json_topology_version(
    map_id: str = Query(
        ...,
        description="rcs4:<mapCode> 或缓存内相对路径，如 192_168_6_21/BB/map.json",
    ),
):
    """返回地图版本号，前端据此判断浏览器缓存是否仍然可用。

    RCS 4.x 的 ``elcMap/mapInfo`` 只返回元数据（约几百字节），
    不必导出整份地图。
    """
    raw = (map_id or "").strip()
    if raw.startswith("rcs4:"):
        map_code = raw[5:].strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", map_code):
            raise HTTPException(status_code=400, detail="非法地图代码")
        if _rcs_reachable():
            try:
                info = _get_api4().get_map_info(map_code)
                if isinstance(info, dict):
                    version = str(info.get("version") or "").strip()
                    if version:
                        return {
                            "success": True,
                            "mapCode": str(info.get("mapCode") or map_code),
                            "version": version,
                            "source": "rcs4",
                        }
            except Exception as exc:
                logger.warning("获取 RCS 地图 %s 版本失败，回退本地缓存: %s", map_code, exc)
        cached = _cached_map_path(map_code)
        if not cached.is_file():
            cached = _any_cached_map(map_code)
        if cached is not None:
            head = _read_head(cached)
            return {
                "success": True,
                "mapCode": _extract_text(head, "mapCode") or map_code,
                "version": _extract_text(head, "version"),
                "source": "cache",
            }
        raise HTTPException(status_code=503, detail=f"无法获取地图 {map_code} 的版本")

    path = _resolve(raw)
    head = _read_head(path)
    return {
        "success": True,
        "mapCode": _extract_text(head, "mapCode"),
        "version": _extract_text(head, "version"),
        "source": "cache",
    }


@json_topology_router.get("/raw")
def get_json_topology_raw(
    map_id: str = Query(
        ...,
        description="rcs4:<mapCode> 或缓存内相对路径，如 192_168_6_21/BB/map.json",
    ),
):
    """返回拓扑地图 JSON 原文，由前端解析。"""
    raw = (map_id or "").strip()
    if raw.startswith("rcs4:"):
        map_code = raw[5:].strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", map_code):
            raise HTTPException(status_code=400, detail="非法地图代码")
        path = _fetch_live_map(map_code)
        return FileResponse(
            path,
            media_type="application/json",
            headers={
                "Cache-Control": "no-cache",
                "X-Map-File": quote(path.name, safe=""),
                "X-Map-Code": map_code,
            },
        )

    path = _resolve(raw)
    return FileResponse(
        path,
        media_type="application/json",
        headers={"Cache-Control": "no-cache", "X-Map-File": quote(path.name, safe="")},
    )


def _write_devicelist_cache(items: list[dict]) -> int:
    """把 RCS 机器人列表写成 RcmsApi.cache_data 同款 devicelist.json。

    UDP 实时源从这里读 车号→机型（不改实时进程的报文解析），格式与
    ``RcmsApi.find_device_list_by_elc_map_code`` 保持一致，build_from_cache
    仍能直接加载。
    """
    devicelist = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = str(item.get("amrCode") or "").strip()
        if not code:
            continue
        devicelist.append(
            {
                "code": code,
                "name": item.get("amrName") or code,
                "typeCode": item.get("typeCode"),
                "typeName": item.get("typeName"),
                "mapCode": item.get("currentMapCode") or item.get("mapCode"),
                "status": item.get("status"),
                "statusText": item.get("statusText"),
                "ip": item.get("ip"),
                "amrCategory": item.get("amrCategory"),
            }
        )
    path = project_cache_root() / "devicelist.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name("devicelist.json.tmp")
    with tmp_path.open("w", encoding="utf-8") as fp:
        json.dump(devicelist, fp, indent=2, ensure_ascii=False)
    tmp_path.replace(path)
    return len(devicelist)


@json_topology_router.post("/refresh")
def refresh_json_topology_map(
    map_code: str = Query(..., description="要重新获取的地图代码（mapInfo.mapCode）"),
):
    """重新从 RCS 导出当前拓扑地图，并刷新机器人机型缓存。

    车型基本不变，平时实时进程只读本地 devicelist.json；只有这里
    （地图监控 → 设置 → 重新获取当前拓扑地图）才回源 RCS amr/page。
    """
    global _AMR_TYPES_AT
    code = (map_code or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", code):
        raise HTTPException(status_code=400, detail="非法地图代码")
    if not _rcs_reachable():
        raise HTTPException(status_code=503, detail="RCS 服务不可达，无法重新获取地图")

    started = time.time()
    path = _fetch_live_map(code)
    try:
        refreshed = path.stat().st_mtime >= started - 2.0
    except OSError:
        refreshed = False
    if not refreshed:
        raise HTTPException(
            status_code=502,
            detail="重新获取地图失败（仍保留本地缓存），请稍后重试",
        )

    robots = 0
    robot_error = None
    try:
        robots = _write_devicelist_cache(_get_api4().find_amr_list(page_size=500))
    except Exception as exc:
        robot_error = str(exc)
        logger.warning("刷新机器人机型缓存失败: %s", exc)

    # 让下次 /amr_types 重新查询，地图按最新机型尺寸绘制
    with _AMR_TYPES_LOCK:
        _AMR_TYPES_AT = 0.0

    return {
        "success": True,
        "mapCode": code,
        "mapFile": _display_path(path),
        "robots": robots,
        "robotError": robot_error,
    }


@json_topology_router.get("/map_arguments")
def get_map_arguments():
    """地图参数（RCS mapArguments）：用于拓扑地图属性分组与中文名称显示。

    优先读取当前项目缓存；缓存缺失且 RCS 可达时回源拉取并缓存。
    """
    from util.codec.map_arguments import (
        load_map_arguments,
        refresh_project_map_arguments,
    )

    cached = load_map_arguments()
    if cached["attributes"] or cached["nodeTree"]:
        return {"success": True, "source": "cache", **cached}
    if not _rcs_reachable():
        return {
            "success": False,
            "source": "cache",
            "error": "RCS 服务不可达，且本地没有地图参数缓存",
            **cached,
        }
    try:
        refresh_project_map_arguments()
        data = load_map_arguments()
        return {"success": True, "source": "rcs4", **data}
    except Exception as exc:
        logger.warning("获取 RCS 4.x 地图参数失败: %s", exc)
        return {"success": False, "source": "cache", "error": str(exc), **cached}


@json_topology_router.get("/map_elements")
def get_map_elements():
    """地图元素代码 → 名称（RCS 4.x mapEleConf/findAllMapElement）。"""
    if not _rcs_reachable():
        return {
            "elements": {},
            "count": 0,
            "success": False,
            "error": "RCS 服务不可达，使用前端内置元素名称",
        }
    try:
        elements = _get_api4().find_map_elements()
        return {"elements": elements, "count": len(elements), "success": True}
    except Exception as exc:
        logger.warning("获取 RCS 4.x 地图元素失败: %s", exc)
        return {"elements": {}, "count": 0, "success": False, "error": str(exc)}


def _to_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@json_topology_router.get("/amr_types")
def get_amr_types():
    """机器人类型 → 名称 / 类别 / 长宽（mm），用于地图按机型绘制不同大小。"""
    global _AMR_TYPES_AT
    now = time.monotonic()
    with _AMR_TYPES_LOCK:
        if _AMR_TYPES and now - _AMR_TYPES_AT < _AMR_TYPES_TTL:
            return {"types": dict(_AMR_TYPES), "count": len(_AMR_TYPES), "success": True}
    if not _rcs_reachable():
        with _AMR_TYPES_LOCK:
            cached = dict(_AMR_TYPES)
        return {
            "types": cached,
            "count": len(cached),
            "success": False,
            "error": "RCS 服务不可达，使用缓存/默认机器人类型",
        }
    try:
        raw = _get_api4().find_amr_types()
        types: dict[str, dict] = {}
        for item in raw:
            code = str(item.get("amrTypeCode") or "").strip()
            if not code:
                continue
            types[code] = {
                "code": code,
                "name": str(item.get("amrTypeName") or ""),
                "category": str(item.get("amrCategory") or ""),
                "length": _to_float(item.get("length")),
                "width": _to_float(item.get("width")),
                "height": _to_float(item.get("height")),
            }
        with _AMR_TYPES_LOCK:
            _AMR_TYPES.clear()
            _AMR_TYPES.update(types)
            _AMR_TYPES_AT = now
        return {"types": types, "count": len(types), "success": True}
    except Exception as exc:
        logger.warning("获取 RCS 4.x 机器人类型失败: %s", exc)
        with _AMR_TYPES_LOCK:
            cached = dict(_AMR_TYPES)
        return {
            "types": cached,
            "count": len(cached),
            "success": False,
            "error": str(exc),
        }
