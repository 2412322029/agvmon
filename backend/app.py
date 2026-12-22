import asyncio
import signal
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
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.agv_control import agv_control_router, websocket_agv_control_endpoint
from backend.api.alarms import alarm_router
from backend.api.agvssh import agv_web_router
from backend.api.assistant import ai_router
from backend.api.gossip import gossip_router, websocket_gossip_endpoint
from backend.api.hk_map import hk_router
from backend.api.json_topology import json_topology_router
from backend.api.laser_outline import laser_outline_stream_endpoint
from backend.api.store_cache import store_cache_router
from backend.api.log_parser import log_parser_router
from backend.api.map_topology import map_topology_router
from backend.api.other import get_ca_path, util_web_router, websocket_chat_endpoint
from backend.api.projects import projects_router
from backend.api.rcd_log import rcd_router
from backend.api.evt_sens import evt_sens_router
from backend.api.wpa_log import wpa_router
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
from util.core.realtime_keys import project_tag
from util.core.sysmon import mark_log_activity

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
    mark_log_activity(request.url.path)
    # 调用下一个中间件或路由处理函数
    response = await call_next(request)
    # 添加安全头
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=(self)"
    response.headers["Content-Security-Policy"] = (
        "script-src 'self' https: 'unsafe-inline' blob: 'wasm-unsafe-eval'; "
        "style-src 'self' https: 'unsafe-inline'; "
        "worker-src 'self' blob:; "
    )
    content_type = response.headers.get("content-type", "")
    # sw.js 必须每次取新脚本，不能被下面的静态资源长缓存命中
    if request.url.path in ("/sw.js", "/manifest.webmanifest"):
        response.headers["Cache-Control"] = "no-cache"
    elif (
        "javascript" in content_type
        or "css" in content_type
        or "image" in content_type
        or "wasm" in content_type
    ):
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


# PWA：manifest 与 service worker（放在 dist 根目录，但只挂载了 /assets，需要单独暴露）
_pwa_dist = Path(__file__).parent.parent / "web" / "dist"


@app.get("/manifest.webmanifest", include_in_schema=False)
async def pwa_manifest():
    path = _pwa_dist / "manifest.webmanifest"
    if not path.exists():
        return JSONResponse(status_code=404, content={"detail": "manifest not built"})
    return FileResponse(path, media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
async def pwa_service_worker():
    path = _pwa_dist / "sw.js"
    if not path.exists():
        return JSONResponse(status_code=404, content={"detail": "service worker not built"})
    # service worker 不能被缓存，否则更新后仍会拿旧脚本
    return FileResponse(path, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/ca.crt", include_in_schema=False)
async def download_ca():
    """下载本地 CA 证书：手机用 HTTP 打开本页安装后即可信任 HTTPS。"""
    path = get_ca_path()
    if not path.exists():
        return JSONResponse(
            status_code=404,
            content={"detail": "CA 证书未生成，请在服务器上运行：agvmon cert"},
        )
    return FileResponse(
        path,
        media_type="application/x-x509-ca-cert",
        filename="agvmon-ca.crt",
    )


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

# 包含海康 SLAM 激光地图包（.hk）查看 / 回放路由
app.include_router(hk_router, prefix="/api")

# 包含海康 AGV RCD 日志（.hiklog）查看路由
app.include_router(rcd_router, prefix="/api")

# 包含 EVT / SENS 联合诊断路由
app.include_router(evt_sens_router, prefix="/api")

# 包含 WPA（wifi）日志分析路由
app.include_router(wpa_router, prefix="/api")

# 包含拓扑地图（MapCfg XML）路由
app.include_router(map_topology_router, prefix="/api")

# 包含 RCS2000 拓扑地图 JSON 路由
app.include_router(json_topology_router, prefix="/api")

# 包含库位 / 货架缓存路由
app.include_router(store_cache_router, prefix="/api")

# 包含UpdateApi路由
app.include_router(update_router, prefix="/api")

# 包含WebShell REST路由
app.include_router(shell_router)

# 包含AGV直连控制（RoboLink 协议）REST路由 — 页面位于 工具 → AGV 控制
app.include_router(agv_control_router, prefix="/api")

# 包含TCP客户端（调试工具）REST路由 — 页面位于 管理 → TCP 客户端
app.include_router(tcp_client_router, prefix="/api")

# 包含用户自定义 Lua 脚本（沙箱执行）REST路由 — 默认仅本机可调用
app.include_router(user_script_router, prefix="/api")

# 包含 AI 助手路由 — 默认仅本机可调用，工具目录复用上面的全部 /api 接口
app.include_router(ai_router, prefix="/api")

# 包含项目级配置路由 — 每个项目一份 config.toml，切换项目替换活动配置
app.include_router(projects_router, prefix="/api")

# 包含告警中心 / 告警信息条接口
app.include_router(alarm_router, prefix="/api")

# 设置WebSocket路由
@app.websocket("/ws/robot-status")
async def websocket_robot_status(websocket: WebSocket):
    """机器人状态WebSocket接口"""
    rdstag = project_tag()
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


@app.websocket("/ws/agv-control/{session_id}")
async def websocket_agv_control(websocket: WebSocket, session_id: str):
    """AGV 直连控制实时通道 — 指定会话（状态/日志/遥测/指令反馈）"""
    await websocket_agv_control_endpoint(websocket, session_id)


@app.websocket("/ws/tcp-client/{session_id}")
async def websocket_tcp_client(websocket: WebSocket, session_id: str):
    """TCP 客户端实时通道 — 指定会话（收发记录与状态推送）"""
    await websocket_tcp_client_endpoint(websocket, session_id)


@app.websocket("/ws/laser-outline")
async def websocket_laser_outline(websocket: WebSocket):
    """AMR 实时激光轮廓（HKMV）数据流"""
    await laser_outline_stream_endpoint(websocket)


# uvicorn Server 实例（run_api_server 启动时保存），供网页重启触发优雅停机。
# 可能同时有 HTTP 与 HTTPS 两个监听，停机时要一起通知。
_servers: list[uvicorn.Server] = []


def graceful_shutdown() -> bool:
    """通知 uvicorn 优雅停机：完成在途请求、正常走完 lifespan 后退出。

    返回 False 表示当前进程没有 uvicorn Server 实例（非 uvicorn 托管场景）。
    """
    if not _servers:
        return False
    for server in _servers:
        server.should_exit = True
    return True


_UVICORN_EXTRA = dict(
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


def _run_servers(servers: list[uvicorn.Server]) -> None:
    """在同一个事件循环里跑多个 uvicorn 监听（HTTP + HTTPS）。

    同一循环保证共享的 asyncio 队列/锁不会跨循环使用；lifespan 只由主
    监听执行，附加监听用 lifespan="off"，避免启动任务跑两遍。
    """

    def _stop(*_args):
        for server in servers:
            server.should_exit = True

    try:
        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
    except (ValueError, OSError):
        pass

    async def _serve_extra(server: uvicorn.Server):
        # 附加监听（例如 HTTPS 端口）失败不应该拖垮主服务
        try:
            await server._serve()
        except Exception as e:
            print(f"[web] 附加监听异常退出：{e}")

    async def _serve_all():
        if len(servers) == 1:
            await servers[0]._serve()
            return
        await asyncio.gather(
            servers[0]._serve(), *(_serve_extra(s) for s in servers[1:])
        )

    try:
        asyncio.run(_serve_all())
    except KeyboardInterrupt:
        pass


def run_api_server():
    """运行FastAPI WebSocket服务器"""
    web_cfg = dict(cfg.get("web") or {})
    # 这几个是给跳转监听/多监听用的，不能传给 uvicorn.Config
    redirect_port = web_cfg.pop("http_redirect_port", None)
    redirect_host = web_cfg.pop("http_redirect_host", None) or web_cfg.get("host", "0.0.0.0")
    https_port = web_cfg.pop("https_port", None)
    ssl_certfile = web_cfg.get("ssl_certfile")
    ssl_keyfile = web_cfg.get("ssl_keyfile")
    ssl_enabled = bool(ssl_certfile and ssl_keyfile)

    configs: list[uvicorn.Config] = []
    redirect_target = int(web_cfg.get("port", 8000))

    if https_port and ssl_enabled:
        # port 保持普通 HTTP；HTTPS 另开 https_port（同一进程、同一事件循环）
        http_cfg = {
            k: v
            for k, v in web_cfg.items()
            if k not in ("ssl_certfile", "ssl_keyfile")
        }
        configs.append(uvicorn.Config("backend.app:app", **http_cfg, **_UVICORN_EXTRA))

        https_cfg = dict(web_cfg)
        https_cfg["port"] = int(https_port)
        https_cfg["lifespan"] = "off"
        configs.append(uvicorn.Config("backend.app:app", **https_cfg, **_UVICORN_EXTRA))
        redirect_target = int(https_port)
    else:
        if https_port and not ssl_enabled:
            print("[web] 配置了 https_port 但缺少 ssl_certfile/ssl_keyfile，已跳过 HTTPS")
            web_cfg.pop("ssl_certfile", None)
            web_cfg.pop("ssl_keyfile", None)
        configs.append(uvicorn.Config("backend.app:app", **web_cfg, **_UVICORN_EXTRA))

    if ssl_enabled and redirect_port:
        try:
            _start_http_redirect(redirect_host, int(redirect_port), redirect_target)
        except OSError as e:
            print(f"[web] HTTP 跳转监听启动失败：{e}")

    servers = [uvicorn.Server(config) for config in configs]
    _servers.clear()
    _servers.extend(servers)
    _run_servers(servers)


def _start_http_redirect(listen_host: str, listen_port: int, https_port: int) -> None:
    """可选的 HTTP→HTTPS 跳转监听。

    uvicorn 一个端口只能跑一种协议；启用证书后 8000 只接受 HTTPS。
    这里在另一个端口起一个极轻量的 HTTP 服务，把请求 301 到 HTTPS。
    """
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class RedirectHandler(BaseHTTPRequestHandler):
        def _redirect(self):
            host_header = self.headers.get("Host", "")
            if host_header.startswith("["):
                host = host_header[1:].split("]")[0]
            else:
                host = host_header.split(":")[0]
            host = host or "localhost"
            location = f"https://{host}:{https_port}{self.path}"
            self.send_response(301)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = _redirect
        do_HEAD = _redirect

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((listen_host, listen_port), RedirectHandler)
    threading.Thread(
        target=server.serve_forever, name="http-redirect", daemon=True
    ).start()
