#!/usr/bin/env python3
"""Give every tracked file and directory in this module an mtime derived from its content.

`go test` keys a cached result on the size and mtime of each module file the test
opened. A checkout stamps files with the time it ran, so no runner would ever
match the run that seeded the cache. Deriving the time from the git object ID
makes equal content look equal on every runner and changed content look changed.

CI runs this on a clean checkout, right before `make check`. A modified file is
refused: its object ID would describe other content than the file has.
"""

import os
from pathlib import Path
import subprocess
import sys

MODULE = Path(__file__).resolve().parents[1]
# 2001-09-09. Go refuses to cache a test that read a file touched in the last seconds.
OLDEST_SECOND = 1_000_000_000


def mtime_ns(object_id):
    """59 bits of the object ID as a time between 2001 and 2018."""
    seconds = OLDEST_SECOND + int(object_id[:8], 16) % 2**29
    return seconds * 1_000_000_000 + int(object_id[8:16], 16) % 10**9


def git(module, *args):
    return subprocess.run(["git", "-C", str(module), *args], check=True, capture_output=True, text=True).stdout


def stamp(module=MODULE):
    if git(module, "status", "--porcelain", "--untracked-files=no", "--", "."):
        raise SystemExit(f"content_mtimes.py: {module} has local changes; run this on a clean checkout only")
    root = Path(git(module, "rev-parse", "--show-toplevel").strip())
    prefix = git(module, "rev-parse", "--show-prefix").strip()
    # A directory listing is an input too, and -t gives each directory its tree ID.
    entries = git(root, "ls-tree", "-r", "-t", "-z", "--full-tree", "HEAD", "--", prefix or ".").split("\0")
    count = 0
    for entry in filter(None, entries):
        details, path = entry.split("\t", 1)
        stamped = mtime_ns(details.split()[2])
        os.utime(root / path, ns=(stamped, stamped), follow_symlinks=False)
        count += 1
    return count


if __name__ == "__main__":
    print(f"content_mtimes.py: stamped {stamp()} files and directories")
    sys.exit(0)
