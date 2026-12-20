"""AGV 车载 WPA（wifi）日志分析接口。

列出项目数据目录 ``wpa/`` 下的 WPA 日志文件、合并解析多个文件并返回时间轴 /
RSSI / 事件 / AP / 自动诊断结论，以及分页查看已脱敏的原始日志。解析逻辑见
``util.codec.wpa_log``。
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from util.codec import wpa_log
from util.core.projects import project_data_dir

wpa_router = APIRouter(prefix="/wpa", tags=["wpa"])

_lock = threading.RLock()
_cache: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()
_MAX_CACHE = 4


def _wpa_dir() -> Path:
    directory = project_data_dir() / "wpa"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TB"


def _safe_wpa_file(filename: str) -> Path:
    name = (filename or "").strip()
    if (
        not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or Path(name).name != name
    ):
        raise HTTPException(status_code=400, detail="非法文件名")
    directory = _wpa_dir().resolve()
    path = (directory / name).resolve()
    if path.parent != directory:
        raise HTTPException(status_code=400, detail="非法文件路径")
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"文件不存在: {name}")
    return path


@wpa_router.get("/files")
def list_wpa_files() -> dict[str, Any]:
    """列出 wpa 目录下的 WPA 日志文件（最新在前）。"""
    directory = _wpa_dir()
    entries: list[dict[str, Any]] = []
    for f in directory.iterdir():
        if not f.is_file() or f.name.endswith(".part"):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        meta = wpa_log.filename_meta(f.name)
        entries.append({
            "filename": f.name,
            "size": st.st_size,
            "size_str": _format_size(st.st_size),
            "mtime_ms": st.st_mtime * 1000.0,
            "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "carid": meta["carid"],
            "date_text": meta["date_text"],
            "time_text": meta["time_text"],
            "start_ms": meta["start_ms"],
            "is_wpa": bool(meta["start_ms"]) or f.name.lower().startswith("wpa_"),
        })
    entries.sort(
        key=lambda e: (e.get("start_ms") or e.get("mtime_ms") or 0),
        reverse=True,
    )
    return {
        "directory": str(directory),
        "count": len(entries),
        "total_size": sum(e["size"] for e in entries),
        "total_size_str": _format_size(sum(e["size"] for e in entries)),
        "files": entries,
    }


@wpa_router.post("/analyze")
def analyze_wpa_logs(payload: dict = Body(...)) -> dict[str, Any]:
    """合并解析选中的 WPA 日志文件，返回总览、时间轴、RSSI、事件与诊断结论。"""
    filenames = payload.get("filenames") if isinstance(payload, dict) else None
    if not isinstance(filenames, list) or not filenames:
        raise HTTPException(status_code=400, detail="请选择至少一个 WPA 日志文件")
    names: list[str] = []
    for item in filenames:
        name = str(item or "")
        if name not in names:
            names.append(name)

    paths = [_safe_wpa_file(name) for name in names]
    sig = tuple(
        sorted(
            (p.name, p.stat().st_size, p.stat().st_mtime_ns)
            for p in paths
        )
    )
    with _lock:
        cached = _cache.get(sig)
        if cached is not None:
            _cache.move_to_end(sig)
            return cached
    try:
        result = wpa_log.parse_wpa_logs(paths)
    except wpa_log.WpaLogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"解析 WPA 日志失败: {e}")
    with _lock:
        _cache[sig] = result
        _cache.move_to_end(sig)
        while len(_cache) > _MAX_CACHE:
            _cache.popitem(last=False)
    return result


@wpa_router.get("/raw")
def get_wpa_raw(
    filename: str = Query(..., description="WPA 日志文件名"),
    search: str = Query("", description="关键词过滤（不区分大小写）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(200, ge=1, le=500),
    around_line: int | None = Query(None, description="定位到指定行号附近"),
) -> dict[str, Any]:
    """分页查看已脱敏的 WPA 原始日志。"""
    path = _safe_wpa_file(filename)
    try:
        return wpa_log.read_raw_lines(
            path,
            filename=path.name,
            search=search,
            page=page,
            page_size=page_size,
            around_line=around_line,
        )
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"读取文件失败: {e}")