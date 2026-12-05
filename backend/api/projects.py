"""项目级配置接口：列出、新建、切换项目。

每个项目对应一份完整 config.toml；切换项目会用目标项目的配置替换活动配置。
列表对局域网公开（只含项目名等非敏感信息）；新建、切换与重启、改配置同级，
仅允许本机或 [admin] 白名单来源调用。
"""

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from util.core import projects as project_store
from util.core.access import can_manage
from util.core.realtime_keys import (
    clear_all_project_keys,
    clear_project_realtime,
    project_tag,
    refresh_project_tag,
    stop_project_source,
)

projects_router = APIRouter(
    prefix="/projects",
    tags=["projects"],
)


def _can_admin(request: Request) -> bool:
    client_host = request.client.host if request.client else None
    return can_manage(client_host, request.headers)


def _require_admin(request: Request) -> None:
    if not _can_admin(request):
        raise HTTPException(
            status_code=403,
            detail="项目管理仅允许本机或白名单 IP 调用",
        )


class CreateProjectBody(BaseModel):
    name: str = Field(..., description="项目名称")


class SwitchProjectBody(BaseModel):
    id: str | None = Field(None, description="项目 id")
    name: str | None = Field(None, description="项目名称（与 id 二选一）")


class DeleteProjectBody(BaseModel):
    id: str | None = Field(None, description="项目 id")
    name: str | None = Field(None, description="项目名称（与 id 二选一）")


class CleanupProjectBody(BaseModel):
    path: str = Field(..., description="项目目录内的相对路径")


def _payload(**extra) -> dict:
    return {"message": "success", **project_store.project_list(), **extra}


def _realtime_rdstag() -> str:
    """当前活动配置对应的实时数据 Redis 第一层前缀（项目 id）。"""
    return project_tag()


def _stop_realtime_source() -> None:
    """在旧配置下停止实时数据进程，避免它继续用旧项目参数写 Redis。"""
    try:
        from backend.api.rcmsapi import ensure_realtime_stopped

        ensure_realtime_stopped()
    except Exception:
        pass


@projects_router.get("")
def list_projects(request: Request):
    """列出项目、当前项目与是否需要首次初始化引导。

    列表对局域网公开，只含项目名等非敏感信息；能否新建/切换由 ``can_manage``
    告知前端，非白名单来源仍可看到项目名称。
    """
    return _payload(can_manage=_can_admin(request))


@projects_router.post("/create")
def create_project(request: Request, body: CreateProjectBody):
    """新建项目并立即切换过去（新项目等待首次初始化引导）。"""
    _require_admin(request)
    try:
        created = project_store.create_project(body.name)
        old_rdstag = _realtime_rdstag()
        _stop_realtime_source()
        project_store.switch_project(created["id"])
        refresh_project_tag()
        _stop_realtime_source()
        clear_project_realtime(old_rdstag)
        clear_project_realtime(_realtime_rdstag())
    except ValueError as e:
        return {"message": "error", "errors": [str(e)]}
    return _payload(created=created, restart_required=True)


@projects_router.post("/switch")
def switch_project(request: Request, body: SwitchProjectBody):
    """切换项目：用目标项目的 config.toml 替换活动配置。"""
    _require_admin(request)
    ident = (body.id or body.name or "").strip()
    if not ident:
        return {"message": "error", "errors": ["缺少项目 id 或名称"]}
    entry = project_store.find_project(ident)
    if entry is None:
        return {"message": "error", "errors": ["项目不存在"]}
    changed = entry["id"] != project_store.current_project_id()
    old_rdstag = _realtime_rdstag() if changed else None
    try:
        if changed:
            _stop_realtime_source()
        result = project_store.switch_project(ident)
        if changed:
            refresh_project_tag()
            # 目标项目可能残留上次的实时进程/快照，切过去后再按新项目 id 清一次
            _stop_realtime_source()
            clear_project_realtime(old_rdstag)
            clear_project_realtime(_realtime_rdstag())
    except ValueError as e:
        return {"message": "error", "errors": [str(e)]}
    return _payload(restart_required=result["restart_required"], switched=result["switched"])


@projects_router.get("/storage")
def project_storage(request: Request, refresh: bool = Query(False)):
    """各项目目录的存储占用（按 config / cache / data / other 拆分）。"""
    _require_admin(request)
    return {"message": "success", **project_store.project_storage(refresh=refresh)}


@projects_router.post("/delete")
def delete_project(request: Request, body: DeleteProjectBody):
    """删除项目：移除项目目录、索引项与对应的 Redis 数据。"""
    _require_admin(request)
    ident = (body.id or body.name or "").strip()
    if not ident:
        return {"message": "error", "errors": ["缺少项目 id 或名称"]}
    entry = project_store.find_project(ident)
    if entry is None:
        return {"message": "error", "errors": ["项目不存在"]}
    try:
        deleted = project_store.delete_project(entry["id"])
    except ValueError as e:
        return {"message": "error", "errors": [str(e)]}
    stop_project_source(entry["id"])
    cleared = clear_all_project_keys(entry["id"])
    return _payload(deleted=deleted, redis_keys_deleted=cleared)


@projects_router.get("/{project_id}/files")
def project_files(request: Request, project_id: str, path: str = Query("")):
    """列出项目目录某一层的文件/子目录，用于逐层清理。"""
    _require_admin(request)
    try:
        data = project_store.project_entries(project_id, path)
    except ValueError as e:
        return {"message": "error", "errors": [str(e)]}
    return {"message": "success", **data}


@projects_router.post("/{project_id}/cleanup")
def cleanup_project(request: Request, project_id: str, body: CleanupProjectBody):
    """删除项目目录内的单个文件或子目录。"""
    _require_admin(request)
    try:
        result = project_store.delete_project_entry(project_id, body.path)
    except ValueError as e:
        return {"message": "error", "errors": [str(e)]}
    return {"message": "success", **result}