"""RCS 4.x 仓储数据缓存（库位 / 货架 / 库位类型 / 料架料箱类型）。

Portal 页面数据分别来自：

- ``store/binType``    → ``/rcs/rcms/web/binType/page``
- ``store/bin``        → ``/rcs/rcms/web/bin/page``
- ``store/rack``       → ``/rcs/rcms/web/rack/page``
- ``carrier/podType``  → ``/rcs/rcms/web/podTypeInfo/page``
- ``carrier/boxType``  → ``/rcs/rcms/web/boxTypeInfo/page``
- ``carrier/carrierType`` → ``/rcs/rcms/web/carrierType/page``

缓存到 ``projects/<项目 id>/cache/store/<kind>.json``，供服务面板刷新、建模读取：

- ``GET  /api/store_cache/status``        缓存状态（条数 / 时间 / 是否可回源）
- ``GET  /api/store_cache/data``          读取缓存原文（kind=binType|bin|rack|...）
- ``POST /api/store_cache/refresh``       回源 RCS 刷新全部缓存
- ``GET  /api/store_cache/rack_bindings`` 按货架站点查询绑定，并合并 MQTT 实时消息
"""

from __future__ import annotations

import json
import logging
import pathlib
import threading
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from backend.api.json_topology import _rcs_reachable
from util.core.config import cfg
from util.core.projects import cache_root as project_cache_root
from util.net.rcs4_api import Rcs4Api
from util.net.rcs_monitor_mqtt import get_binding_feed

logger = logging.getLogger(__name__)

store_cache_router = APIRouter(prefix="/store_cache", tags=["store_cache"])

_BASE = pathlib.Path(__file__).parent.parent.parent
_META_NAME = "meta.json"

# kind → 缓存文件与回源方法（global=True 表示接口不按地图过滤）
_KINDS = {
    "binType": {
        "file": "binType.json",
        "label": "库位类型",
        "fetch": "find_bin_types",
        "global": True,
    },
    "bin": {"file": "bin.json", "label": "库位", "fetch": "find_bins"},
    "rack": {"file": "rack.json", "label": "货架", "fetch": "find_racks"},
    "podType": {
        "file": "podType.json",
        "label": "料架类型",
        "fetch": "find_pod_types",
        "global": True,
    },
    "boxType": {
        "file": "boxType.json",
        "label": "料箱类型",
        "fetch": "find_box_types",
        "global": True,
    },
    "carrierType": {
        "file": "carrierType.json",
        "label": "载具类型",
        "fetch": "find_carrier_types",
        "global": True,
    },
}

_API4: Rcs4Api | None = None
_API4_LOCK = threading.Lock()
_WRITE_LOCK = threading.Lock()

# 站点绑定状态：按 siteCode 查询，单站 1 条；60 秒内复用，避免频繁回源
_SITE_STATUS_TTL = 60.0
_SITE_STATUS_FAIL_TTL = 15.0
# RTAS 对连续查询较敏感：全局限制最小间隔，避免 20 个货架瞬间打满
_SITE_STATUS_PACE = 0.25
_SITE_STATUS_LAST = 0.0
_SITE_STATUS_LOCK = threading.Lock()
_SITE_STATUS_CACHE: dict[str, dict] = {}  # siteCode → {at, item, failed?}


def _get_api4() -> Rcs4Api:
    global _API4
    if _API4 is None:
        with _API4_LOCK:
            if _API4 is None:
                _API4 = Rcs4Api()
    return _API4


def _display_path(path: pathlib.Path) -> str:
    try:
        return path.relative_to(_BASE).as_posix()
    except ValueError:
        return str(path)


def _store_dir() -> pathlib.Path:
    return project_cache_root() / "store"


def _cache_path(kind: str) -> pathlib.Path:
    return _store_dir() / _KINDS[kind]["file"]


def _meta_path() -> pathlib.Path:
    return _store_dir() / _META_NAME


def _configured_host_label() -> str:
    host = str(cfg.get("rcms.host") or cfg.get("rcms.rcms_rest_api") or "").strip()
    return host.split("://", 1)[-1].rstrip("/")


def _read_meta() -> dict:
    try:
        data = json.loads(_meta_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: pathlib.Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False)
    tmp_path.replace(path)


def _count_records(path: pathlib.Path) -> int | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return len(data) if isinstance(data, list) else None


def _describe_kind(kind: str, meta: dict) -> dict:
    path = _cache_path(kind)
    info = {
        "kind": kind,
        "label": _KINDS[kind]["label"],
        "file": path.name,
        "exists": path.is_file(),
        "count": None,
        "size": None,
        "mtime": None,
    }
    if info["exists"]:
        try:
            stat = path.stat()
            info["size"] = stat.st_size
            info["mtime"] = datetime.fromtimestamp(stat.st_mtime).isoformat(
                timespec="seconds"
            )
        except OSError:
            info["exists"] = False
        else:
            info["count"] = (meta.get("counts") or {}).get(kind)
            if info["count"] is None:
                info["count"] = _count_records(path)
    return info


@store_cache_router.get("/status")
def get_store_cache_status():
    """返回三份缓存的条数 / 修改时间 / 最近刷新时间。"""
    meta = _read_meta()
    return {
        "host": _configured_host_label(),
        "cacheDir": _display_path(_store_dir()),
        "refreshedAt": meta.get("refreshedAt") or "",
        "mapCodes": meta.get("mapCodes") or [],
        "items": [_describe_kind(kind, meta) for kind in _KINDS],
        "reachable": _rcs_reachable(),
    }


@store_cache_router.get("/data")
def get_store_cache_data(
    kind: str = Query(..., description="binType | bin | rack"),
):
    """读取缓存原文，供建模使用。"""
    key = (kind or "").strip()
    if key not in _KINDS:
        raise HTTPException(status_code=400, detail="kind 只能是 binType / bin / rack")
    path = _cache_path(key)
    if not path.is_file():
        raise HTTPException(
            status_code=404, detail=f"{_KINDS[key]['label']}尚未缓存，请先在服务面板刷新"
        )
    return FileResponse(
        path,
        media_type="application/json",
        headers={"Cache-Control": "no-cache", "X-Store-Cache": key},
    )


def _read_cache_list(kind: str) -> list:
    try:
        data = json.loads(_cache_path(kind).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _binding_fields(binding: dict) -> dict:
    return {
        "carrierCode": binding.get("carrierCode"),
        "carrierCategory": binding.get("carrierCategory"),
        "carrierType": binding.get("carrierType"),
        "carrierDir": binding.get("carrierDir"),
    }


def _site_status(site_code: str, map_code: str) -> dict | None:
    global _SITE_STATUS_LAST
    now = time.monotonic()
    with _SITE_STATUS_LOCK:
        cached = _SITE_STATUS_CACHE.get(site_code)
        if cached:
            ttl = _SITE_STATUS_FAIL_TTL if cached.get("failed") else _SITE_STATUS_TTL
            if now - cached["at"] < ttl:
                return cached["item"]
        wait = _SITE_STATUS_PACE - (now - _SITE_STATUS_LAST)
    if wait > 0:
        time.sleep(wait)
    if not _rcs_reachable():
        return None

    item = None
    failed = True
    for attempt in range(2):
        try:
            items = _get_api4().query_site_status(site_code, map_code)
            item = items[0] if items else None
            failed = False
            break
        except Exception as exc:
            if attempt == 0:
                time.sleep(0.3)
                continue
            logger.warning("查询站点 %s 绑定失败: %s", site_code, exc)

    with _SITE_STATUS_LOCK:
        _SITE_STATUS_LAST = time.monotonic()
        _SITE_STATUS_CACHE[site_code] = {
            "at": time.monotonic(),
            "item": item,
            "failed": failed,
        }
    return item


@store_cache_router.get("/rack_bindings")
def get_rack_bindings(
    map_code: str = Query("", description="地图代码，留空为缓存中的第一张地图"),
):
    """按货架站点查询料箱绑定，并合并 MQTT 实时绑定消息。

    每张地图约 20 个货架 → 20 次单站查询（每次 1 条），站点结果缓存 60 秒；
    前端轮询本接口时通常只读缓存，不会反复拉取全量库位状态。
    """
    racks = [r for r in _read_cache_list("rack") if isinstance(r, dict)]
    if not racks:
        return {
            "success": False,
            "count": 0,
            "racks": [],
            "bins": [],
            "error": "货架缓存为空，请先在服务管理刷新",
        }
    if not map_code:
        map_code = str(racks[0].get("mapCode") or "")
    filtered = [
        rack
        for rack in racks
        if not map_code or str(rack.get("mapCode") or "") == map_code
    ]

    feed = get_binding_feed()
    feed.ensure_started()
    live = feed.snapshot()

    results = []
    for rack in filtered:
        site = str(rack.get("siteCode") or "").strip()
        entry = {
            "rackCode": str(rack.get("rackCode") or ""),
            "siteCode": site,
            "mapCode": str(rack.get("mapCode") or ""),
            "carrierCode": None,
            "carrierCategory": None,
            "carrierType": None,
            "carrierDir": None,
            "source": "none",
        }
        if site:
            binding = live.get(site)
            if binding:
                entry.update(_binding_fields(binding))
                entry["source"] = "mqtt"
            else:
                item = _site_status(site, map_code)
                if item:
                    entry.update(_binding_fields(item))
                    entry["source"] = "query"
        results.append(entry)

    bins = []
    for binding in live.values():
        bin_code = str(binding.get("binCode") or "").strip()
        if not bin_code:
            continue
        binding_map = str(binding.get("mapCode") or "")
        if map_code and binding_map and binding_map != map_code:
            continue
        bins.append(
            {
                "binCode": bin_code,
                "siteCode": str(binding.get("siteCode") or ""),
                **_binding_fields(binding),
                "mapCode": binding_map,
            }
        )

    return {
        "success": True,
        "mapCode": map_code,
        "count": len(results),
        "racks": results,
        "bins": bins,
        "mqttUpdatedAt": feed.updated_at,
        "fetchedAt": datetime.now().isoformat(timespec="seconds"),
    }


@store_cache_router.post("/refresh")
def refresh_store_cache(
    map_code: str = Query("", description="只缓存指定地图，留空为全部"),
):
    """回源 RCS 重新拉取库位类型 / 库位 / 货架并写入本地缓存。"""
    if not _rcs_reachable():
        raise HTTPException(
            status_code=503, detail="RCS 服务不可达，无法刷新库位/货架缓存"
        )

    api = _get_api4()
    counts: dict[str, int] = {}
    errors: list[str] = []
    map_codes: set[str] = set()

    with _WRITE_LOCK:
        for kind, spec in _KINDS.items():
            try:
                fetch = getattr(api, spec["fetch"])
                items = fetch() if spec.get("global") else fetch(map_code)
                _write_json(_cache_path(kind), items)
                counts[kind] = len(items)
                map_codes.update(
                    str(item.get("mapCode"))
                    for item in items
                    if isinstance(item, dict) and item.get("mapCode")
                )
            except Exception as exc:
                logger.warning("刷新%s缓存失败: %s", spec["label"], exc)
                errors.append(f"{spec['label']}刷新失败: {exc}")

        refreshed_at = datetime.now().isoformat(timespec="seconds")
        meta = _read_meta()
        merged_counts = dict(meta.get("counts") or {})
        merged_counts.update(counts)
        _write_json(
            _meta_path(),
            {
                "host": _configured_host_label(),
                "refreshedAt": refreshed_at,
                "mapCodes": sorted(map_codes) or meta.get("mapCodes") or [],
                "counts": merged_counts,
            },
        )

    return {
        "success": not errors,
        "message": "刷新完成" if not errors else "部分数据刷新失败",
        "counts": counts,
        "errors": errors,
        "refreshedAt": refreshed_at,
        "cacheDir": _display_path(_store_dir()),
    }