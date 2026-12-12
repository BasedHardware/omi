"""Run a single startup probe with socket creation forbidden by Linux seccomp."""

import ctypes
import os
import sys


class Filter(ctypes.Structure):
    _fields_ = [
        ("op", ctypes.c_ushort),
        ("yes", ctypes.c_ubyte),
        ("no", ctypes.c_ubyte),
        ("value", ctypes.c_uint),
    ]


class Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("filter", ctypes.POINTER(Filter))]


def main():
    instructions = (Filter * 4)(
        Filter(0x20, 0, 0, 0),  # load seccomp_data.nr
        Filter(0x15, 0, 1, int(sys.argv[1])),  # socket
        Filter(0x06, 0, 0, 0x80000000),  # KILL_PROCESS
        Filter(0x06, 0, 0, 0x7FFF0000),  # ALLOW
    )
    program = Program(len(instructions), instructions)
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    if prctl(38, 1, 0, 0, 0) or prctl(22, 2, ctypes.byref(program), 0, 0):  # NO_NEW_PRIVS, SET_SECCOMP
        raise OSError(ctypes.get_errno(), "cannot install socket filter")
    os.write(1, b"rolloutcheck: isolated\n")
    os.execve(sys.argv[2], sys.argv[2:], {"PATH": "/usr/bin:/bin"})


try:
    main()
except OSError as error:
    print(error, file=sys.stderr)
    sys.exit(125)
