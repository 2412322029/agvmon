import asyncio
import datetime
import logging
import os
import subprocess
import sys
from ipaddress import ip_address

from util.core.config import cfg

# import time
from util.core.logger import logger
from util.core.paths import TOOL_DIR, UTIL_DIR
from util.core.projects import project_data_dir
from util.logs.parse_agvlog import output_name_for, parse_file
from util.net.rcs_web_api import RcsWebApi
# SSHManager 依赖 asyncssh，只有下载 AGV 日志 / 远程列目录时才需要，
# 延迟到对应函数内导入，避免仅打开日志分析页就加载整套 SSH 库。

agv_log_dir = str(project_data_dir() / "agvlog")
if not os.path.exists(agv_log_dir):
    os.makedirs(agv_log_dir)

PARSEZLIB_EXE = os.path.join(TOOL_DIR, "parsezlib_2_7_8.exe")


def parse_time_from_filename(filename: str):
    """
    解析时间字符串为时间对象

    Args:
        filename: 时间字符串，格式为 AGV_2026_04_24_13_01_15_CASTOR_1032

    Returns:
        datetime.datetime: 时间对象
    """
    return datetime.datetime.strptime(
        "_".join(filename.split("_")[1:7]), "%Y_%m_%d_%H_%M_%S"
    )


def _parse_agv_log_python(log_file_path: str, txt_file_path: str | None, carid: str):
    """用纯 Python 实现（parse_agvlog）解压，行为对齐原 exe。

    parse_file() 不抛异常，失败信息在 ParseResult 里，这里翻译回异常，
    以保持调用方（backend/api/log_parser.py）的 400/404/500 映射不变。
    """
    res = parse_file(log_file_path, txt_file_path, overwrite=True)
    if not res.ok:
        # 失败时可能已写出半成品，删掉，避免下次被缓存命中当成成功
        partial = res.dst or txt_file_path
        if partial and os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass
        raise Exception(f"解析失败: {res.error}")

    logger.info(
        f"解析AGV日志文件 {os.path.basename(log_file_path)} 完成(python): "
        f"{res.chunks} 块, {res.in_bytes} -> {res.out_bytes} 字节"
    )
    return res.dst or txt_file_path, carid


def _parse_agv_log_exe(log_file_path: str, carid: str):
    """备选实现：调用原 parsezlib_2_7_8.exe（Windows 专用二进制）。

    由 config.toml 的 [agvlog] parser = "exe" 启用；非 Windows 平台会在
    parse_agv_log 入口处自动回退纯 Python 实现（Linux 包不携带该 exe）。
    """
    if not os.path.exists(PARSEZLIB_EXE):
        raise FileNotFoundError(f"parsezlib 工具不存在: {PARSEZLIB_EXE}")

    log_dir = os.path.dirname(log_file_path)
    log_filename = os.path.basename(log_file_path)

    try:
        result = subprocess.run(
            [PARSEZLIB_EXE, log_filename],
            cwd=log_dir,
            capture_output=True,
            text=True,
            check=True,
        )
        logger.info(f"解析AGV日志文件 {log_filename} 输出: {result.stdout.strip()}")

        # exe 按 0x4013c0 规则命名输出：{文件名后4位}_{去掉后5位的原名}.txt
        try:
            txt_file_path = os.path.join(
                log_dir, output_name_for(log_filename, rule="exe")
            )
        except ValueError:
            txt_file_path = None
        if txt_file_path and os.path.exists(txt_file_path):
            return txt_file_path, carid

        # 文件名不足以推出输出名时，退回目录下最新的 txt
        txt_files = [f for f in os.listdir(log_dir) if f.endswith(".txt")]
        if txt_files:
            txt_files.sort(
                key=lambda x: os.path.getmtime(os.path.join(log_dir, x)), reverse=True
            )
            return os.path.join(log_dir, txt_files[0]), carid

        raise Exception("解析成功但未找到生成的 txt 文件")

    except subprocess.CalledProcessError as e:
        raise Exception(f"解析失败: {e.stderr.strip()}")
    except Exception as e:
        raise Exception(f"解析过程出错: {str(e)}")


def parse_agv_log(log_filename: str):
    """
    解析 AGV 日志文件，生成 txt。

    默认用内置的纯 Python 实现（util/logs/parse_agvlog.py，输出与原 exe 逐字节
    一致）；把 config.toml 的 [agvlog] parser 设为 "exe" 可切回原
    parsezlib_2_7_8.exe（util/tool/，仅 Windows 携带；非 Windows 平台自动
    回退 python 实现），作为备选。

    Args:
        log_filename: AGV 日志文件名

    Returns:
        tuple: (生成的 txt 文件路径, AGV编号)
    """
    if not log_filename.startswith("AGV_"):
        raise ValueError(f"AGV 日志文件名必须以 AGV_ 开头: {log_filename}")
    carid = log_filename.split("_CASTOR_")[1]

    # 先检查当前目录（util/）
    log_file_path = os.path.join(UTIL_DIR, log_filename)
    if not os.path.exists(log_file_path):
        # 再检查 data/agvlog 目录
        log_file_path = os.path.join(agv_log_dir, log_filename)
        if not os.path.exists(log_file_path):
            raise FileNotFoundError(f"AGV 日志文件不存在: {log_file_path}")

    # 获取文件所在目录
    log_dir = os.path.dirname(log_file_path)
    log_filename = os.path.basename(log_file_path)

    # 输出名只推算一次：output_name_for(rule="exe") 就是原 exe 0x4013c0 的规则，
    # 对任意设备号位数都与 exe 实际写出的文件名一致（原实现用 parts[-1].isdigit()
    # 近似预测，设备号非 4 位时会猜错并退化到"取目录下最新 txt"，可能拿到别的车的
    # 解析结果）。
    try:
        txt_file_path = os.path.join(log_dir, output_name_for(log_filename, rule="exe"))
    except ValueError:
        txt_file_path = None

    if txt_file_path and os.path.exists(txt_file_path):
        logger.info(f"AGV日志文件 {log_filename} 已解析，直接返回 txt 文件")
        return txt_file_path, carid

    mode = (cfg.get("agvlog.parser") or "python").strip().lower()
    if mode not in ("python", "exe"):
        logger.warning(f"未知的 agvlog.parser={mode!r}，改用 python 解析器")
        mode = "python"

    # parsezlib_2_7_8.exe 是 Windows 专用二进制（Linux 包不携带，见 build_nuitka.py），
    # 非 Windows 平台无论配置如何都走纯 Python 实现
    if mode == "exe" and sys.platform != "win32":
        logger.warning("parsezlib exe 仅 Windows 可用，当前平台自动改用 python 解析器")
        mode = "python"

    if mode == "exe":
        return _parse_agv_log_exe(log_file_path, carid)
    return _parse_agv_log_python(log_file_path, txt_file_path, carid)


def parse_agv_logs(log_filenames: list[str]):
    if len(log_filenames) == 0:
        raise ValueError("AGV 日志文件列表不能为空")
    if len(log_filenames) > 5:
        raise ValueError("AGV 日志文件列表最多只能包含5个文件")
    if len(set(log_filenames)) != len(log_filenames):
        raise ValueError("AGV 日志文件列表中包含重复文件")

    carids = []
    for log_filename in log_filenames:
        carid = log_filename.split("_CASTOR_")[1]
        carids.append(carid)
    if len(set(carids)) != 1:
        raise ValueError(
            f"AGV 日志文件必须是同一个AGV的多个文件,当前文件包含多个AGV编号: {set(carids)}"
        )
    carid = carids[0]
    # 按时间排序
    log_filenames.sort(key=lambda x: parse_time_from_filename(x))

    txt_files = []
    for log_filename in log_filenames:
        txt_file_path, _ = parse_agv_log(log_filename)
        txt_files.append(txt_file_path)
    return txt_files, carid


def find_str(log_file_paths: list[str], search_pattern):
    """
    高效查找日志文件中包含指定字符串 的所有行

    Args:
        log_file_paths: 日志文件路径列表

    Returns:
        list: 包含匹配行的列表，每个元素为 (行号, 行内容)
    """
    matching_lines = []
    for log_file_path in log_file_paths:
        if not os.path.exists(log_file_path):
            logger.warning(f"日志文件不存在: {log_file_path}")
            continue

        # 使用生成器逐行读取，避免一次性加载整个文件到内存
        with open(log_file_path, "r", encoding="utf-8", errors="ignore") as f:
            for line_number, line in enumerate(f, 1):
                if search_pattern in line:
                    matching_lines.append((line_number, line.strip()))

    return matching_lines


def parse_pio_log_line(log_line):
    """
    解析AGV PIO检查日志行

    Args:
        log_line: 日志行字符串，格式如：[2026-04-24 15:19:00][60984][NOTIC][ROL]agv_check_pio_input result 1 pio_value 8d

    Returns:
        dict: 包含解析结果的字典，包括：
            - time: 时间字符串
            - line_number: 日志轮转行数
            - pio_result: 得到的pio值
            - pio_value: 需要的pio值
    """
    import re

    # 匹配日志行格式
    pattern = r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]\[(\d+)\]\[NOTIC\]\[ROL\]agv_check_pio_input result ([0-9a-fA-F]+) pio_value ([0-9a-fA-F]+)"
    match = re.match(pattern, log_line)

    if not match:
        raise ValueError(f"无效的日志行格式: {log_line}")

    return {
        "time": match.group(1),
        "line_number": int(match.group(2)),
        "pio_result": int(match.group(3), 16),
        "pio_value": int(match.group(4), 16),
    }


def list_agv_logs():
    """
    列出 agvlog 目录下的所有日志文件

    Returns:
        list[dict]: 文件信息列表，每个元素包含：
            - filename: 文件名
            - path: 完整路径
            - size: 文件大小（字节）
            - mtime: 最后修改时间（ISO格式）
            - is_dir: 是否为目录
    """
    if not os.path.exists(agv_log_dir):
        logger.warning(f"AGV日志目录不存在: {agv_log_dir}")
        return []

    files = []
    for name in os.listdir(agv_log_dir):
        full_path = os.path.join(agv_log_dir, name)
        stat = os.stat(full_path)
        files.append({
            "filename": name,
            "path": full_path,
            "size": stat.st_size,
            "mtime": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(),
            "is_dir": os.path.isdir(full_path),
        })

    # 按修改时间降序排序
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return files


def delete_agv_logs(log_filenames: list[str] | None = None):
    """
    删除 agvlog 目录下的日志文件

    Args:
        log_filenames: 要删除的文件名列表。为 None 时删除所有文件（含子目录）。

    Returns:
        list[str]: 成功删除的文件路径列表

    Raises:
        FileNotFoundError: 指定的文件不存在时
    """
    if not os.path.exists(agv_log_dir):
        logger.warning(f"AGV日志目录不存在: {agv_log_dir}")
        return []

    deleted = []

    if log_filenames is None:
        # 删除所有文件
        for name in os.listdir(agv_log_dir):
            full_path = os.path.join(agv_log_dir, name)
            try:
                if os.path.isdir(full_path):
                    import shutil
                    shutil.rmtree(full_path)
                else:
                    os.remove(full_path)
                deleted.append(full_path)
                logger.info(f"已删除AGV日志: {full_path}")
            except Exception as e:
                logger.error(f"删除AGV日志失败 {full_path}: {e}")
    else:
        # 删除指定文件
        for filename in log_filenames:
            full_path = os.path.join(agv_log_dir, filename)
            if not os.path.exists(full_path):
                raise FileNotFoundError(f"AGV日志文件不存在: {full_path}")
            try:
                if os.path.isdir(full_path):
                    import shutil
                    shutil.rmtree(full_path)
                else:
                    os.remove(full_path)
                deleted.append(full_path)
                logger.info(f"已删除AGV日志: {full_path}")
            except Exception as e:
                logger.error(f"删除AGV日志失败 {full_path}: {e}")

    return deleted


def merge_pio_logs(log_lines):
    """
    合并result和pio_value相同的日志行

    Args:
        log_lines: 日志行列表，每个元素为 (行号, 行内容)

    Returns:
        list: 合并后的结果列表，每个元素为：
            {
                'start_time': 开始时间,
                'end_time': 结束时间,
                'start_line': 开始行号,
                'end_line': 结束行号,
                'pio_result': 得到的pio值（十进制）,
                'pio_result_bin': 得到的pio值（二进制）,
                'pio_value': 需要的pio值（16进制）,
                'pio_value_bin': 需要的pio值（二进制）,
                'count': 合并的行数
            }
    """
    if not log_lines:
        return []

    # 先解析所有日志行
    parsed_logs = []
    for line_num, line in log_lines:
        try:
            parsed = parse_pio_log_line(line)
            parsed_logs.append(parsed)
        except ValueError:
            continue

    if not parsed_logs:
        return []
    if len(parsed_logs) != len(log_lines):
        logger.warning(
            f"解析日志行时，正则表达式发现 {len(parsed_logs)} 条有效记录，与包含指定关键字日志行数 {len(log_lines)} 不匹配"
        )
    # 按时间排序
    parsed_logs.sort(key=lambda x: x["time"] or "")
    return merge_pio_records(parsed_logs)


def merge_pio_records(parsed_logs):
    """合并已解析的 PIO 记录（result 和 pio_value 相同的连续记录）。"""
    merged = []
    current_group = None

    for log in parsed_logs:
        key = (log["pio_result"], log["pio_value"])

        if not current_group:
            # 开始新组
            # 将16进制转换为二进制
            try:
                pio_value_bin = bin(log["pio_value"])[2:].zfill(8)  # 8位二进制
            except ValueError:
                pio_value_bin = log["pio_value"]

            # 将得到的pio值转换为二进制
            pio_result_bin = bin(log["pio_result"])[2:].zfill(8)  # 8位二进制

            current_group = {
                "start_time": log["time"],
                "end_time": log["time"],
                "start_line": log["line_number"],
                "end_line": log["line_number"],
                "pio_result": log["pio_result"],
                "pio_result_bin": pio_result_bin,
                "pio_value": log["pio_value"],
                "pio_value_bin": pio_value_bin,
                "count": 1,
            }
        else:
            current_key = (current_group["pio_result"], current_group["pio_value"])
            if current_key == key:
                # 同一组，更新结束时间和行数
                current_group["end_time"] = log["time"]
                current_group["end_line"] = log["line_number"]
                current_group["count"] += 1
            else:
                # 不同组，保存当前组并开始新组
                merged.append(current_group)

                # 将16进制转换为二进制
                try:
                    pio_value_bin = bin(log["pio_value"])[2:].zfill(8)  # 8位二进制
                except ValueError:
                    pio_value_bin = log["pio_value"]

                # 将得到的pio值转换为二进制
                pio_result_bin = bin(log["pio_result"])[2:].zfill(8)  # 8位二进制

                current_group = {
                    "start_time": log["time"],
                    "end_time": log["time"],
                    "start_line": log["line_number"],
                    "end_line": log["line_number"],
                    "pio_result": log["pio_result"],
                    "pio_result_bin": pio_result_bin,
                    "pio_value": log["pio_value"],
                    "pio_value_bin": pio_value_bin,
                    "count": 1,
                }

    # 保存最后一组
    if current_group:
        merged.append(current_group)

    return merged


def get_pio_result(filenames: list[str]):
    """
    从日志文件中提取pio_result合并分析

    Args:
        filenames: 日志文件列表

    Returns:
        list: 包含pio_result的列表
    """
    log_filenames, carid = parse_agv_logs(filenames)
    logger.info(f"parsed AGV ID: {carid}")
    # 从文件中查找并解析日志行
    lines = find_str(log_filenames, "agv_check_pio_input")
    logger.info(f"找到 {len(lines)} 行包含 agv_check_pio_input")
    merged_logs = merge_pio_logs(lines)
    return merged_logs


async def download_agv_logs(
    ip_or_carid: str,
    filenames: list[str] = [],
    prefix: str = "/mnt/agv_log/",
    new_count=1,
    is_agvlog=True,
):
    """
     从AGV下载日志文件
    : ip_or_carid: AGV IP地址
    : new_count: 最新的几个文件
    : filenames: 日志文件列表
    : prefix: 日志文件路径前缀，默认"/mnt/agv_log/"
    :return: 下功下载的文件列表
    """
    from util.net.ssh import SSHManager

    if "." not in ip_or_carid and 0 < len(ip_or_carid) < 6:
        ip = await getip_from_carid(ip_or_carid)
    else:
        ip = ip_or_carid
    if not ip_address(ip):
        raise ValueError(f"IP地址 {ip_or_carid} 无效")
    carid = ip_or_carid if "." not in ip_or_carid else None
    if is_agvlog:
        for filename in filenames:
            if not filename.startswith("AGV_"):
                raise ValueError(f"文件 {filename} 不以AGV_开头!")
    ssh_manager = SSHManager(ip, username="root", password="")
    if not prefix.endswith("/"):
        prefix += "/"

    def format_size(size):
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.2f} {unit}"
            size /= 1024
        return f"{size:.2f} TB"

    def progress_callback(downloaded: int, total: int):
        if total > 0:
            # time.sleep(0.5)
            percentage = (downloaded / total) * 100
            print(
                f"\r下载进度: {percentage:.1f}% ({format_size(downloaded)}/{format_size(total)})",
                end="",
                flush=True,
            )
        else:
            print(f"\r已下载: {format_size(downloaded)}", end="", flush=True)

    try:
        success_download_file = []
        await ssh_manager.agv_auto_connect()
        if not filenames:  # 如果没有指定文件名，从AGV获取最新文件
            res = await ssh_manager.list_directory(path=f"/{prefix.strip('/')}")
            agv_files = [
                f
                for f in res
                if f.get("is_file") and f.get("name", "").startswith("AGV_")
            ]
            agv_files.sort(
                key=lambda x: parse_time_from_filename(x["name"]), reverse=True
            )
            filenames = [f["name"] for f in agv_files[:new_count]]
            logger.info(f"找到 {len(filenames)} 个最新AGV日志文件: {filenames}")
        existsfile = os.listdir(agv_log_dir)
        for filename in filenames:
            if is_agvlog and carid and not filename.endswith(carid):
                logger.warning(f"文件 {filename} 不匹配AGV ID {carid}, 跳过")
                continue

            if filename in existsfile:
                logger.info(f"文件已存在: {filename}, 跳过")
                success_download_file.append(filename)
                continue
            logger.info(f"开始下载: {filename}")
            success = await ssh_manager.download_file(
                remote_path=f"{prefix}{filename}",
                local_path=agv_log_dir,
                callback=progress_callback,
            )
            print()
            if not success:
                logger.error(f"下载日志失败: {filename}")
                continue
            else:
                logger.info(f"下载日志成功: {filename}")
                success_download_file.append(filename)
        logger.info(f"成功下载 {len(success_download_file)} 个文件")
        return success_download_file
    finally:
        await ssh_manager.disconnect()


async def lsagv(ip_or_carid, path="/mnt"):
    #TODO path需做安全过滤
    from util.net.ssh import SSHManager

    if "." not in ip_or_carid and 0 < len(ip_or_carid) < 6:
        ip = await getip_from_carid(ip_or_carid)
    else:
        ip = ip_or_carid
    if not ip_address(ip):
        raise ValueError(f"IP地址 {ip_or_carid} 无效")
    ssh_manager = SSHManager(ip, username="root", password="")
    await ssh_manager.agv_auto_connect()
    try:
        output, err = await ssh_manager.execute_command_text(f"ls -l {path}", timeout=5)
        if not err:
            print(output)
        else:
            print(err)
    finally:
        await ssh_manager.disconnect()


pio_info_map = [
    "正常状态  ",
    "上仓位    ",
    "下仓位    ",
    "上料请求  ",
    "下料请求  ",
    "滚动信号  ",
    "完成信号  ",
    "tray盘大小",
]


def format_binary_comparison(result_bin, value_bin):
    result_bin = result_bin.zfill(len(result_bin))
    value_bin = value_bin.zfill(len(value_bin))
    lines = []
    for idx in range(len(result_bin)):
        r_bit = result_bin[idx]
        v_bit = value_bin[idx]
        bit_pos = len(result_bin) - 1 - idx
        if r_bit != v_bit:
            lines.append(
                f" {bit_pos} {pio_info_map[::-1][idx]} : {r_bit} | {v_bit} \033[31m[X]\033[0m "
            )
        else:
            lines.append(
                f" {bit_pos} {pio_info_map[::-1][idx]} : {r_bit} | {v_bit} \033[32m[√]\033[0m"
            )
    return "\n".join(lines[::-1])


def browse_merged_info(merged_logs):

    if not merged_logs:
        print("没有数据")
        return

    total = len(merged_logs)
    current = 0

    def show_page(idx):
        import os

        os.system("cls" if os.name == "nt" else "clear")
        group = merged_logs[idx]
        print(f"\n组 {idx + 1}/{total}:", flush=True)
        print(
            f"[{group['start_time']} ~ {group['end_time']}], line ({group['start_line']} ~ {group['end_line']}) 合并行数: {group['count']}",
            flush=True,
        )
        print(
            f"  得到,需要的pio值(16进制): {group['pio_result']:#x}, {group['pio_value']:#x}",
            flush=True,
        )
        print(
            format_binary_comparison(group["pio_result_bin"], group["pio_value_bin"]),
            flush=True,
        )
        print("\n--- a: 上一页 | d: 下一页 | q: 退出 ---", flush=True)

    show_page(current)

    while True:
        try:
            import msvcrt

            key = msvcrt.getch()
            if key == b"a" and current > 0:
                current -= 1
                show_page(current)
            elif key == b"d" and current < total - 1:
                current += 1
                show_page(current)
            elif key == b"q":
                break
        except ImportError:
            import sys
            import termios
            import tty

            def get_key():
                fd = sys.stdin.fileno()
                old_settings = termios.tcgetattr(fd)
                try:
                    tty.setraw(fd)
                    ch = sys.stdin.read(1)
                finally:
                    termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                return ch

            key = get_key()
            if key == "a" and current > 0:
                current -= 1
                show_page(current)
            elif key == "d" and current < total - 1:
                current += 1
                show_page(current)
            elif key == "q":
                break


def print_merged_info(merged_logs):
    for i, group in enumerate(merged_logs, 1):
        print(f"\n组 {i}:")
        print(
            f"[{group['start_time']} ~ {group['end_time']}], line ({group['start_line']} ~ {group['end_line']}) 合并行数: {group['count']}"
        )
        print(
            f"  得到,需要的pio值(16进制): {group['pio_result']:#x}, {group['pio_value']:#x}"
        )
        print(format_binary_comparison(group["pio_result_bin"], group["pio_value_bin"]))


async def getip_from_carid(carid: str) -> str:
    rcs_web_api = RcsWebApi(
        username=cfg.get("rcms.username"),
        password=cfg.get("rcms.password"),
    )
    async with rcs_web_api:
        await rcs_web_api.login(rcs_web_api.username, rcs_web_api.password)
        data = await rcs_web_api.get_agv(agvid=carid)
        if data.get("code") == "0":
            ip = data.get("data")[0].get("robotIp")
            return ip
        else:
            logger.error(f"查找小车ip失败:{data}")
            return None


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    files = asyncio.run(
        download_agv_logs(
            "172.26.126.120",
            prefix=agv_log_dir.replace(os.sep, "/") + "/",
            new_count=2,
        )
    )
    merged_logs = get_pio_result(files)
    print_merged_info(merged_logs)
