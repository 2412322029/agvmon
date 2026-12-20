"""海康 AGV RCD 日志(.hiklog)查看接口。

支持上传/管理日志、文件概览、topic 列表、诊断摘要，以及按 topic 分页查看与
导出 CSV。解析逻辑见 ``util.codec.rcd_log``。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from util.codec import rcd_log
from util.core.projects import project_data_dir

rcd_router = APIRouter(prefix="/rcd", tags=["rcd"])

_LEGACY_DATA_DIR = Path(__file__).parent.parent.parent / "util" / "data" / "rcd_log"
DATA_DIR = project_data_dir() / "rcd_log"
DATA_DIR.mkdir(parents=True, exist_ok=True)
if _LEGACY_DATA_DIR.is_dir():
    for _f in _LEGACY_DATA_DIR.iterdir():
        if _f.is_file():
            _dest = DATA_DIR / _f.name
            if not _dest.exists():
                shutil.move(str(_f), str(_dest))

_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_upload_lock = threading.Lock()
_hash_cache: dict[Path, tuple[int, int, str]] = {}
# 统一后的 RCD 日志目录（上传、小车下载、目录导入都存这里）
LEGACY_DOWNLOAD_DIR = project_data_dir() / "rcd"
RCD_DOWNLOAD_DIR = DATA_DIR


def _download_id(name: str) -> str:
    return hashlib.md5(f"rcd-download:{name}".encode("utf-8")).hexdigest()[:12]


def _display_name(filename: str) -> str:
    if "__" in filename:
        prefix, _, rest = filename.partition("__")
        if _ID_RE.fullmatch(prefix):
            return rest
    return filename


def _iter_library_files():
    """遍历统一 RCD 目录中的文件，返回 (id, 显示名, 路径)。

    同时兼容 ``<id>__<原名>``（查看器上传）和原始文件名（小车下载 / 目录导入）。
    """
    if not DATA_DIR.is_dir():
        return
    for f in sorted(DATA_DIR.iterdir(), key=lambda x: x.name):
        if not f.is_file() or f.name.endswith(".part"):
            continue
        if "__" in f.name:
            prefix, _, rest = f.name.partition("__")
            if _ID_RE.fullmatch(prefix):
                yield prefix, rest, f
                continue
        yield _download_id(f.name), f.name, f


def _iter_download_files():
    for file_id, _name, f in _iter_library_files():
        yield file_id, f


def find_rcd_library_file(
    *,
    name: str | None = None,
    digest: str | None = None,
    size: int | None = None,
) -> Path | None:
    """按显示名 / 内容在统一 RCD 目录中查找已有文件。"""
    candidates = list(_iter_library_files())
    if name is not None:
        for _fid, disp, f in candidates:
            if disp != name:
                continue
            try:
                st = f.stat()
                if size is not None and st.st_size != size:
                    continue
                if digest is not None and _file_sha256(f) != digest:
                    continue
                return f
            except OSError:
                continue
    if digest is not None:
        for _fid, _disp, f in candidates:
            try:
                st = f.stat()
                if size is not None and st.st_size != size:
                    continue
                if _file_sha256(f) == digest:
                    return f
            except OSError:
                continue
    return None


def _migrate_download_dir() -> None:
    """把旧的小车下载 RCD 目录 data/rcd 合并进统一 RCD 目录 data/rcd_log。"""
    legacy = LEGACY_DOWNLOAD_DIR
    if not legacy.is_dir():
        return
    try:
        files = [f for f in legacy.iterdir() if f.is_file() and not f.name.endswith(".part")]
    except OSError:
        return
    for f in files:
        try:
            name = _display_name(f.name)
            st = f.stat()
            digest = _file_sha256(f)
            dup = find_rcd_library_file(name=name, digest=digest, size=st.st_size)
            if dup is not None and dup.resolve() != f.resolve():
                f.unlink(missing_ok=True)
                continue
            target = DATA_DIR / f.name
            if target.exists():
                if target.stat().st_size == st.st_size and _file_sha256(target) == digest:
                    f.unlink(missing_ok=True)
                    continue
                target = DATA_DIR / f"{uuid.uuid4().hex[:12]}__{name}"
            shutil.move(str(f), str(target))
            _hash_cache.pop(f, None)
        except OSError:
            continue
    try:
        if legacy.is_dir() and not any(legacy.iterdir()):
            legacy.rmdir()
    except OSError:
        pass


class _RcdHandle:
    def __init__(self, file_id: str, path: Path):
        self.id = file_id
        self.path = path
        self.name = _display_name(path.name)
        self.lock = threading.RLock()
        self._log: rcd_log.RcdLog | None = None

    def get_log(self) -> rcd_log.RcdLog:
        if self._log is None:
            with self.lock:
                if self._log is None:
                    self._log = rcd_log.load(self.path)
                    _trim_handles(self.id)
        return self._log


_handles: "OrderedDict[str, _RcdHandle]" = OrderedDict()
_MAX_HANDLES = 2
# 解压后的日志流常驻内存（10MB 压缩文件约 30MB+），多个大日志同时缓存会占用上百 MB
_MAX_CACHED_STREAM_BYTES = 48 << 20


def _trim_handles(keep_id: str | None = None) -> None:
    """按已加载日志流大小裁剪缓存，优先保留当前访问的句柄与最新的一项。"""
    while len(_handles) > 1:
        total = sum(
            int(h._log.stream_len) for h in _handles.values() if h._log is not None
        )
        if total <= _MAX_CACHED_STREAM_BYTES and len(_handles) <= _MAX_HANDLES:
            break
        victims = [fid for fid in _handles if fid != keep_id]
        if not victims:
            break
        _handles.pop(victims[0], None)


def _find_file(file_id: str) -> Path | None:
    if not _ID_RE.fullmatch(file_id or ""):
        return None
    for fid, _name, path in _iter_library_files():
        if fid == file_id:
            return path
    return None


def _get_handle(file_id: str) -> _RcdHandle:
    if file_id in _handles:
        _handles.move_to_end(file_id)
        return _handles[file_id]
    path = _find_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="RCD 日志不存在或已被删除，请重新上传")
    while len(_handles) >= _MAX_HANDLES:
        _, old = _handles.popitem(last=False)
    handle = _RcdHandle(file_id, path)
    _handles[file_id] = handle
    _trim_handles(file_id)
    return handle


def find_rcd_file(file_id: str) -> Path | None:
    """按统一文件 id 查找 RCD 文件（上传目录或小车下载目录）。"""
    return _find_file(file_id)


def import_rcd_path(path: Path, name: str | None = None) -> dict:
    """把外部 RCD 文件（如诊断包内的 rcd 日志）导入统一 RCD 文件库。"""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError("RCD 文件不存在")
    safe = _safe_filename(name or path.name)
    size = path.stat().st_size
    digest = _file_sha256(path)
    with _upload_lock:
        dup = _find_duplicate(DATA_DIR, digest, size)
        if dup is not None:
            return {
                "id": dup["id"],
                "name": dup["name"],
                "size": dup["size"],
                "duplicated": True,
            }
        file_id = uuid.uuid4().hex[:12]
        final = DATA_DIR / f"{file_id}__{safe}"
        shutil.copyfile(path, final)
    return {"id": file_id, "name": safe, "size": size, "duplicated": False}


def _safe_filename(name: str) -> str:
    name = Path(name or "rcd.hiklog").name
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "rcd.hiklog"
    if len(name) > 100:
        name = name[-100:]
    return name


def _file_sha256(path: Path) -> str:
    st = path.stat()
    cached = _hash_cache.get(path)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    digest = h.hexdigest()
    if len(_hash_cache) > 512:
        _hash_cache.clear()
    _hash_cache[path] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _find_duplicate(directory: Path, digest: str, size: int) -> dict | None:
    matches = []
    candidates: list[tuple[Path, str, str]] = []
    for f in directory.iterdir() if directory.is_dir() else []:
        if not f.is_file() or f.name.endswith(".part"):
            continue
        file_id = _download_id(f.name)
        name = f.name
        if "__" in f.name:
            prefix, _, rest = f.name.partition("__")
            if _ID_RE.fullmatch(prefix):
                file_id, name = prefix, rest
        candidates.append((f, file_id, name))
    for f, file_id, name in candidates:
        try:
            st = f.stat()
            if st.st_size != size or _file_sha256(f) != digest:
                continue
        except OSError:
            continue
        matches.append((st.st_mtime_ns, file_id, f, name, st))
    if not matches:
        return None
    matches.sort(key=lambda x: (x[0], x[1]))
    _, file_id, _, name, st = matches[0]
    return {"id": file_id, "name": name, "size": st.st_size, "mtime": st.st_mtime}


def _dedupe_dir(directory: Path, handles: dict) -> None:
    with _upload_lock:
        files = []
        for f in directory.glob("*__*"):
            if f.name.endswith(".part"):
                continue
            file_id = f.name.split("__", 1)[0]
            if not _ID_RE.fullmatch(file_id):
                continue
            try:
                files.append((f.stat().st_mtime_ns, file_id, f))
            except OSError:
                continue
        files.sort(key=lambda x: (x[0], x[1]))
        seen: dict[tuple[int, str], Path] = {}
        for _, file_id, f in files:
            try:
                st = f.stat()
                key = (st.st_size, _file_sha256(f))
            except OSError:
                continue
            if key in seen:
                handles.pop(file_id, None)
                f.unlink(missing_ok=True)
                _hash_cache.pop(f, None)
            else:
                seen[key] = f


_migrate_download_dir()


def _resolve_topic(log: rcd_log.RcdLog, spec: str) -> rcd_log.Schema:
    try:
        sid = int(spec, 0)
    except ValueError:
        sid = None
    if sid is not None:
        if sid not in log.schemas:
            raise HTTPException(status_code=404, detail=f"未知 topic id: {spec}")
        return log.schemas[sid]
    matches = log.schemas_by_name(spec)
    if not matches:
        matches = [s for s in log.schemas.values() if spec.lower() in s.name.lower()]
    if not matches:
        raise HTTPException(status_code=404, detail=f"找不到 topic: {spec}")
    if len(matches) > 1:
        lst = ", ".join(f"0x{s.id:04x}({s.name}, {s.size}B)" for s in matches[:12])
        raise HTTPException(status_code=400, detail=f"topic 名不唯一: {spec} -> {lst}，请改用 topic id")
    return matches[0]


def _load_log(file_id: str) -> tuple[_RcdHandle, rcd_log.RcdLog]:
    handle = _get_handle(file_id)
    try:
        return handle, handle.get_log()
    except rcd_log.RcdLogError as e:
        raise HTTPException(status_code=400, detail=f"解析 RCD 日志失败：{e}")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析 RCD 日志失败：{e}")


# --------------------------------------------------------------------------- #
# 文件管理
# --------------------------------------------------------------------------- #

@rcd_router.post("/upload")
async def rcd_upload(file: UploadFile = File(...)):
    """上传 .hiklog 格式的 RCD 日志，自动校验与去重，返回文件 id。"""
    original = Path(file.filename or "rcd.hiklog").name
    if not original.lower().endswith(".hiklog"):
        raise HTTPException(status_code=400, detail="只支持 .hiklog 格式的 RCD 日志文件")
    file_id = uuid.uuid4().hex[:12]
    safe = _safe_filename(original)
    tmp = DATA_DIR / f"{file_id}__.part"
    size = 0
    hasher = hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = await file.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
        try:
            kind = rcd_log.detect_type(tmp)
        except rcd_log.RcdLogError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if kind != "rcd":
            raise HTTPException(
                status_code=400,
                detail="该文件是激光日志(.hiklog)，请在「HK 地图 → 日志回放」中上传",
            )
        digest = hasher.hexdigest()
        with _upload_lock:
            dup = _find_duplicate(DATA_DIR, digest, size)
            if dup is not None:
                tmp.unlink(missing_ok=True)
                return {
                    "id": dup["id"],
                    "name": dup["name"],
                    "size": dup["size"],
                    "duplicated": True,
                }
            final = DATA_DIR / f"{file_id}__{safe}"
            tmp.replace(final)
    except HTTPException:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"保存文件失败：{e}")
    return {"id": file_id, "name": original, "size": size, "duplicated": False}


@rcd_router.get("/files")
def rcd_files():
    """RCD 日志列表（统一目录，按修改时间倒序）。"""
    _migrate_download_dir()
    _dedupe_dir(DATA_DIR, _handles)
    items = []
    seen_keys: set[tuple[str, int]] = set()
    for file_id, name, f in _iter_library_files():
        try:
            st = f.stat()
        except OSError:
            continue
        if (name, st.st_size) in seen_keys:
            continue
        seen_keys.add((name, st.st_size))
        items.append({
            "id": file_id,
            "name": name,
            "size": st.st_size,
            "mtime": st.st_mtime,
            "source": "local",
            "source_label": "",
        })
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"files": items}


@rcd_router.get("/files/{file_id}/download")
def rcd_download(file_id: str):
    if not _ID_RE.fullmatch(file_id or ""):
        raise HTTPException(status_code=400, detail="无效的文件 id")
    path = _find_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="RCD 日志不存在")
    return FileResponse(path, filename=_display_name(path.name), media_type="application/octet-stream")


@rcd_router.delete("/files/{file_id}")
def rcd_delete(file_id: str):
    if not _ID_RE.fullmatch(file_id or ""):
        raise HTTPException(status_code=400, detail="无效的文件 id")
    _handles.pop(file_id, None)
    path = _find_file(file_id)
    if path is None:
        raise HTTPException(status_code=404, detail="RCD 日志不存在")
    path.unlink(missing_ok=True)
    return {"deleted": True, "id": file_id}


# --------------------------------------------------------------------------- #
# 内容查看
# --------------------------------------------------------------------------- #

@rcd_router.get("/{file_id}/info")
def rcd_info(file_id: str):
    handle, log = _load_log(file_id)
    try:
        data = log.info()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"读取日志概览失败：{e}")
    try:
        st = handle.path.stat()
        data.update(
            {
                "id": handle.id,
                "name": handle.name,
                "size": st.st_size,
                "mtime": st.st_mtime,
            }
        )
    except OSError:
        pass
    return data


@rcd_router.get("/{file_id}/topics")
def rcd_topics(file_id: str):
    _handle, log = _load_log(file_id)
    try:
        return {"topics": log.topics()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"读取 topic 列表失败：{e}")


@rcd_router.get("/{file_id}/checks")
def rcd_checks(file_id: str):
    """按《RCD 日志解析说明书》执行设备自检（电机、地码、RCU、定位、运动、感知）。"""
    _handle, log = _load_log(file_id)
    try:
        return log.manual_checks()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"执行说明书自检失败：{e}")


@rcd_router.get("/{file_id}/diagnose")
def rcd_diagnose(file_id: str):
    _handle, log = _load_log(file_id)
    try:
        return log.diagnose()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"生成诊断摘要失败：{e}")


@rcd_router.get("/{file_id}/topics/{topic_id}/rows")
def rcd_topic_rows(
    file_id: str,
    topic_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    order: str = Query("asc", pattern="^(asc|desc)$"),
    translate: bool = Query(False, description="附带字段值的中文含义翻译"),
):
    _handle, log = _load_log(file_id)
    schema = _resolve_topic(log, topic_id)
    try:
        return log.rows_page(
            schema.id, offset=offset, limit=limit, order=order, translate=translate
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"读取 topic 数据失败：{e}")


@rcd_router.get("/{file_id}/fields")
def rcd_fields(
    file_id: str,
    keyword: str | None = Query(None, description="按字段名/中文说明/模块过滤（空格分隔多关键字）"),
    numeric_only: bool = Query(True, description="只返回可做数值分析的字段"),
):
    """当前日志中可映射的字段目录与数据分析预设。"""
    _handle, log = _load_log(file_id)
    try:
        return log.field_catalog(keyword=keyword, numeric_only=numeric_only)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"生成字段目录失败：{e}")


@rcd_router.get("/{file_id}/timeline")
def rcd_timeline(
    file_id: str,
    module: str | None = Query(None, description="模块名筛选"),
    level: str | None = Query(None, pattern="^(normal|alarm|error)$"),
    keyword: str | None = Query(None, description="关键字筛选"),
    topic_id: int | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
):
    """基于字段映射生成状态变化时间线（值变化事件）。"""
    _handle, log = _load_log(file_id)
    try:
        return log.timeline_page(
            module=module,
            level=level or None,
            keyword=keyword,
            topic_id=topic_id,
            offset=offset,
            limit=limit,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"生成时间线失败：{e}")


@rcd_router.post("/{file_id}/chart")
def rcd_chart(file_id: str, payload: dict = Body(...)):
    """按字段返回曲线图数据，支持时间范围与降采样。"""
    _handle, log = _load_log(file_id)
    fields = payload.get("fields")
    try:
        max_points = payload.get("max_points", 3000)
        max_points = 3000 if max_points is None else int(max_points)
        if payload.get("xy") is not None:
            return log.xy_chart_data(payload.get("xy"), max_points=max_points)
        if fields is None:
            raise ValueError("请提供图表字段或 XY 轨迹")
        start = payload.get("start")
        end = payload.get("end")
        start = None if start is None else float(start)
        end = None if end is None else float(end)
        if start is not None and end is not None and end <= start:
            raise ValueError("结束时间必须大于开始时间")
        return log.chart_data(fields, start=start, end=end, max_points=max_points)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=f"未知 topic id: {e}")
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"生成图表数据失败：{e}")


@rcd_router.get("/{file_id}/analysis")
def rcd_analysis(
    file_id: str,
    func_name: str = Query(
        "数据统计", alias="func", description="数据统计 / 过载检测 / 积分过流"
    ),
    title: str | None = Query(None, description="字段标题（如 linear1_mot_act_cur）"),
    topic_id: int | None = Query(None),
    label: str | None = Query(None),
    threshold: float | None = Query(None, description="过载/积分阈值"),
    interval: float | None = Query(None, ge=0, description="积分采样间隔（秒）"),
    preset: str | None = Query(None, description="config.json 中的分析预设名"),
):
    """对指定字段执行数据统计、过载检测或积分过流分析。"""
    _handle, log = _load_log(file_id)
    try:
        return log.analyze_field(
            func=func_name,
            title=title,
            topic_id=topic_id,
            label=label,
            threshold=threshold,
            interval=interval,
            preset=preset,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=f"未知 topic id: {e}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"数据分析失败：{e}")


@rcd_router.get("/{file_id}/topics/{topic_id}/export")
def rcd_topic_export(file_id: str, topic_id: str):
    _handle, log = _load_log(file_id)
    schema = _resolve_topic(log, topic_id)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"rcd_{schema.name}_{schema.id:04x}")
    return StreamingResponse(
        log.iter_csv(schema.id),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}.csv"'},
    )