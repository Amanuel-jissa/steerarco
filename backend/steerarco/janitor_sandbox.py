"""Stack a permanent write-open seccomp restriction after container initialization.

The outer Docker default-deny profile already disallows chmod, creation syscalls,
renames, truncation, pwrite and async I/O. runc needs a writable FIFO during exec;
this additional filter activates before importing the actual janitor service.
The deployment and lock file explicitly target Linux amd64.
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform
import runpy
import sys


def restrict_write_open():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("Janitor syscall sandbox requires Linux amd64")
    class Filter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                    ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]
    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Filter))]
    # BPF_LD|BPF_W|BPF_ABS, JMP|JEQ|K, RET|K, JMP|JSET|K.
    instructions = [(0x20, 0, 0, 4), (0x15, 1, 0, 0xC000003E), (0x06, 0, 0, 0x80000000)]
    mask = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND | 0x400000
    for syscall, argument in ((2, 1), (257, 2)):  # x86_64 open and openat
        instructions.extend([(0x20, 0, 0, 0), (0x15, 0, 3, syscall),
                             (0x20, 0, 0, 16 + 8 * argument), (0x45, 0, 1, mask),
                             (0x06, 0, 0, 0x00050000 | errno.EPERM)])
    for syscall in (85, 437):  # creat, openat2: no argument-struct bypass
        instructions.extend([(0x20, 0, 0, 0), (0x15, 0, 1, syscall),
                             (0x06, 0, 0, 0x00050000 | errno.EPERM)])
    instructions.append((0x06, 0, 0, 0x7FFF0000))
    code = (Filter * len(instructions))(*(Filter(*row) for row in instructions))
    program = Program(len(instructions), code)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) != 0 or libc.prctl(22, 2, ctypes.byref(program), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Cannot install required janitor seccomp filter")


def main():
    restrict_write_open()
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        # Acceptance controller supplies code only through trusted Docker access.
        exec(compile(sys.argv[2], "<janitor-isolation-probe>", "exec"), {"__name__": "__main__"})
    else:
        sys.argv = ["steerarco.storage", "janitor", *sys.argv[1:]]
        runpy.run_module("steerarco.storage", run_name="__main__")


if __name__ == "__main__":
    main()
