"""Makes sure Stockfish and the language model never outlive this program.

Windows keeps child processes running when their parent is closed abruptly. A
job object with "kill on close" ties them to us, however we end.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

_job = None


class _Basic(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("active", wintypes.DWORD),
                ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]


class _Extended(ctypes.Structure):
    _fields_ = [("basic", _Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]


def hold(pid: int) -> bool:
    """Ties a child process to this program. Returns whether it worked."""
    global _job
    if sys.platform != "win32":
        return False
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.OpenProcess.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    if _job is None:
        _job = k.CreateJobObjectW(None, None)
        info = _Extended()
        info.basic.flags = 0x2000  # kill on close
        k.SetInformationJobObject(_job, 9, ctypes.byref(info), ctypes.sizeof(info))
    child = k.OpenProcess(0x0101, False, pid)  # set quota and terminate
    if not child:
        return False
    ok = bool(k.AssignProcessToJobObject(_job, child))
    k.CloseHandle(child)
    return ok
