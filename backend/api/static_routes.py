import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

frontend_dist_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "web", "dist")
data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "util", "data")
# 配置静态文件服务 - 挂载assets文件夹
def setup_static_files(app: FastAPI):
    """配置静态文件服务"""
    assets_dir = os.path.join(frontend_dist_dir, "assets")
    # 挂载assets目录
    if os.path.exists(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    icons_dir = os.path.join(frontend_dist_dir, "icons")
    # PWA 图标（manifest 与 sw.js 在 app.py 里单独提供）
    if os.path.exists(icons_dir):
        app.mount("/icons", StaticFiles(directory=icons_dir), name="icons")
    robot_img_dir = os.path.join(data_dir, "robot_img")
    if os.path.exists(robot_img_dir):
        app.mount("/api/robot_img", StaticFiles(directory=robot_img_dir), name="robot_img")
    map_img_dir = os.path.join(data_dir, "map_img")
    if os.path.exists(map_img_dir):
        app.mount("/api/map_img", StaticFiles(directory=map_img_dir), name="map_img")

    # 前端热更新包（由 mobile/pack_web.py 生成到 web/dist）
    @app.get("/api/web/version.json")
    async def web_version_manifest():
        version_path = os.path.join(frontend_dist_dir, "version.json")
        if not os.path.exists(version_path):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(version_path, media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.get("/api/web/agvmon-web.zip")
    async def web_bundle():
        bundle_path = os.path.join(frontend_dist_dir, "agvmon-web.zip")
        if not os.path.exists(bundle_path):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(bundle_path, media_type="application/zip", filename="agvmon-web.zip")

# 根路径路由，提供SPA入口文件
def setup_root_route(app: FastAPI):
    """设置根路径路由"""
    @app.get("/")
    async def root():
        """提供SPA入口文件"""
        index_path = os.path.join(frontend_dist_dir, "index.html")
        if os.path.exists(index_path):
            return FileResponse(index_path)
        return {"message": "AGV Monitor API", "websocket_endpoint": "/ws/robot-status"}

# 添加404错误处理，返回index.html以支持SPA路由
def setup_404_handler(app: FastAPI):
    """设置404错误处理"""
    @app.exception_handler(404)
    async def not_found_handler(request: Request, exc):
        """处理404错误：API 路由返回 JSON，其他返回 index.html 以支持 SPA"""
        if request.url.path.startswith("/api"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})

        frontend_dist_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "web", "dist")
        index_path = os.path.join(frontend_dist_dir, "index.html")
        if os.path.exists(index_path):
            return FileResponse(index_path)
        return JSONResponse(status_code=404, content={"message": "Not found"})