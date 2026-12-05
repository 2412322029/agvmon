"""项目级配置接口：列出、新建、切换项目。

每个项目对应一份完整 config.toml；切换项目会用目标项目的配置替换活动配置。
这些操作与重启、改配置同级，仅允许本机或 [admin] 白名单来源调用。
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from util.core import projects as project_store
from util.core.access import can_manage

projects_router = APIRouter(
    prefix="/projects",
    tags=["projects"],
)


def _require_admin(request: Request) -> None:
    client_host = request.client.host if request.client else None
    if not can_manage(client_host, request.headers):
        raise HTTPException(
            status_code=403,
            detail="项目管理仅允许本机或白名单 IP 调用",
        )


class CreateProjectBody(BaseModel):
    name: str = Field(..., description="项目名称")


class SwitchProjectBody(BaseModel):
    id: str | None = Field(None, description="项目 id")
    name: str | None = Field(None, description="项目名称（与 id 二选一）")


def _payload(**extra) -> dict:
    return {"message": "success", **project_store.project_list(), **extra}


@projects_router.get("")
def list_projects(request: Request):
    """列出项目、当前项目与是否需要首次初始化引导。"""
    _require_admin(request)
    return _payload()


@projects_router.post("/create")
def create_project(request: Request, body: CreateProjectBody):
    """新建项目并立即切换过去（新项目等待首次初始化引导）。"""
    _require_admin(request)
    try:
        created = project_store.create_project(body.name)
        project_store.switch_project(created["id"])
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
    try:
        result = project_store.switch_project(ident)
    except ValueError as e:
        return {"message": "error", "errors": [str(e)]}
    return _payload(restart_required=result["restart_required"], switched=result["switched"])