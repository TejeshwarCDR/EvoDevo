"""The few kernel32 calls the Windows runtime needs, through ctypes (Amendment 3, F2). Stdlib only.

Nothing here runs at import time, so the module imports on every platform;
each function loads kernel32 when first called and raises
:class:`~evodevo.platform.base.PlatformError` off Windows. Tests replace these
functions with fakes; the real calls are exercised only on a Windows machine
(see docs/campaign_prep/a3/reports/F2.md for what that leaves unverified).

Handles are declared as ``c_void_p`` throughout: without explicit
``restype``/``argtypes`` ctypes truncates 64-bit handles to 32 bits.
"""
from __future__ import annotations

import ctypes
import functools

from .base import PlatformError, is_windows

# Access rights, flags and constants (winnt.h / winbase.h / processthreadsapi.h).
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_INSUFFICIENT_BUFFER = 122
JOB_OBJECT_QUERY = 0x0004
JOB_OBJECT_TERMINATE = 0x0008
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
RELATION_PROCESSOR_CORE = 0
PROCESS_SET_INFORMATION = 0x0200
PROCESS_POWER_THROTTLING = 4               # PROCESS_INFORMATION_CLASS ProcessPowerThrottling
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimit), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _PowerThrottling(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_uint32), ("ControlMask", ctypes.c_uint32), ("StateMask", ctypes.c_uint32)]


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_uint32), ("BatteryFullLifeTime", ctypes.c_uint32)]


@functools.lru_cache(maxsize=1)
def _kernel32():
    if not is_windows():
        raise PlatformError("kernel32 is only available on Windows")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    HANDLE, BOOL, DWORD = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32
    signatures = {
        "OpenProcess": (HANDLE, [DWORD, BOOL, DWORD]),
        "CloseHandle": (BOOL, [HANDLE]),
        "GetExitCodeProcess": (BOOL, [HANDLE, ctypes.POINTER(DWORD)]),
        "TerminateProcess": (BOOL, [HANDLE, ctypes.c_uint]),
        "GetCurrentProcess": (HANDLE, []),
        "CreateMutexW": (HANDLE, [ctypes.c_void_p, BOOL, ctypes.c_wchar_p]),
        "CreateJobObjectW": (HANDLE, [ctypes.c_void_p, ctypes.c_wchar_p]),
        "OpenJobObjectW": (HANDLE, [DWORD, BOOL, ctypes.c_wchar_p]),
        "SetInformationJobObject": (BOOL, [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]),
        "AssignProcessToJobObject": (BOOL, [HANDLE, HANDLE]),
        "TerminateJobObject": (BOOL, [HANDLE, ctypes.c_uint]),
        "SetPriorityClass": (BOOL, [HANDLE, DWORD]),
        "GetProcessTimes": (BOOL, [HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4),
        "GetSystemPowerStatus": (BOOL, [ctypes.POINTER(_PowerStatus)]),
        "GetLogicalProcessorInformationEx": (BOOL, [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(DWORD)]),
        "SetThreadExecutionState": (DWORD, [DWORD]),
        "GetTickCount64": (ctypes.c_ulonglong, []),
        "GlobalMemoryStatusEx": (BOOL, [ctypes.POINTER(_MemoryStatusEx)]),
        "SetProcessInformation": (BOOL, [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]),
        "GetProcessInformation": (BOOL, [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]),
    }
    for name, (restype, argtypes) in signatures.items():
        function = getattr(k, name)
        function.restype, function.argtypes = restype, argtypes
    return k


def _error(what):
    code = ctypes.get_last_error()
    return OSError(code, f"{what} failed (Windows error {code})")


def pid_alive(pid: int) -> bool:
    """True while ``pid`` runs. Never sends anything to the process.

    (``os.kill(pid, 0)`` must not be used on Windows: signal 0 is CTRL_C_EVENT there.)"""
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED  # exists, owned by someone else
    try:
        code = ctypes.c_uint32()
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(handle)


def terminate_pid(pid: int, exit_code: int = 1) -> bool:
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not handle:
        return False
    try:
        return bool(k.TerminateProcess(handle, exit_code))
    finally:
        k.CloseHandle(handle)


def claim_singleton(name: str) -> bool:
    """Hold a named Windows object until this process exits."""
    k = _kernel32()
    ctypes.set_last_error(0)
    handle = k.CreateMutexW(None, False, name)
    if not handle:
        raise _error("CreateMutexW")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        k.CloseHandle(handle)
        return False
    return True  # Windows closes the non-inheritable handle when this process exits


def create_kill_on_close_job(name: str | None):
    """A job object whose processes all die when its last handle closes. Returns the handle."""
    k = _kernel32()
    job = k.CreateJobObjectW(None, name)
    if not job:
        raise _error("CreateJobObjectW")
    info = _ExtendedLimit()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                                     ctypes.byref(info), ctypes.sizeof(info)):
        error = _error("SetInformationJobObject")
        k.CloseHandle(job)
        raise error
    return job


def assign_current_process(job) -> None:
    k = _kernel32()
    if not k.AssignProcessToJobObject(job, k.GetCurrentProcess()):
        raise _error("AssignProcessToJobObject")


def terminate_job(name: str, exit_code: int = 1) -> bool:
    """Kill every process in the named job. False when no such job exists."""
    k = _kernel32()
    job = k.OpenJobObjectW(JOB_OBJECT_TERMINATE | JOB_OBJECT_QUERY, False, name)
    if not job:
        return False
    try:
        if not k.TerminateJobObject(job, exit_code):
            raise _error("TerminateJobObject")
        return True
    finally:
        k.CloseHandle(job)


def set_current_priority_below_normal() -> None:
    k = _kernel32()
    if not k.SetPriorityClass(k.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS):
        raise _error("SetPriorityClass")


def _throttling_handle(k, pid, access):
    if pid is None:
        return k.GetCurrentProcess(), False
    handle = k.OpenProcess(access, False, int(pid))
    if not handle:
        raise _error("OpenProcess")
    return handle, True


def disable_power_throttling(pid=None) -> None:
    """3.2a (LAB2-W2): opt a process (default: this one) out of Windows power throttling (EcoQoS).

    Windows 11 throttles hidden BELOW_NORMAL processes by its own heuristic: on lab2, 22 such workers got
    about 0.4 core each. Explicitly turning execution-speed throttling off gives each a full core. It
    changes only how fast a process runs, never what it computes."""
    k = _kernel32()
    handle, close = _throttling_handle(k, pid, PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION)
    try:
        state = _PowerThrottling(PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED, 0)
        if not k.SetProcessInformation(handle, PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)):
            raise _error("SetProcessInformation")
    finally:
        if close:
            k.CloseHandle(handle)


def power_throttling_state(pid=None) -> tuple:
    """(ControlMask, StateMask) of a process's power throttling; (1, 0) = explicitly off."""
    k = _kernel32()
    handle, close = _throttling_handle(k, pid, PROCESS_QUERY_LIMITED_INFORMATION)
    try:
        state = _PowerThrottling(PROCESS_POWER_THROTTLING_CURRENT_VERSION, 0, 0)
        if not k.GetProcessInformation(handle, PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state)):
            raise _error("GetProcessInformation")
        return int(state.ControlMask), int(state.StateMask)
    finally:
        if close:
            k.CloseHandle(handle)


def process_cpu_seconds(pid: int) -> float:
    """User plus kernel CPU time of ``pid`` in seconds."""
    k = _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        raise _error("OpenProcess")
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not k.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            raise _error("GetProcessTimes")
        return (times[2].value + times[3].value) / 1e7  # 100 ns units
    finally:
        k.CloseHandle(handle)


def power_status() -> dict:
    """GetSystemPowerStatus, raw: ac_line (0/1/255), battery_flag, percent (255 unknown), seconds_left."""
    k = _kernel32()
    status = _PowerStatus()
    if not k.GetSystemPowerStatus(ctypes.byref(status)):
        raise _error("GetSystemPowerStatus")
    seconds = status.BatteryLifeTime
    return {"ac_line": status.ACLineStatus, "battery_flag": status.BatteryFlag,
            "percent": status.BatteryLifePercent, "seconds_left": None if seconds == 0xFFFFFFFF else seconds}


def physical_core_count() -> int:
    k = _kernel32()
    length = ctypes.c_uint32(0)
    k.GetLogicalProcessorInformationEx(RELATION_PROCESSOR_CORE, None, ctypes.byref(length))
    if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER or not length.value:
        raise _error("GetLogicalProcessorInformationEx (size)")
    buffer = ctypes.create_string_buffer(length.value)
    if not k.GetLogicalProcessorInformationEx(RELATION_PROCESSOR_CORE, buffer, ctypes.byref(length)):
        raise _error("GetLogicalProcessorInformationEx")
    return count_core_records(buffer.raw[:length.value])


def count_core_records(raw: bytes) -> int:
    """Count RelationProcessorCore records in a SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX buffer."""
    count, offset = 0, 0
    while offset + 8 <= len(raw):
        relationship = int.from_bytes(raw[offset:offset + 4], "little")
        size = int.from_bytes(raw[offset + 4:offset + 8], "little")
        if size <= 0:
            break
        count += relationship == RELATION_PROCESSOR_CORE
        offset += size
    return count


def keep_system_awake() -> None:
    """Prevent idle sleep for as long as the calling thread's process runs."""
    k = _kernel32()
    if not k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED):
        raise _error("SetThreadExecutionState")


def uptime_seconds() -> float:
    """Seconds since boot (GetTickCount64; includes time asleep), for the boot time (F3)."""
    return _kernel32().GetTickCount64() / 1000.0


def memory_status() -> dict:
    """F4: GlobalMemoryStatusEx: total and available physical memory, in bytes."""
    k = _kernel32()
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not k.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise _error("GlobalMemoryStatusEx")
    return {"total": int(status.ullTotalPhys), "available": int(status.ullAvailPhys)}
