import io
import json
import pathlib
import uuid
from datetime import datetime
from urllib.parse import quote

# 导入弃用警告装饰器DeprecationWarning
from fastapi import APIRouter, Body, File, Response, UploadFile
from fastapi.responses import StreamingResponse
from PIL import Image, ImageOps

from util.core.config import r


class _LazyDM:
    """按需导入 DM 编解码依赖（pylibdmtx + libdmtx DLL）。

    依赖缺失时只让 DM 接口报错，不影响整个服务启动。
    """

    def __getattr__(self, name):
        from util.codec import dmdecoder

        return getattr(dmdecoder, name)


_dm = _LazyDM()


class _LazySSH:
    """按需导入 asyncssh 封装，避免未使用 SSH 功能时在 Web 进程常驻。

    asyncssh 及其 cryptography 依赖导入约占 20MB 工作集；这里只在真正
    访问 SSH 相关接口时才加载。
    """

    def __getattr__(self, name):
        from util.net import ssh

        return getattr(ssh, name)


_ssh = _LazySSH()

agv_web_router = APIRouter(
    prefix="/agv",
    tags=["agv"],
)
Media_Type_Map = {
    ".yuv": "image/png",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".flv": "video/x-flv",
    ".ogg": "audio/ogg",
    ".txt": "text/plain",
    ".json": "application/json",
    ".csv": "text/csv",
    ".zip": "application/zip",
    ".rar": "application/x-rar-compressed",
    ".7z": "application/x-7z-compressed",
}
download_path = (
    pathlib.Path(__file__).parent.parent.parent / "util" / "data" / "download"
)
# print(f"download_path: {download_path}")
if not download_path.exists():
    download_path.mkdir(parents=True)


def json_response(error, code=202):
    return Response(
        json.dumps({"error": error, "success": False}),
        code,
        media_type="application/json",
    )


@agv_web_router.post("/connect")
async def connect_agv(
    host: str = Body(...),
    port: int = Body(22, description="SSH端口，默认22"),
    username: str | None = Body(
        None, description="ssh用户名，留空时使用配置中的账号列表"
    ),
    password: str | None = Body(
        None, description="ssh密码，留空时使用配置中的密码列表"
    ),
):
    if not port:
        port = 22

    ssh_manager = _ssh.SSHManager(host, username or "", password or "", port)
    if username and password:
        success, error = await ssh_manager.connect()
    else:
        # 未显式提供账号密码时，使用 config.toml [agv] 中的账号列表依次尝试
        try:
            success, error = await ssh_manager.agv_auto_connect()
        except Exception as e:
            success, error = False, str(e)

    if success:
        return {"message": "连接成功", "id": ssh_manager.id}
    else:
        return {"message": "连接失败", "error": error}


@agv_web_router.get("/disconnect")
async def disconnect_agv(id: str):
    """断开AGV连接"""
    ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
    if not ssh_manager:
        return {"success": False, "error": "连接失败, id不存在"}
    await ssh_manager.disconnect()
    return {"message": "断开成功", "success": True}


@agv_web_router.get("/list_ssh")
async def list_ssh():
    """列出所有SSH连接"""
    return {"data": _ssh.SSHManager.get_all_ssh_managers(), "success": True}


@agv_web_router.post("/list_dir")
async def list_dir(id: str = Body(...), path: str = Body(".")):
    """列出目录内容"""
    ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
    if not ssh_manager:
        return {"success": False, "error": "连接失败, id不存在"}
    if not _ssh.validate_remote_path(path):
        return {"success": False, "error": f"无效的路径: {path}"}
    try:
        ls_output = await ssh_manager.list_directory(path)
    except Exception as e:
        return {"success": False, "error": str(e)}
    return {"data": ls_output, "success": True}


@DeprecationWarning
@agv_web_router.get("/download")
async def download_file(id: str, filepath: str):
    """下载文件到本地（保留原有功能）"""
    ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
    if not ssh_manager:
        return {"success": False, "error": "连接失败, id不存在"}
    if not _ssh.validate_remote_path(filepath):
        return {"success": False, "error": f"无效的路径: {filepath}"}
    try:
        await ssh_manager.download_file(filepath, download_path)
    except Exception as e:
        return {"success": False, "error": str(e)}
    return {"message": "下载成功", "success": True}


@agv_web_router.post("/stream_download")
async def stream_download_file(id: str = Body(...), filepath: str = Body(...)):
    """流式下载文件到浏览器"""
    ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
    if not ssh_manager:
        return json_response(error="连接失败, id不存在")
    if not _ssh.validate_remote_path(filepath):
        return json_response(error=f"无效的路径: {filepath}")

    # 获取文件名
    filename = pathlib.PurePath(filepath).name
    # 使用英文标识符避免HTTP头部编码问题
    disc = f"{ssh_manager.username}@{ssh_manager.host}:{filepath}"
    # 生成下载任务ID

    download_id = f"download_{uuid.uuid4().hex}"

    def make_progress(progress, total):
        # 确保进度信息中不包含可能导致问题的特殊字符
        safe_disc = disc.encode("utf-8", errors="replace").decode("utf-8")
        return json.dumps(
            {
                "progress": progress,
                "total": total,
                "filename": safe_disc,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )

    # 初始化下载进度
    # r.set(f"download_progress:{download_id}", make_progress(0, 0), ex=3600 * 24)

    # 创建流式响应
    async def iter_stream():
        async def progress_callback(downloaded, total):
            r.set(
                f"download_progress:{download_id}",
                make_progress(downloaded, total),
                ex=3600 * 24,
            )

        async for chunk in ssh_manager.stream_file(
            filepath, callback=progress_callback
        ):
            yield chunk

    # 安全处理Content-Disposition头部，避免非ASCII字符导致的编码错误
    # 先尝试使用ASCII兼容的文件名，如果失败则使用通用方法
    try:
        # 尝试直接使用文件名（对于纯ASCII字符）
        filename.encode("ascii")
        content_disposition = f'attachment; filename="{filename}"'
    except UnicodeEncodeError:
        # 对于非ASCII字符，使用RFC 5987标准
        encoded_filename = quote(filename, safe="")
        content_disposition = f"attachment; filename*=UTF-8''{encoded_filename}"

    return StreamingResponse(
        iter_stream(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": content_disposition,
            "X-Download-ID": download_id,  # 添加下载ID到响应头
        },
    )


@agv_web_router.get("/download_info")
async def get_download_info():
    """获取全部下载信息"""
    keys = r.keys("download_progress:*")
    downloads = {}
    for key in keys:
        progress_data = r.get(key)
        if progress_data:
            try:
                progress_info = json.loads(progress_data.decode("utf-8"))
                download_id = key.decode("utf-8").replace("download_progress:", "")
                downloads[download_id] = progress_info
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
    return {"downloads": downloads, "count": len(downloads)}


@agv_web_router.get("/yuv2pngfile")
async def yuv2pngfile(filename):
    """
    将本地 YUV 文件转换为 PNG 并流式返回
    :param filename: 已下载到本地的 YUV 文件名（不含路径）
    :return: PNG 图像流
    """
    from util.codec.yuv2png import y_only_to_rgb_stream

    if not filename.endswith(".yuv"):
        return json_response(error=f"仅支持yuv文件格式: {filename}")
    if not _ssh.validate_local_path(filename) or "/" in filename or "\\" in filename:
        return json_response(error=f"无效的路径: {filename}")
    file = download_path / filename
    if not file.exists():
        return json_response(error=f"文件不存在: {filename}")
    return StreamingResponse(y_only_to_rgb_stream(file), media_type="image/png")


@agv_web_router.post("/remote_file_view")
async def remote_file_view(
    id: str = Body(...),
    filepath: str = Body(...),
    yuv2png: bool = Body(False),
    astxt: bool = Body(False),
):
    """
    将远程文件下载到内存并流式返回
    :param id: SSH 连接ID
    :param filepath: 远程文件路径
    :param yuv2png: 是否将yuv文件转换为png
    :param astxt: 是否将文件内容作为文本返回
    :return: 文件内容流或png图像流
    """
    from util.codec.yuv2png import y_only_to_rgb_stream

    file_ext = pathlib.PurePath(filepath).suffix
    if file_ext == ".yuv":
        yuv2png = True
    ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
    if not ssh_manager:
        return json_response(error="连接失败, id不存在")
    if not _ssh.validate_remote_path(filepath):
        return json_response(error=f"无效的路径: {filepath}")
    if yuv2png and not filepath.endswith(".yuv"):
        return json_response(error=f"仅支持yuv文件格式: {filepath}")
    memory_buffer = None
    try:
        if yuv2png:
            success, memory_buffer = await ssh_manager.download_file_to_memory(
                filepath, size_limit=10
            )
            if not success or not memory_buffer:
                return json_response(error=memory_buffer)
            memory_buffer.seek(0)
            imgdata = memory_buffer.read()
            return StreamingResponse(
                y_only_to_rgb_stream(y_data=imgdata), media_type="image/png"
            )
        else:

            async def iter_stream():
                async for chunk in ssh_manager.stream_file(filepath):
                    yield chunk

            if astxt:
                return StreamingResponse(iter_stream(), media_type="text/plain")
            else:
                return StreamingResponse(
                    iter_stream(),
                    media_type=Media_Type_Map.get(file_ext, "application/octet-stream"),
                )
    except Exception as e:
        return json_response(error=f"获取远程yuv文件并转换为png失败: {e}")
    finally:
        if isinstance(memory_buffer, io.BytesIO):
            memory_buffer.close()


@agv_web_router.post("/decode_dmdtx_file")
async def decode_dmdtx_file(file: UploadFile = File(...)):
    """
    上传图片解码DM数据
    :param file: 文件对象
    :return: 解码结果
    """
    try:
        content = await file.read()
        img = Image.open(io.BytesIO(content))
        # 手机照片带 EXIF 方向：浏览器显示时会自动旋转，解码前先转正，
        # 否则返回的识别框坐标和页面上的图片对不上。
        img = ImageOps.exif_transpose(img)
        results = await _dm.decode_dmdtx(img)
        if results:
            return Response(
                json.dumps(results, ensure_ascii=False), media_type="application/json"
            )
        else:
            return json_response(error="未检测到DM数据", code=200)
    except Exception as e:
        return json_response(error=f"处理图片失败: {e}", code=500)


@agv_web_router.post("/decode_remote_dmdtx_file")
async def decode_remote_dmdtx_file(id: str = Body(...), filepath: str = Body(...)):
    ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
    if not ssh_manager:
        return json_response(error="连接失败, id不存在")
    if not _ssh.validate_remote_path(filepath):
        return json_response(error=f"无效的路径: {filepath}")

    try:
        from util.codec.yuv2png import y_only_to_rgb

        success, memory_buffer = await ssh_manager.download_file_to_memory(
            filepath, size_limit=10
        )
        if not success or not memory_buffer:
            return json_response(error=memory_buffer)
        memory_buffer.seek(0)
        if filepath.endswith(".yuv"):
            img = await y_only_to_rgb(y_data=memory_buffer.read())
        else:
            img = Image.open(memory_buffer)
        img = ImageOps.exif_transpose(img)
        results = await _dm.decode_dmdtx(img)
        if results:
            return Response(
                json.dumps(results, ensure_ascii=False), media_type="application/json"
            )
        else:
            return json_response(error="未检测到DM数据", code=200)
    except Exception as e:
        return json_response(error=f"获取远程yuv文件并转换为png失败: {e}")
    finally:
        if isinstance(memory_buffer, io.BytesIO):
            memory_buffer.close()


@agv_web_router.get("/encode_dmdtx_file")
async def encode_dmdtx_file(data: str, size: str = "14x14",scale:int=1, types: str = "png"):
    """
    从上传的文件编码DM数据
    :param file: 上传的文件对象
    :return: 编码结果
    """
    img_io = io.BytesIO()
    try:
        if size not in _dm.all_size():
            return json_response(error=f"无效的尺寸: {size}", code=200)
        if types == "png":
            img = await _dm.encode_dmdtx(data, size, scale)
            img.save(img_io, format="PNG")
        elif types == "svg":
            img = await _dm.encode_dmdtx_svg(data, size)
            img_io.write(img.encode("utf-8"))
            types = "svg+xml"
        else:
            return json_response(error=f"无效的类型: {types}", code=200)
        img_io.seek(0)
        return StreamingResponse(img_io, media_type=f"image/{types}")
    except Exception as e:
        return json_response(error=f"编码DM数据失败: {e}", code=200)


@agv_web_router.get("/get_dmdtx_all_size")
async def get_dmdtx_all_size():
    """
    获取所有支持的尺寸
    :return: 尺寸列表
    """
    try:
        return Response(
            json.dumps(_dm.all_size(), ensure_ascii=False), media_type="application/json"
        )
    except Exception as e:
        return json_response(error=f"DM 编码依赖不可用: {e}", code=500)


@agv_web_router.post("/castor_cam_get_yuv")
async def cam_get_yuv(id: str = Body(...), idx: int = Body(0)):
    """拍摄yuv"""
    try:
        idx = int(idx)
        if idx < 0:
            return {"success": False, "error": "未知 idx"}
        ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
        if not ssh_manager:
            return {"success": False, "error": "连接失败, id不存在"}

        success, output = await ssh_manager.castor_cam_get_yuv(idx)
    except Exception as e:
        return {"success": False, "error": str(e)}
    return {"data": output, "success": success}


@agv_web_router.post("/rm_tdcl")
async def rm_tdcl(id: str = Body(..., embed=True)):
    """删除yuv"""
    try:
        ssh_manager = _ssh.SSHManager.get_ssh_manager(id)
        if not ssh_manager:
            return {"success": False, "error": "连接失败, id不存在"}
        success, output = await ssh_manager.rm_tdcl()
    except Exception as e:
        return {"success": False, "error": str(e)}
    return {"data": output, "success": success}
