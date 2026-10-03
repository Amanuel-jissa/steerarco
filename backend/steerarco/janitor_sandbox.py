"""Stack a permanent write-open seccomp restriction after container initialization.

The outer Docker default-deny profile already disallows chmod, creation syscalls,
renames, truncation, pwrite and async I/O. runc needs a writable FIFO during exec;
this additional filter activates before importing the actual janitor service.
Both supported Linux ABIs enforce the same restrictions. Unsupported ABIs fail
closed; this runs inside Docker's Linux VM on macOS, never on the Darwin kernel.
"""
from __future__ import annotations

import ctypes
import errno
import platform
import runpy
import sys


def filter_instructions(machine: str) -> list[tuple[int, int, int, int]]:
    # Linux UAPI: asm/unistd_64.h, asm-generic/unistd.h and linux/audit.h.
    # aarch64 has openat (56), but no legacy open/creat syscalls.
    if machine == "x86_64":
        audit_arch, opens, blocked = 0xC000003E, ((2, 1), (257, 2)), (85, 437)
    elif machine in ("aarch64", "arm64"):
        audit_arch, opens, blocked = 0xC00000B7, ((56, 2),), (437,)
    else:
        raise RuntimeError("Janitor syscall sandbox requires native Linux amd64 or arm64")
    # BPF_LD|BPF_W|BPF_ABS, JMP|JEQ|K, RET|K, JMP|JSET|K.
    instructions = [(0x20, 0, 0, 4), (0x15, 1, 0, audit_arch), (0x06, 0, 0, 0x80000000)]
    if machine == "x86_64":
        # x32 uses the x86_64 audit value with a different syscall-number bit.
        # Reject that ABI too, so its open calls cannot bypass this 64-bit table.
        instructions.extend([(0x20, 0, 0, 0), (0x45, 0, 1, 0x40000000),
                             (0x06, 0, 0, 0x80000000)])
    # Linux flags: WRONLY, RDWR, CREAT, TRUNC, APPEND and __O_TMPFILE.
    mask = 0x1 | 0x2 | 0x40 | 0x200 | 0x400 | 0x400000
    for syscall, argument in opens:
        instructions.extend([(0x20, 0, 0, 0), (0x15, 0, 3, syscall),
                             (0x20, 0, 0, 16 + 8 * argument), (0x45, 0, 1, mask),
                             (0x06, 0, 0, 0x00050000 | errno.EPERM)])
    for syscall in blocked:  # creat/openat2: no argument-struct bypass
        instructions.extend([(0x20, 0, 0, 0), (0x15, 0, 1, syscall),
                             (0x06, 0, 0, 0x00050000 | errno.EPERM)])
    instructions.append((0x06, 0, 0, 0x7FFF0000))
    return instructions


def restrict_write_open():
    if platform.system() != "Linux":
        raise RuntimeError("Janitor syscall sandbox requires native Linux amd64 or arm64")
    instructions = filter_instructions(platform.machine())
    class Filter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                    ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]
    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Filter))]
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
