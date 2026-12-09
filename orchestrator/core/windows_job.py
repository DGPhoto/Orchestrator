"""Windows process containment (not a security sandbox). Standard library only.

Use a non-inheritable named Job with KILL_ON_JOB_CLOSE. The trusted launcher
is assigned before receiving its permit, so no payload/descendant can escape
through the spawn/assignment race. A coordinator crash closes its Job handles.
This module is imported lazily on Windows; native integration tests are required.
"""
import ctypes as c
from ctypes import wintypes as w
import time


class BasicLimits(c.Structure):
    _fields_ = [('PerProcessUserTimeLimit', c.c_int64), ('PerJobUserTimeLimit', c.c_int64),
                ('LimitFlags', w.DWORD), ('MinimumWorkingSetSize', c.c_size_t),
                ('MaximumWorkingSetSize', c.c_size_t), ('ActiveProcessLimit', w.DWORD),
                ('Affinity', c.c_size_t), ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]


class IoCounters(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                                               'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class ExtendedLimits(c.Structure):
    _fields_ = [('BasicLimitInformation', BasicLimits), ('IoInfo', IoCounters),
                ('ProcessMemoryLimit', c.c_size_t), ('JobMemoryLimit', c.c_size_t),
                ('PeakProcessMemoryUsed', c.c_size_t), ('PeakJobMemoryUsed', c.c_size_t)]


class Accounting(c.Structure):
    _fields_ = [(name, c.c_int64) for name in ('TotalUserTime', 'TotalKernelTime', 'ThisPeriodTotalUserTime',
                                                'ThisPeriodTotalKernelTime')] + [(name, w.DWORD) for name in
                ('TotalPageFaultCount', 'TotalProcesses', 'ActiveProcesses', 'TotalTerminatedProcesses')]


def api():
    k = c.WinDLL('kernel32', use_last_error=True)
    signatures = {
        'CreateJobObjectW': ([c.c_void_p, w.LPCWSTR], w.HANDLE),
        'OpenJobObjectW': ([w.DWORD, w.BOOL, w.LPCWSTR], w.HANDLE),
        'SetInformationJobObject': ([w.HANDLE, c.c_int, c.c_void_p, w.DWORD], w.BOOL),
        'QueryInformationJobObject': ([w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p], w.BOOL),
        'AssignProcessToJobObject': ([w.HANDLE, w.HANDLE], w.BOOL),
        'TerminateJobObject': ([w.HANDLE, w.UINT], w.BOOL),
        'CloseHandle': ([w.HANDLE], w.BOOL),
    }
    for name, (args, ret) in signatures.items():
        f = getattr(k, name)
        f.argtypes, f.restype = args, ret
    return k


class WindowsJob:
    def __init__(self, k, handle):
        self.k, self.handle = k, handle

    @classmethod
    def create(cls, name):
        k = api()
        c.set_last_error(0)
        handle = k.CreateJobObjectW(None, name)
        err = c.get_last_error()
        if not handle:
            raise c.WinError(err)
        job = cls(k, handle)
        try:
            if err == 183:  # ERROR_ALREADY_EXISTS: never adopt another job at spawn.
                raise OSError('Job name already exists')
            info = ExtendedLimits()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(handle, 9, c.byref(info), c.sizeof(info)):
                raise c.WinError(c.get_last_error())
            return job
        except BaseException:
            job.close()
            raise

    @classmethod
    def open(cls, name):
        k = api()
        handle = k.OpenJobObjectW(0x0004 | 0x0008, False, name)  # QUERY | TERMINATE
        if not handle:
            err = c.get_last_error()
            if err == 2:  # object absent: no handles and no remaining processes
                return None
            raise c.WinError(err)
        return cls(k, handle)

    def assign(self, proc):
        # Popen retains a real process handle on Windows (not a reusable PID).
        if not self.k.AssignProcessToJobObject(self.handle, int(proc._handle)):
            raise c.WinError(c.get_last_error())

    def active(self):
        info = Accounting()
        if not self.k.QueryInformationJobObject(self.handle, 1, c.byref(info), c.sizeof(info), None):
            raise c.WinError(c.get_last_error())
        return info.ActiveProcesses

    def terminate(self):
        if not self.k.TerminateJobObject(self.handle, 1):
            if self.active():
                raise c.WinError(c.get_last_error())

    def drain(self, seconds=3):
        if self.active():
            self.terminate()
        end = time.monotonic() + seconds
        while self.active():
            if time.monotonic() >= end:
                return False
            time.sleep(.025)
        return True

    def close(self):
        if self.handle is not None:
            self.k.CloseHandle(self.handle)
            self.handle = None
