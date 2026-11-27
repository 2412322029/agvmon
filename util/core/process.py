"""跨平台进程存活探测与终止辅助。

注意：Windows 上 ``os.kill(pid, 0)`` 实际会调用 ``TerminateProcess(handle, 0)``，
直接把目标进程杀掉，不能用来做“进程是否存在”的探测。因此 Windows 分支统一
使用 ``OpenProcess + GetExitCodeProcess``。
"""

from __future__ import annotations

import os
import time

_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_TERMINATE = 0x0001
_SYNCHRONIZE = 0x00100000
_ERROR_ACCESS_DENIED = 5


def _kernel32():
    import ctypes

    return ctypes.WinDLL("kernel32", use_last_error=True)


def pid_is_running(pid: int | None) -> bool:
    """判断 PID 是否仍存活。pid 为空/非法时返回 False。"""
    if not pid:
        return False

    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False

    if pid <= 0:
        return False

    if os.name == "nt":
        return _win_pid_is_running(pid)

    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _win_pid_is_running(pid: int) -> bool:
    import ctypes

    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # 权限不足说明进程存在但不可查询；其他错误按不存在处理
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True  # 查询失败时保守认为存活，避免重复启动
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def terminate_pid(pid: int | None, timeout: float = 5.0) -> bool:
    """终止指定 PID，返回是否已不在运行。拒绝当前进程和非法 PID。"""
    if not pid:
        return False

    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False

    if pid <= 0 or pid == os.getpid():
        return False

    if os.name == "nt":
        return _win_terminate_pid(pid, timeout)

    try:
        os.kill(pid, 15)
    except ProcessLookupError:
        return True
    except OSError:
        return False

    deadline = time.time() + timeout
    while time.time() < deadline:
        if not pid_is_running(pid):
            return True
        time.sleep(0.1)

    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return not pid_is_running(pid)


def _win_terminate_pid(pid: int, timeout: float) -> bool:
    import ctypes

    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(_PROCESS_TERMINATE | _SYNCHRONIZE, False, pid)
    if not handle:
        return not pid_is_running(pid)
    try:
        if not kernel32.TerminateProcess(handle, 1):
            return False
        kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        return not pid_is_running(pid)
    finally:
        kernel32.CloseHandle(handle)
