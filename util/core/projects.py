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
import shutil
import uuid
from pathlib import Path

import toml

from util.core.config import APP_ROOT, CFG_PATH, cfg, register_save_hook
from util.core.paths import DATA_DIR, UTIL_DIR

PROJECTS_DIR = Path(APP_ROOT) / "projects"
INDEX_PATH = PROJECTS_DIR / "index.json"
DEFAULT_PROJECT_NAME = "默认项目"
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
    for path, empty in (
        ("rcms.password", ""),
        ("EXMQ.password", ""),
        ("agv.passwords", []),
        ("ai.api_key", ""),
        ("user_script.api_key", ""),
        ("admin.allowed_hosts", []),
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
    return {"current": entry, "switched": True, "restart_required": True}


register_save_hook(sync_active_config)