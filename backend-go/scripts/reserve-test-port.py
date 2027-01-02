"""Reserve a loopback port for a with-*.sh process, including through server startup."""

import fcntl
import os
from pathlib import Path
import socket
import sys

# Concurrent test runners can have different TMPDIRs. Keep claims across
# checkouts, even when Firebase starts its server long after the picker exits.
directory = Path('/tmp') / f'backend-go-ports-{os.getuid()}'
directory.mkdir(mode=0o700, exist_ok=True)
if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
    raise SystemExit(f'Unsafe port reservation directory: {directory}')

with (directory / 'lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    claimed = set()
    for claim in directory.glob('*.port'):
        pid, port = map(int, claim.stem.split('-'))
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, PermissionError):
            claim.unlink(missing_ok=True)
        else:
            claimed.add(port)

    for _ in range(100):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
            if port not in claimed:
                (directory / f'{int(sys.argv[1])}-{port}.port').touch()
                print(port)
                break
    else:
        raise SystemExit('No unclaimed loopback port available')
