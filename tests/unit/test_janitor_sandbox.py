"""Both Linux syscall ABIs must enforce the same read-only-open boundary."""
import errno
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys

import pytest

from steerarco.janitor_sandbox import filter_instructions, restrict_write_open


def evaluate(machine, audit_arch, syscall, arguments=()):
    """Small independent classic-BPF evaluator over a Linux seccomp_data record."""
    data = struct.pack("<IIQ6Q", syscall, audit_arch, 0,
                       *(tuple(arguments) + (0,) * (6 - len(arguments))))
    program = filter_instructions(machine)
    accumulator = 0
    pc = 0
    for _ in range(len(program)):
        code, yes, no, operand = program[pc]
        pc += 1
        if code == 0x20:  # LD W ABS
            accumulator = struct.unpack_from("<I", data, operand)[0]
        elif code == 0x15:  # JEQ K
            pc += yes if accumulator == operand else no
        elif code == 0x45:  # JSET K
            pc += yes if accumulator & operand else no
        elif code == 0x06:  # RET K
            return operand
        else:
            raise AssertionError(f"Unexpected BPF instruction: {code}")
    raise AssertionError("Filter did not terminate")


@pytest.mark.parametrize("machine,arch,number,position", [
    ("x86_64", 0xC000003E, 2, 1),    # open(path, flags, mode)
    ("x86_64", 0xC000003E, 257, 2),  # openat(dir, path, flags, mode)
    ("aarch64", 0xC00000B7, 56, 2),
])
def test_every_write_open_flag_is_denied_but_reads_are_permitted(machine, arch, number, position):
    # Values are Linux UAPI flags, independent of the test host's os.O_* values.
    for flags in (0, 0x80000, 0x10000, 0x200000):  # RDONLY/CLOEXEC/DIRECTORY/PATH
        args = [0, 0, 0, 0]
        args[position] = flags
        assert evaluate(machine, arch, number, args) == 0x7FFF0000
    for write_flag in (1, 2, 0x40, 0x200, 0x400, 0x400000):
        for read_flags in (0, 0x80000, 0x10000):
            args = [0, 0, 0, 0]
            args[position] = write_flag | read_flags
            assert evaluate(machine, arch, number, args) == 0x00050000 | errno.EPERM


@pytest.mark.parametrize("machine,arch,blocked,allowed", [
    ("x86_64", 0xC000003E, (85, 437), (0, 3, 87, 263)),
    ("aarch64", 0xC00000B7, (437,), (63, 57, 35)),
])
def test_structured_open_is_blocked_and_read_close_delete_remain_available(machine, arch, blocked, allowed):
    for syscall in blocked:
        assert evaluate(machine, arch, syscall) == 0x00050000 | errno.EPERM
    for syscall in allowed:
        assert evaluate(machine, arch, syscall) == 0x7FFF0000


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_foreign_abis_are_killed(machine):
    for arch in (0x40000003, 0x40000028, 0, 0xC000003E if machine == "aarch64" else 0xC00000B7):
        assert evaluate(machine, arch, 0) == 0x80000000


def test_x32_cannot_bypass_the_x86_64_syscall_table():
    for syscall in (2, 257, 437):
        assert evaluate("x86_64", 0xC000003E, 0x40000000 | syscall) == 0x80000000


def test_unsupported_platform_fails_before_loading_libc(monkeypatch):
    with pytest.raises(RuntimeError, match="native Linux"):
        filter_instructions("riscv64")
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    with pytest.raises(RuntimeError, match="native Linux"):
        restrict_write_open()


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires an actual Linux kernel")
def test_native_kernel_filter_denies_mutating_opens_and_keeps_original_bytes(tmp_path):
    original = tmp_path / "original"
    # A writable file proves denial comes from the filter, not mode 0400.
    original.write_bytes(b"original bytes")
    original.chmod(0o600)
    program = r'''
import ctypes, errno, os, platform, sys
from steerarco.janitor_sandbox import restrict_write_open
libc = ctypes.CDLL(None, use_errno=True)
p = sys.argv[1]
restrict_write_open()
for flags in (os.O_WRONLY, os.O_RDWR, os.O_RDONLY | os.O_CREAT,
              os.O_RDONLY | os.O_TRUNC, os.O_RDONLY | os.O_APPEND):
    try:
        fd = os.open(p, flags)
    except PermissionError as error:
        assert error.errno == errno.EPERM
    else:
        os.close(fd)
        raise AssertionError(('write-open allowed', flags))
try:
    os.open(p + '.new', os.O_WRONLY | os.O_CREAT, 0o600)
except PermissionError:
    pass
else:
    raise AssertionError('creation allowed')
assert libc.syscall(437, -100, p.encode(), 0, 0) == -1  # openat2 before pointer validation
assert ctypes.get_errno() == errno.EPERM
with open(p, 'rb') as source:
    assert source.read() == b'original bytes'
os.unlink(p)
print('native ' + platform.machine() + ': write/create/openat2 denied; read/delete succeeded')
'''
    result = subprocess.run([sys.executable, "-B", "-c", program, str(original)],
                            capture_output=True, text=True, env=os.environ.copy())
    assert result.returncode == 0, result.stdout + result.stderr
    assert "read/delete succeeded" in result.stdout
    assert not original.exists()
    assert not Path(str(original) + ".new").exists()
