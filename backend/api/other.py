import hashlib
import json
import os
import sys
import pathlib
import time
from datetime import datetime
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Body,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse

from util.core.config import admin_allowed_hosts, cfg, r

util_web_router = APIRouter(
    prefix="/util",
    tags=["util"],
)

upload_path = pathlib.Path(__file__).parent.parent.parent / "util" / "data" / "upload"
# print(f"upload_path: {upload_path}")
if not upload_path.exists():
    upload_path.mkdir(parents=True)

ROOT_DIR = pathlib.Path(__file__).parent.parent.parent


def get_ca_path() -> pathlib.Path:
    """本地 CA 证书位置：默认与服务端证书同目录。"""
    web = cfg.get_with_reload("web") or {}
    cert_file = web.get("ssl_certfile")
    if cert_file:
        cert_path = pathlib.Path(cert_file)
        if not cert_path.is_absolute():
            cert_path = ROOT_DIR / cert_path
        return cert_path.parent / "agvmon-ca.pem"
    return ROOT_DIR / "certs" / "agvmon-ca.pem"

# Redis key prefix for uploaded files
UPLOAD_FILE_PREFIX = "upload:file:"

# Redis key prefix for chat messages
CHAT_MESSAGE_PREFIX = "chat:message:"


# 文件上传接口
@util_web_router.post("/upload")
async def upload_file(
    file: UploadFile = File(...),
    expire_days: int = Query(7, description="文件过期天数，默认为7天"),
):
    """上传文件到服务器"""
    try:
        # 计算文件内容的MD5哈希值作为存储文件名
        content = await file.read()
        md5_hash = hashlib.md5(content).hexdigest()
        file_extension = pathlib.Path(file.filename).suffix
        stored_filename = f"{md5_hash}{file_extension}"

        # 保存文件到指定目录，使用MD5哈希作为文件名
        file_path = upload_path / stored_filename
        with open(file_path, "wb") as f:
            f.write(content)

        # 计算过期时间（秒）
        expire_seconds = expire_days * 24 * 60 * 60  # 转换天数为秒数

        # 在Redis中存储文件元数据
        file_metadata = {
            "original_filename": file.filename,  # 原始文件名
            "stored_filename": stored_filename,  # 存储文件名（MD5哈希）
            "size": len(content),
            "content_type": file.content_type,
            "upload_time": datetime.now().isoformat(),
            "expire_days": expire_days,
        }
        # 为每个文件使用单独的带有TTL的键
        r.setex(
            f"{UPLOAD_FILE_PREFIX}{stored_filename}",
            expire_seconds,
            json.dumps(file_metadata),
        )  # 可配置的过期时间

        return {
            "message": "文件上传成功",
            "filename": file.filename,
            "stored_filename": stored_filename,
        }
    except Exception as e:
        return {"error": str(e)}


# 列出上传目录下的所有 files
@util_web_router.get("/list")
async def list_upload_files():
    """列出上传目录下的所有文件"""
    try:
        files = []

        # 扫描上传目录中的所有文件
        if upload_path.exists():
            for file_path in upload_path.iterdir():
                if file_path.is_file():
                    stored_filename = file_path.name

                    # 从Redis获取文件元数据
                    metadata_bytes = r.get(f"{UPLOAD_FILE_PREFIX}{stored_filename}")
                    if metadata_bytes:
                        metadata = json.loads(metadata_bytes.decode("utf-8"))

                        files.append(
                            {
                                "original_filename": metadata["original_filename"],
                                "stored_filename": metadata["stored_filename"],
                                "size": metadata.get("size"),
                                "content_type": metadata.get("content_type"),
                                "upload_time": metadata.get("upload_time"),
                                "expire_days": metadata.get("expire_days"),
                            }
                        )
                    else:
                        # 如果元数据不存在，删除文件
                        file_path.unlink()

        return {"files": files}
    except Exception as e:
        return {"error": str(e)}


# 删除上传目录下的文件
@util_web_router.delete("/delete")
async def delete_upload_file(stored_filename: str = Body(..., embed=True)):
    """删除上传目录下的文件"""
    try:
        file_path = upload_path / stored_filename
        if file_path.exists():
            file_path.unlink()
            # 同时从Redis中删除
            r.delete(f"{UPLOAD_FILE_PREFIX}{stored_filename}")
            return {"message": "文件删除成功", "stored_filename": stored_filename}
        else:
            return {"error": "文件不存在"}
    except Exception as e:
        return {"error": str(e)}


# 修改文件过期时间
@util_web_router.put("/expire/{stored_filename}")
async def modify_expire_time(
    stored_filename: str,
    expire_days: int = Query(..., ge=1, le=365, description="新的过期天数"),
):
    """修改文件的过期时间"""
    try:
        # 检查文件是否在Redis中有记录（未过期）
        key = f"{UPLOAD_FILE_PREFIX}{stored_filename}"
        if not r.exists(key):
            return {"error": "文件不存在或已过期"}

        # 获取当前文件元数据
        metadata_bytes = r.get(key)
        if not metadata_bytes:
            return {"error": "无法获取文件元数据"}

        metadata = json.loads(metadata_bytes.decode("utf-8"))

        # 更新过期时间和元数据
        expire_seconds = expire_days * 24 * 60 * 60
        metadata["expire_days"] = expire_days
        metadata["updated_expire_time"] = datetime.now().isoformat()

        # 重新设置带新TTL的键
        r.setex(key, expire_seconds, json.dumps(metadata))

        return {
            "message": "文件过期时间更新成功",
            "stored_filename": stored_filename,
            "new_expire_days": expire_days,
        }
    except Exception as e:
        return {"error": str(e)}


# 下载上传的文件
@util_web_router.get("/download/{stored_filename}")
async def download_file(stored_filename: str):
    """下载上传的文件"""
    try:
        # 检查文件是否在Redis中有记录（未过期）
        if not r.exists(f"{UPLOAD_FILE_PREFIX}{stored_filename}"):
            return {"error": "文件不存在或已过期"}

        file_path = upload_path / stored_filename
        if not file_path.exists():
            # 从Redis中清除该记录，因为文件不存在
            r.delete(f"{UPLOAD_FILE_PREFIX}{stored_filename}")
            return {"error": "文件不存在"}

        # 获取原始文件名用于下载时的文件名
        metadata_bytes = r.get(f"{UPLOAD_FILE_PREFIX}{stored_filename}")
        if metadata_bytes:
            metadata = json.loads(metadata_bytes.decode("utf-8"))
            original_filename = metadata.get("original_filename", stored_filename)
            content_type = metadata.get("content_type", "application/octet-stream")
        else:
            original_filename = stored_filename
            content_type = "application/octet-stream"
        print(original_filename)

        # 获取文件大小，让浏览器能显示下载进度
        file_size = os.path.getsize(file_path)

        # Determine if it's an image file for preview
        image_types = [
            "image/jpeg",
            "image/jpg",
            "image/png",
            "image/gif",
            "image/bmp",
            "image/webp",
        ]

        # Encode filename for RFC 5987 (support non-ASCII characters)
        ascii_filename = quote(original_filename, safe='')

        # Use stored_filename as ASCII-safe fallback for old browsers
        fallback_filename = stored_filename

        # 公共响应头：显式设置 Content-Length 和 Accept-Ranges，确保浏览器显示下载进度
        common_headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }

        if content_type in image_types:
            # Return image with appropriate content type for preview
            common_headers["Content-Disposition"] = (
                f"inline; filename=\"{fallback_filename}\"; filename*=UTF-8''{ascii_filename}"
            )
            return FileResponse(
                path=file_path,
                media_type=content_type,
                headers=common_headers,
            )
        else:
            # Return other files as attachment for download
            common_headers["Content-Disposition"] = (
                f"attachment; filename=\"{fallback_filename}\"; filename*=UTF-8''{ascii_filename}"
            )
            return FileResponse(
                path=file_path,
                filename=original_filename,
                media_type=content_type or "application/octet-stream",
                headers=common_headers,
            )
    except Exception as e:
        raise e
        return {"error": str(e)}


# Global chat WebSocket endpoint
class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []  # Store all connections

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def send_personal_message(self, message: str, websocket: WebSocket):
        await websocket.send_text(message)

    async def broadcast_to_all(self, message: str):
        for connection in self.active_connections[:]:  # Copy to avoid modification during iteration
            try:
                await connection.send_text(message)
            except:
                # If sending fails, remove the connection
                self.disconnect(connection)


manager = ConnectionManager()


async def websocket_chat_endpoint(websocket: WebSocket):
    """WebSocket公共聊天端点"""
    await manager.connect(websocket)
    # print("Connected to chat room")
    try:
        while True:
            data = await websocket.receive_text()
            try:
                # Parse the incoming message
                message_data = json.loads(data)

                # Extract message type and content
                msg_type = message_data.get("type", "text")  # text, file, text_file
                content = message_data.get("content", "")
                sender = message_data.get("sender", "anonymous")
                timestamp = datetime.now().isoformat()

                # Validate message type
                if msg_type not in ["text", "file", "text_file"]:
                    await manager.send_personal_message(
                        json.dumps(
                            {
                                "error": "Invalid message type. Valid types: text, file, text_file",
                                "timestamp": datetime.now().isoformat(),
                            }
                        ),
                        websocket,
                    )
                    continue

                # Handle file upload if present
                file_info = None
                if "file" in message_data:
                    file_info = message_data["file"]
                    # If we have a file but type is 'text', update to 'text_file' if content is also provided
                    if content and msg_type == "file":
                        msg_type = "text_file"
                    elif not content and msg_type == "text":
                        msg_type = "file"

                # Prepare chat message object
                chat_message = {
                    "id": f"msg_{hashlib.md5((content + timestamp + sender).encode()).hexdigest()}",
                    "type": msg_type,
                    "content": content,
                    "sender": sender,
                    "timestamp": timestamp,
                    "file": file_info,
                }

                # Calculate expiration time (in seconds)
                expire_days = cfg.get("chat.expire_days") or 7
                expire_seconds = expire_days * 24 * 60 * 60

                # Use a fixed room ID for all messages
                room_id = "global"
                
                # Save to Redis with TTL
                message_key = f"{CHAT_MESSAGE_PREFIX}{room_id}:{chat_message['id']}"
                r.setex(message_key, expire_seconds, json.dumps(chat_message))

                # Broadcast to all connections
                await manager.broadcast_to_all(json.dumps(chat_message))

            except json.JSONDecodeError:
                # Send error message back to client
                await manager.send_personal_message(
                    json.dumps(
                        {
                            "error": "Invalid JSON format",
                            "timestamp": datetime.now().isoformat(),
                        }
                    ),
                    websocket,
                )
            except Exception as e:
                # Send error message back to client
                await manager.send_personal_message(
                    json.dumps(
                        {
                            "error": f"Error processing message: {str(e)}",
                            "timestamp": datetime.now().isoformat(),
                        }
                    ),
                    websocket,
                )

    except WebSocketDisconnect:
        manager.disconnect(websocket)


# 获取聊天室的历史消息
@util_web_router.get("/chat/history")
async def get_chat_history(limit: int = Query(300, description="返回消息数量限制")):
    """获取聊天室的历史消息"""
    try:
        # 查找全局聊天室的所有消息键
        pattern = f"{CHAT_MESSAGE_PREFIX}global:*"
        message_keys = r.keys(pattern)

        messages = []
        for key in message_keys:
            message_data = r.get(key)
            if message_data:
                try:
                    message = json.loads(message_data.decode("utf-8"))
                    messages.append(message)
                except json.JSONDecodeError:
                    continue

        # 按时间戳排序（最新的在前）
        messages.sort(key=lambda x: x.get("timestamp", ""), reverse=True)

        # 返回限制数量的消息
        return {"messages": messages[:300]}
    except Exception as e:
        return {"error": str(e)}


# 删除聊天室的消息
@util_web_router.delete("/chat/clear")
async def clear_chat_room():
    """清空聊天室的消息"""
    try:
        # 查找全局聊天室的所有消息键
        pattern = f"{CHAT_MESSAGE_PREFIX}global:*"
        message_keys = r.keys(pattern)

        if message_keys:
            r.delete(*message_keys)

        return {"message": "全局聊天室的消息已清空"}
    except Exception as e:
        return {"error": str(e)}


def cleanup_expired_files():
    """
    清理由Redis键过期后仍存在于文件系统的过期文件
    """
    try:
        # 扫描上传目录中的所有文件
        if upload_path.exists():
            for file_path in upload_path.iterdir():
                if file_path.is_file():
                    stored_filename = file_path.name
                    # 检查Redis键是否仍然存在（未过期）
                    if not r.exists(f"{UPLOAD_FILE_PREFIX}{stored_filename}"):
                        # 键已过期或不存在，删除文件
                        file_path.unlink()
                        print(f"已删除过期文件: {stored_filename}")
        # redis中存在，实际不存在的删除
        for key in r.keys(f"{UPLOAD_FILE_PREFIX}*"):
            stored_filename = key.decode("utf-8").replace(f"{UPLOAD_FILE_PREFIX}", "")
            if not (upload_path / stored_filename).exists():
                r.delete(key)
                print(f"已删除过期文件记录: {stored_filename}")

    except Exception as e:
        print(f"清理过期文件时出错: {str(e)}")


def cleanup_expired_chat_messages():
    """
    清理过期的聊天消息
    """
    try:
        # 查找所有的聊天消息键
        all_keys = r.keys(f"{CHAT_MESSAGE_PREFIX}*")

        # 过滤出确实已经过期的键（虽然理论上它们应该已被Redis自动删除）
        # 但为了完整性，我们也检查一下
        for key in all_keys:
            # 如果键没有过期，跳过
            ttl = r.ttl(key)
            if ttl > 0:
                continue  # 键未过期，跳过
            # 如果ttl为-1，说明没有设置过期时间
            # 如果ttl为-2，说明键不存在（这不应该发生，因为我们刚用keys找到它）
            elif ttl == -2:
                # 键不存在，从我们的记录中清理
                print(f"发现不存在的聊天消息键，清理: {key.decode('utf-8')}")

    except Exception as e:
        print(f"清理过期聊天消息时出错: {str(e)}")

@util_web_router.get("/redis")
def redis_info():
    try:
        info = r.info()
        return info
    except Exception as e:
        return {"error": str(e)}


@util_web_router.get("/version")
def get_backend_version():
    """返回后端版本信息"""
    try:
        from util.core.__version__ import build_time, git_hash, version
        return {
            "version": version,
            "build_time": build_time,
            "git_hash": git_hash,
        }
    except Exception as e:
        return {"error": str(e)}


@util_web_router.get("/web_info")
def get_web_info(request: Request):
    """HTTP/HTTPS 端口与 CA 状态，供前端相机 HTTPS 引导使用。"""
    web = cfg.get_with_reload("web") or {}
    https_port = web.get("https_port")

    def _configured_file(value) -> bool:
        if not value:
            return False
        path = pathlib.Path(value)
        if not path.is_absolute():
            path = ROOT_DIR / path
        return path.exists()

    https_enabled = bool(
        https_port
        and _configured_file(web.get("ssl_certfile"))
        and _configured_file(web.get("ssl_keyfile"))
    )
    ca_path = get_ca_path()

    host = request.url.hostname or ""
    if https_enabled and host:
        host_display = f"[{host}]" if ":" in host else host
        https_url = f"https://{host_display}:{https_port}"
    else:
        https_url = None

    return {
        "port": web.get("port", 8000),
        "https_port": https_port,
        "https_enabled": https_enabled,
        "https_url": https_url,
        "ca_exists": ca_path.exists(),
        "ca_url": "/ca.crt",
    }


# ── 服务器运行信息 ────────────────────────────────────────────────────

_STARTED_AT = time.time()  # 模块加载 ≈ 服务启动时刻（uvicorn 首次导入路由时）


def _meminfo():
    """返回 (进程工作集字节, 系统总内存字节, 系统可用内存字节)，取不到的项为 0。

    纯标准库：Windows 用 ctypes 调 psapi/kernel32，Linux 读 /proc。
    """
    import sys as _sys

    try:
        if _sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _MEM_STAT_EX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            total = avail = 0
            ms = _MEM_STAT_EX()
            ms.dwLength = ctypes.sizeof(_MEM_STAT_EX)
            kernel32 = ctypes.windll.kernel32
            kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEM_STAT_EX)]
            kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
            if kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                total, avail = ms.ullTotalPhys, ms.ullAvailPhys

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            rss = 0
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            # 必须声明 argtypes：伪句柄 -1 按 32 位 int 传会变无效句柄（GetLastError 6）
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PMC),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            if psapi.GetProcessMemoryInfo(
                wintypes.HANDLE(-1),  # GetCurrentProcess() 伪句柄
                ctypes.byref(pmc),
                pmc.cb,
            ):
                rss = pmc.WorkingSetSize
            return rss, total, avail

        # Linux / 其他 Unix：读 /proc
        rss = total = avail = 0
        try:
            with open("/proc/self/status", encoding="ascii") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) * 1024
                        break
        except OSError:
            pass
        try:
            vals = {}
            with open("/proc/meminfo", encoding="ascii") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    if k in ("MemTotal", "MemAvailable"):
                        vals[k] = int(v.strip().split()[0]) * 1024
            total = vals.get("MemTotal", 0)
            avail = vals.get("MemAvailable", 0)
        except OSError:
            pass
        return rss, total, avail
    except Exception:
        return 0, 0, 0


@util_web_router.get("/system")
def get_system_info():
    """返回服务器运行信息：平台 / 运行时间 / 内存占用 / 服务进程与内存构成。"""
    import os as _os
    import platform as _platform

    from util.core.sysmon import python_processes, service_components

    rss, total, avail = _meminfo()
    info = {
        "platform": f"{_platform.system()} {_platform.release()}",
        "machine": _platform.machine(),
        "python": _platform.python_version(),
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_STARTED_AT)),
        "uptime_seconds": int(time.time() - _STARTED_AT),
        "process_rss_mb": round(rss / 1048576, 1) if rss else None,
        "service_processes": python_processes(only_tree=True),
        "memory_components": service_components(rss),
        "pid": _os.getpid(),
    }
    if total:
        info["sys_mem_total_mb"] = round(total / 1048576, 1)
        if avail:
            info["sys_mem_used_percent"] = round((total - avail) / total * 100, 1)
    return info


# ── 服务重启（仅重启 agvmon 服务进程，不动操作系统） ──────────────────

_RESTART_LAST_TS = 0.0  # 上次重启请求时间戳（30 秒防抖，防连点风暴）

_RESTART_BAT = """@echo off
cd /d "%~dp0"
echo [AGVmon] waiting for old process (PID %~1) to exit...
set /a TRIES=0
:waitloop
tasklist /FI "PID eq %~1" 2>nul | find "%~1" >nul
if errorlevel 1 goto start_new
set /a TRIES+=1
if %TRIES% geq 30 goto start_new
timeout /t 1 /nobreak >nul
goto waitloop
:start_new
echo [AGVmon] starting new process...
cd ..
".\\agvmon.exe" run web
echo [AGVmon] service exited.
cd /d "%~dp0"
del "%~f0" 2>nul
"""

_RESTART_SH = """#!/bin/bash
# AGVmon Restart — 在原终端等待旧进程退出后 exec 接管
# （uvicorn 优雅停机宽限上限 5s，最多等 30s）
cd "$(dirname "$0")" || exit 1
OLD_PID="$1"
TRIES=0
while [ "$TRIES" -lt 30 ]; do
    kill -0 "$OLD_PID" 2>/dev/null || break
    sleep 1
    TRIES=$((TRIES + 1))
done
rm -f -- "$0"
cd ..
echo "[AGVmon] starting new process..."
exec ./agvmon run web
"""


def _is_frozen() -> bool:
    """Nuitka 打包态判定（与 util/core/updater.py 的 get_app_root 一致）。"""
    import sys as _sys

    return bool(getattr(_sys, "frozen", False)) or "__compiled__" in globals()


def _spawn_restart() -> str:
    """分离拉起重启脚本/进程，返回执行方式描述（用于日志与前端提示）。

    关键设计：辅助脚本/等待壳 **不脱离原终端** —— 不加分离标志、不重定向
    输出，让它继承旧进程的控制台。控制台窗口在最后一个附着进程退出后才
    关闭，因此旧服务退出后窗口由辅助进程撑住，新服务继承同一控制台接管，
    日志无缝续在原终端里（Ctrl+C 停服行为也与直接运行一致）。

    打包态：写 restart.bat / restart.sh 到 updates/（带本进程 PID，轮询等
    旧进程退出后原地接管）；systemd/无终端场景自然退化为无窗口运行。
    开发态：等待壳先睡 8 秒（覆盖旧进程优雅停机最坏耗时）后启动新进程。
    """
    import subprocess
    import sys as _sys

    from util.core.updater import get_app_root

    app_root = get_app_root()

    if _is_frozen():
        updates_dir = app_root / "updates"
        updates_dir.mkdir(parents=True, exist_ok=True)
        pid = str(os.getpid())
        if _sys.platform == "win32":
            bat = updates_dir / "restart.bat"
            bat.write_text(_RESTART_BAT, encoding="gbk")
            # 不加 creationflags：cmd 继承当前控制台，新 exe 由 bat 原地启动
            subprocess.Popen(
                ["cmd", "/c", str(bat), pid],
                cwd=str(app_root),
                close_fds=True,
            )
            return "restart.bat"
        sh = updates_dir / "restart.sh"
        sh.write_text(_RESTART_SH, encoding="utf-8")
        # 不加 start_new_session：sh 保持在原会话/终端里，exec 接管
        subprocess.Popen(
            ["bash", str(sh), pid],
            cwd=str(app_root),
            close_fds=True,
        )
        return "restart.sh"

    # 开发模式：等待壳继承原终端，睡 8 秒（覆盖旧进程优雅停机最坏耗时）后
    # 在同一控制台启动新进程
    script = pathlib.Path(_sys.argv[0]).resolve()
    wait_msg = "print('[AGVmon] 旧进程退出中，8 秒后在原终端重启...', flush=True); "
    if _sys.platform == "win32":
        wait_code = (
            "import subprocess, sys, time; " + wait_msg +
            "time.sleep(8); subprocess.run(sys.argv[1:])"
        )
    else:
        wait_code = (
            "import os, sys, time; " + wait_msg +
            "time.sleep(8); os.execv(sys.argv[1], sys.argv[1:])"
        )
    subprocess.Popen(
        [_sys.executable, "-c", wait_code, _sys.executable, str(script), *_sys.argv[1:]],
        cwd=str(app_root),
        close_fds=True,
    )
    return f"dev: {script.name} {' '.join(_sys.argv[1:])}"


_RESTART_LOCAL = {"localhost", "127.0.0.1", "::1"}


def _restart_access(request: Request) -> tuple[bool, str]:
    """重启权限判定：本机或白名单 IP（config.toml [admin] allowed_hosts）。

    带 X-Forwarded-For / X-Real-IP / Forwarded 转发头的请求一律不按本机放行：
    同机反向代理会把所有外部来源都变成 127.0.0.1，直接信任等于闸门失效
    （与 user_script 的访问闸门同一策略）。返回 (是否允许, 来源描述)。
    """
    client_host = request.client.host if request.client else ""
    forwarded = bool(
        request.headers.get("x-forwarded-for")
        or request.headers.get("x-real-ip")
        or request.headers.get("forwarded")
    )
    whitelist = admin_allowed_hosts()
    if isinstance(whitelist, list) and whitelist and client_host in whitelist:
        return True, f"白名单 {client_host}"
    if client_host in _RESTART_LOCAL and not forwarded:
        return True, "本机"
    return False, client_host


@util_web_router.post("/restart")
async def restart_service(request: Request):
    """重启 AGVmon 服务：分离拉起新进程后本进程退出（先返回响应再退出）。

    仅允许本机或白名单 IP（[admin] allowed_hosts，与修改配置共用）调用。
    """
    global _RESTART_LAST_TS

    allowed, source = _restart_access(request)
    if not allowed:
        print(f"[restart] 拒绝非授权重启请求，来源: {source or '未知'}")
        raise HTTPException(
            status_code=403,
            detail=f"重启服务仅允许本机或白名单 IP 调用（当前来源: {source or '未知'}）",
        )

    import asyncio

    now = time.time()
    if now - _RESTART_LAST_TS < 30:
        return {"status": "error", "message": "重启请求过于频繁，请 30 秒后再试"}
    _RESTART_LAST_TS = now

    try:
        method = _spawn_restart()
    except OSError as e:
        _RESTART_LAST_TS = 0.0
        return {"status": "error", "message": f"重启失败: {e}"}

    print(f"[restart] 收到网页重启请求（{source}，{method}），进程即将退出")

    # 优雅停机：先让 HTTP 响应发出，1 秒后通知 uvicorn 走正常关闭流程
    # （完成在途请求、释放资源、lifespan 正常收尾），而不是 os._exit 强杀进程。
    def _graceful_exit():
        try:
            from backend.app import graceful_shutdown

            if graceful_shutdown():
                return
        except Exception:
            pass
        os._exit(0)  # 兜底：非 uvicorn 托管（拿不到 Server 引用）时只能强退

    loop = asyncio.get_event_loop()
    loop.call_later(1, _graceful_exit)

    return {"status": "restarting", "method": method, "message": "服务正在重启，约 10 秒左右恢复"}


@util_web_router.get("/changelog")
def get_changelog():
    """返回git提交历史"""
    try:
        import json
        from pathlib import Path

        history_path = Path(__file__).parent.parent.parent / "util" / "data" / "git_history.json"
        if history_path.exists():
            return json.loads(history_path.read_text(encoding="utf-8"))
        return []
    except Exception as e:
        return {"error": str(e)}


# ── 自定义背景 ────────────────────────────────────────────────────────

_BG_DIR = pathlib.Path(__file__).parent.parent.parent / "util" / "data"
_BG_DIR.mkdir(parents=True, exist_ok=True)


@util_web_router.get("/background")
async def get_background():
    """返回当前自定义背景图片。"""
    for ext in (".webp", ".jpg", ".jpeg", ".png", ".gif", ".avif"):
        p = _BG_DIR / f"bg-custom{ext}"
        if p.exists():
            return FileResponse(p)
    return FileResponse(_BG_DIR / "bg.webp") if (_BG_DIR / "bg.webp").exists() else {"path": ""}


@util_web_router.post("/background")
async def upload_background(file: UploadFile = File(...)):
    """上传自定义背景图片，保存到 static/ 目录。"""
    import shutil

    ext = os.path.splitext(file.filename or "bg.webp")[1] or ".webp"
    if ext.lower() not in (".webp", ".jpg", ".jpeg", ".png", ".gif", ".avif"):
        raise HTTPException(status_code=400, detail="仅支持 webp/jpg/png/gif/avif")

    dest = _BG_DIR / f"bg-custom{ext}"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    for old in _BG_DIR.glob("bg-custom.*"):
        if old != dest:
            old.unlink(missing_ok=True)

    return {"ok": True}


@util_web_router.delete("/background")
async def reset_background():
    """删除自定义背景，恢复默认。"""
    for f in _BG_DIR.glob("bg-custom.*"):
        f.unlink(missing_ok=True)
    # 重置设置
    for f in _BG_DIR.glob("bg-settings.json"):
        f.unlink(missing_ok=True)
    return {"ok": True}


@util_web_router.get("/background/settings")
async def get_background_settings():
    """获取背景设置（透明度/模糊/滤镜类型）。"""
    p = _BG_DIR / "bg-settings.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"body_opacity": 1.0, "filter": "none", "strength": 0, "accent_color": ""}


@util_web_router.post("/background/settings")
async def save_background_settings(data: dict = Body(...)):
    """保存背景设置。"""
    p = _BG_DIR / "bg-settings.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True}
