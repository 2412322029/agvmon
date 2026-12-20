"""项目级配置：一个项目一份 config.toml，切换项目时替换活动配置。

目录结构（与活动 config.toml 同级，位于运行时数据根目录）：:

    projects/
        index.json          # 项目索引与当前项目 id
        <project-id>/
            config.toml     # 该项目保存的完整配置
            cache/          # 该项目的地图/拓扑等缓存
            data/           # 该项目的日志、异常库等运行数据

活动配置仍是 ``APP_ROOT/config.toml``（所有既有代码都通过 ``CFG_PATH`` 读取）。
切换项目 = 把目标项目的 config.toml 复制到该路径，并让 cfg 重新加载。
Redis 连接、实时数据进程、监听端口等启动期资源不会热切换，界面会提示重启。
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import time
import uuid
from pathlib import Path

import toml

from util.core.config import APP_ROOT, CFG_PATH, cfg, register_save_hook
from util.core.paths import DATA_DIR, UTIL_DIR

PROJECTS_DIR = Path(APP_ROOT) / "projects"
INDEX_PATH = PROJECTS_DIR / "index.json"
DEFAULT_PROJECT_NAME = "默认项目"
_TEMPLATE_PATH = Path(UTIL_DIR) / "config.example.toml"
if not _TEMPLATE_PATH.exists():
    _TEMPLATE_PATH = Path(UTIL_DIR) / "config.toml"

CACHE_DIR_NAME = "cache"
DATA_DIR_NAME = "data"


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _project_file(project_id: str) -> Path:
    return PROJECTS_DIR / project_id / "config.toml"


def _read_toml(path: Path) -> dict:
    try:
        return toml.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _is_initialized(path: Path) -> bool:
    project = _read_toml(path).get("project")
    return bool(isinstance(project, dict) and project.get("initialized"))


def _load_index() -> dict:
    try:
        data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_index(index: dict) -> None:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INDEX_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(INDEX_PATH)


def _entry_name(entry: dict) -> str:
    return str(entry.get("name") or entry.get("id") or "").strip()


def ensure_projects() -> dict:
    """确保项目索引存在；首次运行时把当前活动配置保存为第一个项目。幂等。"""
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    index = _load_index()
    raw = index.get("projects")
    projects = raw if isinstance(raw, list) else []
    valid = [
        p for p in projects
        if isinstance(p, dict) and p.get("id") and _project_file(str(p["id"])).exists()
    ]
    if valid and any(p["id"] == index.get("current_id") for p in valid):
        index["projects"] = valid
        return index

    # 首次启用（或索引损坏）：把当前 config.toml 作为当前项目保存下来
    name = str(cfg.get("project.name") or "").strip() or DEFAULT_PROJECT_NAME
    changed = False
    if cfg.get("project.name") is None:
        cfg.set("project.name", name)
        changed = True
    if cfg.get("project.initialized") is None:
        cfg.set("project.initialized", False)
        changed = True
    if changed:
        cfg.save()
        cfg.reload()

    project_id = uuid.uuid4().hex[:12]
    target = _project_file(project_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(CFG_PATH, target)
    entry = {"id": project_id, "name": name, "created_at": _now()}
    index = {
        "version": 1,
        "current_id": project_id,
        "projects": valid + [entry],
    }
    _save_index(index)
    return index


def current_project() -> dict | None:
    index = ensure_projects()
    current_id = index.get("current_id")
    return next((p for p in index.get("projects", []) if p.get("id") == current_id), None)


def find_project(ident: str) -> dict | None:
    """按 id 或名称查找项目索引项。"""
    ident = str(ident or "").strip()
    if not ident:
        return None
    index = ensure_projects()
    return next(
        (
            p for p in index.get("projects", [])
            if ident in (str(p.get("id")), _entry_name(p))
        ),
        None,
    )


def project_list() -> dict:
    """设置页/项目页使用的项目列表，附带首次初始化状态。"""
    index = ensure_projects()
    items = []
    for entry in index.get("projects", []):
        path = _project_file(str(entry["id"]))
        items.append({
            "id": entry["id"],
            "name": _entry_name(entry),
            "initialized": _is_initialized(path),
            "current": entry["id"] == index.get("current_id"),
            "created_at": entry.get("created_at"),
        })
    current = next((item for item in items if item["current"]), None)
    return {
        "current": current,
        "projects": items,
        "needs_setup": bool(current and not current["initialized"]),
    }


def project_dir(project_id: str) -> Path:
    return PROJECTS_DIR / project_id


def current_project_id() -> str | None:
    """当前项目 id；索引缺失时先初始化项目。"""
    index = _load_index()
    current_id = str(index.get("current_id") or "")
    if current_id and _project_file(current_id).exists():
        return current_id
    index = ensure_projects()
    current_id = str(index.get("current_id") or "")
    return current_id or None


def cache_root() -> Path:
    """当前项目的缓存根目录。"""
    project_id = current_project_id()
    path = project_dir(project_id) / CACHE_DIR_NAME if project_id else Path(DATA_DIR) / CACHE_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def project_data_dir(project_id: str | None = None) -> Path:
    """当前项目的运行数据目录（日志、异常库、现场配置）。"""
    project_id = project_id or current_project_id()
    path = project_dir(project_id) / DATA_DIR_NAME if project_id else Path(DATA_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


_STORAGE_TTL_SECONDS = 30.0
_storage_cache: dict = {"at": 0.0, "data": None}

# data/ 下按日志类型归入“日志”统计的目录（其余仍计入“数据”）
PROJECT_LOG_DIRS: dict[str, str] = {
    "agvlog": "AGV 日志",
    "wcslog": "WCS 日志",
    "rcd_log": "RCD 日志",
    "evt": "EVT 日志",
    "sens": "SENS 日志",
    "lidar": "激光日志",
    "hk_laser": "激光回放日志",
    "slam_log": "SLAM 日志",
    "tdcl": "TDCL 日志",
    "wpa": "WPA 日志",
}


def _tree_size(path: Path) -> tuple[int, int]:
    """递归统计目录占用（字节, 文件数），跳过符号链接与读不到的项。"""
    total = files = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for item in entries:
                    try:
                        if item.is_symlink():
                            continue
                        if item.is_dir(follow_symlinks=False):
                            stack.append(Path(item.path))
                        elif item.is_file(follow_symlinks=False):
                            total += item.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


def _project_usage(root: Path) -> dict:
    """把一个项目目录拆成 config / cache / data / logs / other 的占用。"""
    buckets = {
        "config": {"bytes": 0, "files": 0},
        "cache": {"bytes": 0, "files": 0},
        "data": {"bytes": 0, "files": 0},
        "logs": {"bytes": 0, "files": 0},
        "other": {"bytes": 0, "files": 0},
    }
    try:
        with os.scandir(root) as entries:
            for item in entries:
                key = {"config.toml": "config", "cache": "cache", "data": "data"}.get(
                    item.name, "other"
                )
                try:
                    if item.is_dir(follow_symlinks=False):
                        size, files = _tree_size(Path(item.path))
                        if key == "data":
                            # data/ 下各日志类型目录（AGV / WCS / RCD / EVT / SENS / 激光 / WPA 等）统计到“日志”
                            log_size = log_files = 0
                            for name in PROJECT_LOG_DIRS:
                                log_path = Path(item.path) / name
                                if log_path.is_dir() and not log_path.is_symlink():
                                    size_part, files_part = _tree_size(log_path)
                                    log_size += size_part
                                    log_files += files_part
                            log_size = min(log_size, size)
                            log_files = min(log_files, files)
                            buckets["logs"]["bytes"] += log_size
                            buckets["logs"]["files"] += log_files
                            size -= log_size
                            files -= log_files
                    elif item.is_file(follow_symlinks=False):
                        size, files = item.stat(follow_symlinks=False).st_size, 1
                    else:
                        size, files = 0, 0
                except OSError:
                    size, files = 0, 0
                buckets[key]["bytes"] += size
                buckets[key]["files"] += files
    except OSError:
        pass
    return buckets


def project_storage(refresh: bool = False) -> dict:
    """各项目目录的存储占用，按 config / cache / data / logs / other 拆分。"""
    now = time.monotonic()
    cached = _storage_cache.get("data")
    if not refresh and cached and now - float(_storage_cache.get("at") or 0) < _STORAGE_TTL_SECONDS:
        return cached

    index = ensure_projects()
    items = []
    for entry in index.get("projects", []):
        project_id = str(entry["id"])
        parts = _project_usage(project_dir(project_id))
        total_bytes = sum(part["bytes"] for part in parts.values())
        total_files = sum(part["files"] for part in parts.values())
        items.append({
            "id": project_id,
            "name": _entry_name(entry),
            "current": project_id == index.get("current_id"),
            "total_bytes": total_bytes,
            "total_files": total_files,
            "parts": parts,
        })

    data = {
        "projects": items,
        "total_bytes": sum(item["total_bytes"] for item in items),
        "generated_at": _now(),
    }
    _storage_cache["at"] = now
    _storage_cache["data"] = data
    return data


def invalidate_storage_cache() -> None:
    _storage_cache["data"] = None
    _storage_cache["at"] = 0.0


def _project_entry_path(project_id: str, rel_path: str, must_exist: bool = True):
    """把项目内相对路径解析成绝对路径，并校验不越出项目目录。"""
    entry = find_project(project_id)
    if entry is None:
        raise ValueError("项目不存在")
    root = project_dir(str(entry["id"])).resolve()
    if not root.is_dir():
        raise ValueError("项目目录不存在")

    raw = str(rel_path or "").replace("\\", "/").strip().strip("/")
    if raw and (Path(raw).is_absolute() or Path(raw).drive):
        raise ValueError("非法路径")
    parts = [p for p in raw.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError("非法路径")
    raw = "/".join(parts)

    path = root / raw if raw else root
    if must_exist and not path.exists() and not path.is_symlink():
        raise ValueError("路径不存在")
    if path != root:
        parent = path.parent.resolve()
        if parent != root and root not in parent.parents:
            raise ValueError("路径不在项目目录内")
    return entry, root, path, raw


def project_entries(project_id: str, rel_path: str = "", limit: int = 500) -> dict:
    """列出项目目录某一层的子项，目录带递归大小，供详细清理使用。"""
    _, _, base, rel = _project_entry_path(project_id, rel_path)
    if not base.is_dir():
        raise ValueError("不是目录")

    entries = []
    try:
        with os.scandir(base) as items:
            for item in items:
                try:
                    is_link = item.is_symlink()
                    is_dir = item.is_dir(follow_symlinks=False)
                    stat = item.stat(follow_symlinks=False)
                    size, files = _tree_size(Path(item.path)) if is_dir else (stat.st_size, 1)
                except OSError:
                    continue
                child_rel = f"{rel}/{item.name}" if rel else item.name
                tag = ""
                if child_rel.startswith("data/"):
                    part = child_rel.split("/", 1)[1]
                    if part in PROJECT_LOG_DIRS and is_dir:
                        tag = PROJECT_LOG_DIRS[part]
                    elif part == "wcslog/logbak" and is_dir:
                        tag = "WCS 日志"
                elif child_rel == "data" and is_dir:
                    if any((Path(item.path) / n).is_dir() for n in PROJECT_LOG_DIRS):
                        tag = "含日志"
                entries.append({
                    "name": item.name,
                    "path": child_rel,
                    "type": "link" if is_link else ("dir" if is_dir else "file"),
                    "size": size,
                    "files": files,
                    "mtime": datetime.datetime.fromtimestamp(stat.st_mtime)
                    .astimezone()
                    .isoformat(timespec="seconds"),
                    "deletable": child_rel != "config.toml",
                    "tag": tag,
                })
    except OSError as e:
        raise ValueError(f"无法读取目录：{e}") from e

    entries.sort(key=lambda x: (x["type"] != "dir", -x["size"], x["name"].lower()))
    truncated = len(entries) > limit
    parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
    return {
        "path": rel,
        "parent": parent if rel else None,
        "entries": entries[:limit],
        "truncated": truncated,
        "limit": limit,
    }


def delete_project_entry(project_id: str, rel_path: str) -> dict:
    """删除项目内的单个文件/目录，返回释放的字节与文件数。"""
    _, _, path, rel = _project_entry_path(project_id, rel_path)
    if not rel:
        raise ValueError("不能删除项目根目录")
    if rel == "config.toml":
        raise ValueError("项目配置不能单独删除，请删除整个项目")
    try:
        if path.is_symlink():
            size, files = path.lstat().st_size, 1
            path.unlink()
        elif path.is_dir():
            size, files = _tree_size(path)
            shutil.rmtree(path)
        else:
            size, files = path.lstat().st_size, 1
            path.unlink()
    except OSError as e:
        raise ValueError(f"删除失败：{e}") from e

    invalidate_storage_cache()
    return {"path": rel, "freed_bytes": size, "freed_files": files}


def delete_project(ident: str) -> dict:
    """删除非当前项目：移除项目目录与索引项。当前项目必须先切换走。"""
    entry = find_project(ident)
    if entry is None:
        raise ValueError("项目不存在")
    index = _load_index()
    if entry["id"] == index.get("current_id"):
        raise ValueError("当前项目不能删除，请先切换到其他项目")

    root = PROJECTS_DIR.resolve()
    path = project_dir(str(entry["id"])).resolve()
    if path == root or root not in path.parents:
        raise ValueError("项目路径异常，已取消删除")

    if path.exists():
        shutil.rmtree(path)
    index["projects"] = [
        p for p in index.get("projects", []) if str(p.get("id")) != entry["id"]
    ]
    _save_index(index)
    invalidate_storage_cache()
    return {"id": str(entry["id"]), "name": _entry_name(entry)}


def sync_active_config(_config=None) -> None:
    """把活动 config.toml 的最新内容同步到当前项目文件。

    由 ``Config.save()`` 的钩子调用；索引尚未建立时静默跳过。项目名在设置页
    被修改后，索引里的显示名也一并更新。
    """
    index = _load_index()
    current_id = index.get("current_id")
    if not current_id:
        return
    target = _project_file(str(current_id))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(CFG_PATH, target)

    entry = next((p for p in index.get("projects", []) if p.get("id") == current_id), None)
    if entry is None:
        return
    name = str(cfg.get("project.name") or "").strip()
    if name and entry.get("name") != name:
        entry["name"] = name
        _save_index(index)


def _clear_path(data: dict, path: str, empty) -> None:
    keys = path.split(".")
    node = data
    for key in keys[:-1]:
        node = node.get(key)
        if not isinstance(node, dict):
            return
    if keys[-1] in node:
        node[keys[-1]] = empty


def create_project(name: str) -> dict:
    """按内置模板新建项目（初始化为空，等待首次引导填写）。

    新项目不会继承当前项目的账号密码；模板里自带的演示凭据也会清空，
    避免误连到别的现场。
    """
    name = str(name or "").strip()
    if not name:
        raise ValueError("项目名称不能为空")
    if len(name) > 64:
        raise ValueError("项目名称不能超过 64 个字符")

    index = ensure_projects()
    if any(_entry_name(p) == name for p in index.get("projects", [])):
        raise ValueError(f"项目「{name}」已存在")

    data = _read_toml(_TEMPLATE_PATH) if _TEMPLATE_PATH.exists() else {}
    if not all(isinstance(data.get(key), dict) for key in ("redis", "web", "rcms")):
        # 模板缺失时退回当前项目配置，绝不生成只有 [project] 的空配置
        current = current_project()
        fallback = _project_file(str(current["id"])) if current else None
        data = _read_toml(fallback) if fallback and fallback.exists() else {}
    if not all(isinstance(data.get(key), dict) for key in ("redis", "web", "rcms")):
        raise ValueError("配置模板缺失或不完整，无法创建项目")
    # 新项目不继承账号密码，但保留当前项目的管理白名单：远程管理员创建后还要继续
    # 完成初始化，白名单被清空会立刻失去改配置的权限（本机来源不受影响）。
    current_hosts = cfg.get("admin.allowed_hosts")
    if isinstance(current_hosts, list) and current_hosts:
        admin = data.get("admin")
        if not isinstance(admin, dict):
            admin = {}
            data["admin"] = admin
        admin["allowed_hosts"] = list(current_hosts)
    for path, empty in (
        ("rcms.password", ""),
        ("EXMQ.password", ""),
        ("agv.passwords", []),
        ("ai.api_key", ""),
        ("user_script.api_key", ""),
    ):
        _clear_path(data, path, empty)
    project = data.get("project")
    if not isinstance(project, dict):
        project = {}
        data["project"] = project
    project["name"] = name
    project["initialized"] = False

    project_id = uuid.uuid4().hex[:12]
    target = _project_file(project_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(toml.dumps(data), encoding="utf-8")

    index.setdefault("projects", []).append({
        "id": project_id,
        "name": name,
        "created_at": _now(),
    })
    _save_index(index)
    invalidate_storage_cache()
    return {"id": project_id, "name": name}


def switch_project(ident: str) -> dict:
    """切换到指定项目：先保存当前项目，再替换活动 config.toml 并重新加载。"""
    ident = str(ident or "").strip()
    if not ident:
        raise ValueError("缺少项目 id 或名称")

    index = ensure_projects()
    entry = next(
        (
            p for p in index.get("projects", [])
            if ident in (str(p.get("id")), _entry_name(p))
        ),
        None,
    )
    if entry is None:
        raise ValueError("项目不存在")
    if entry["id"] == index.get("current_id"):
        return {"current": entry, "switched": False, "restart_required": False}

    sync_active_config()  # 保留当前项目尚未保存到项目文件的改动
    source = _project_file(str(entry["id"]))
    if not source.exists():
        raise ValueError("项目配置文件缺失，无法切换")
    shutil.copyfile(source, CFG_PATH)
    index["current_id"] = entry["id"]
    _save_index(index)
    cfg.reload()
    try:
        from util.core.realtime_keys import refresh_project_tag

        refresh_project_tag()
    except Exception:
        pass
    return {"current": entry, "switched": True, "restart_required": True}


register_save_hook(sync_active_config)