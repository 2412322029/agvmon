from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.openapi.docs import (
    get_redoc_html,
    get_swagger_ui_html,
    get_swagger_ui_oauth2_redirect_html,
)
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.agvssh import agv_web_router
from backend.api.assistant import ai_router
from backend.api.gossip import gossip_router, websocket_gossip_endpoint
from backend.api.json_topology import json_topology_router
from backend.api.log_parser import log_parser_router
from backend.api.map_topology import map_topology_router
from backend.api.other import util_web_router, websocket_chat_endpoint
from backend.api.updater import update_router
from backend.api.rcmsapi import rcms_router
from backend.api.rcswebapi import rcs_web_router
from backend.api.startup import setup_startup_event
from backend.api.static_routes import (
    setup_404_handler,
    setup_root_route,
    setup_static_files,
)
from backend.api.tcp_client import tcp_client_router, websocket_tcp_client_endpoint
from backend.api.user_script import user_script_router
from backend.api.wcsapi import wcs_web_router
from backend.api.webshell import shell_router, websocket_shell_endpoint, websocket_shell_monitor
from backend.api.websocket import websocket_robot_status_endpoint
from util.core.config import cfg

# 创建FastAPI应用
app = FastAPI(
    title="AGV Monitor API",
    description="AGV机器人状态监控接口, RCS2000 web接口, WCS web接口, RCMS API, AGV SSH接口, 其他工具接口",
    docs_url=None,
    redoc_url=None,
)
static_dir = Path(__file__).parent.parent / "static"
static_dir.mkdir(parents=True, exist_ok=True)
# 自托管docs静态文件, 即使在离线、没有开放的互联网访问或在本地网络中也能继续工作
app.mount("/static", StaticFiles(directory=static_dir), name="static")
# 启用 Gzip 压缩，minimum_size 指定响应体超过多少字节才压缩
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    # 调用下一个中间件或路由处理函数
    response = await call_next(request)
    # 添加安全头
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=()"
    response.headers["Content-Security-Policy"] = (
        "script-src 'self' https: 'unsafe-inline' blob:; "
        "style-src 'self' https: 'unsafe-inline'; "
        "worker-src blob:; "
    )
    content_type = response.headers.get("content-type", "")
    if "javascript" in content_type or "css" in content_type or "image" in content_type:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"

    return response


# 添加CORS中间件支持
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 允许所有来源!
    allow_methods=["*"],  # 允许所有HTTP方法
)


# 自定义Swagger UI路由
@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui_html():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=app.title + " - Swagger UI",
        oauth2_redirect_url=app.swagger_ui_oauth2_redirect_url,
        swagger_js_url="/static/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger-ui.css",
    )


@app.get(app.swagger_ui_oauth2_redirect_url, include_in_schema=False)
async def swagger_ui_redirect():
    return get_swagger_ui_oauth2_redirect_html()


# 自定义ReDoc路由
@app.get("/redoc", include_in_schema=False)
async def redoc_html():
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title=app.title + " - ReDoc",
        redoc_js_url="/static/redoc.standalone.js",
    )


@app.get("/favicon.ico")
async def root():
    return FileResponse(Path(__file__).parent.parent / "web" / "dist" / "favicon.ico")


# 配置静态文件服务
setup_static_files(app)

# 配置根路径路由
setup_root_route(app)

# 配置404错误处理
setup_404_handler(app)

# 配置启动事件
setup_startup_event(app)

# 包含RcsWebApi路由
app.include_router(rcs_web_router, prefix="/api")

# 包含AgvWebApi路由
app.include_router(agv_web_router, prefix="/api")

# 包含RcmsApi路由
app.include_router(rcms_router, prefix="/api")

# 包含UtilWebApi路由
app.include_router(util_web_router, prefix="/api")

# 包含WcsApi路由
app.include_router(wcs_web_router, prefix="/api")

# 包含LogParserApi路由
app.include_router(log_parser_router, prefix="/api")

# 包含GossipApi路由
app.include_router(gossip_router, prefix="/api")

# 包含拓扑地图（MapCfg XML）路由
app.include_router(map_topology_router, prefix="/api")

# 包含 RCS2000 拓扑地图 JSON 路由
app.include_router(json_topology_router, prefix="/api")

# 包含UpdateApi路由
app.include_router(update_router, prefix="/api")

# 包含WebShell REST路由
app.include_router(shell_router)

# 包含TCP客户端（调试工具）REST路由 — 页面位于 管理 → TCP 客户端
app.include_router(tcp_client_router, prefix="/api")

# 包含用户自定义 Lua 脚本（沙箱执行）REST路由 — 默认仅本机可调用
app.include_router(user_script_router, prefix="/api")

# 包含 AI 助手路由 — 默认仅本机可调用，工具目录复用上面的全部 /api 接口
app.include_router(ai_router, prefix="/api")

# 设置WebSocket路由
@app.websocket("/ws/robot-status")
async def websocket_robot_status(websocket: WebSocket):
    """机器人状态WebSocket接口"""
    rdstag = cfg.get_with_reload("rcms.host").split("://")[1].replace(":", "-")
    await websocket_robot_status_endpoint(websocket, rdstag)


@app.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket):
    """公共聊天WebSocket接口"""
    await websocket_chat_endpoint(websocket)


@app.websocket("/ws/gossip")
async def websocket_gossip(websocket: WebSocket):
    """Gossip通知WebSocket接口"""
    await websocket_gossip_endpoint(websocket)


@app.websocket("/ws/shell/{session_id}")
async def websocket_shell(websocket: WebSocket, session_id: str):
    """Web Shell WebSocket接口 — 指定会话（仅本机可访问）"""
    await websocket_shell_endpoint(websocket, session_id)


@app.websocket("/ws/shell-monitor")
async def websocket_shell_monitor_ws(websocket: WebSocket):
    """会话列表实时推送"""
    await websocket_shell_monitor(websocket)


@app.websocket("/ws/tcp-client/{session_id}")
async def websocket_tcp_client(websocket: WebSocket, session_id: str):
    """TCP 客户端实时通道 — 指定会话（收发记录与状态推送）"""
    await websocket_tcp_client_endpoint(websocket, session_id)


# uvicorn Server 实例（run_api_server 启动时保存），供网页重启触发优雅停机
_server: uvicorn.Server | None = None


def graceful_shutdown() -> bool:
    """通知 uvicorn 优雅停机：完成在途请求、正常走完 lifespan 后退出。

    返回 False 表示当前进程没有 uvicorn Server 实例（非 uvicorn 托管场景）。
    """
    if _server is None:
        return False
    _server.should_exit = True
    return True


def run_api_server():
    """运行FastAPI WebSocket服务器"""
    global _server
    config = uvicorn.Config(
        "backend.app:app",
        **cfg.get("web"),
        timeout_keep_alive=10,  # 连接保持时间
        timeout_graceful_shutdown=5.0,  # 优雅停机最长等 5 秒，之后强制断开
        # 性能限制
        limit_concurrency=1000,  # 最大并发连接数
        # limit_max_requests=10000,  # 防内存泄漏
        backlog=2048,  # TCP积压队列
        # 安全相关
        server_header=False,  # 隐藏服务器头
        date_header=True,  # 保留日期头
        # WebSocket配置
        ws_ping_interval=15.0,  # WebSocket ping间隔
        ws_ping_timeout=30.0,  # WebSocket ping超时
    )
    _server = uvicorn.Server(config)
    try:
        _server.run()
    except KeyboardInterrupt:
        # uvicorn 收到 SIGINT 完成优雅停机后，capture_signals 会把信号重新
        # 抛出；直接调用 Server.run() 时没有 uvicorn CLI 那层捕获，会打印
        # 一大段 KeyboardInterrupt 堆栈。这里按 CLI 的行为安静退出。
        pass
