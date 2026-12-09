"""Private gated launcher. Never run the payload until the coordinator registers it.

The first byte on stdin is a permit, not part of the payload input. EOF before
that byte means the coordinator died or cancelled setup. No repository code
has run. POSIX exec preserves the PID/session; Windows inherits the Job Object.
"""
import os
import subprocess
import sys


def main():
    if os.name == 'nt':
        import msvcrt
        msvcrt.setmode(0, os.O_BINARY)
    if os.read(0, 1) != b'\x01':
        return 125
    mode, command = sys.argv[1], sys.argv[2:]
    if os.name == 'nt':
        # Explicit standard handles: Popen with all three set to None may
        # otherwise fall back to console handles rather than the inherited pipe.
        return subprocess.call(command, stdin=subprocess.DEVNULL if mode == 'null' else 0,
                               stdout=1, stderr=2)
    if mode == 'null':
        fd = os.open(os.devnull, os.O_RDONLY)
        try:
            os.dup2(fd, 0)
        finally:
            if fd != 0:
                os.close(fd)
    os.execv(command[0], command)


if __name__ == '__main__':
    sys.exit(main())
