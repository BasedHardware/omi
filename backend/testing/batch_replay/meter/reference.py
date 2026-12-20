"""Resolve cost-reference subprocesses independently of the rig's own checkout."""

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess

from testing.batch_replay.meter.report import require_sha


@dataclass(frozen=True)
class PythonReference:
    side: str
    sha: str
    checkout: Path

    def __post_init__(self):
        if self.side not in {'python_frozen', 'python_base'}:
            raise ValueError('expected a Python cost reference side')
        require_sha(self.sha, 40)

    def backend(self) -> Path:
        checkout = self.checkout.resolve(strict=True)
        head = subprocess.check_output(['git', '-C', str(checkout), 'rev-parse', 'HEAD'], text=True, timeout=10).strip()
        if head != self.sha:
            raise ValueError(f'{self.side} checkout does not match its pinned SHA')
        changes = subprocess.check_output(
            ['git', '-C', str(checkout), 'status', '--porcelain', '--untracked-files=all', '--', 'backend'],
            text=True,
            timeout=10,
        )
        if changes:
            raise ValueError(f'{self.side} checkout has local backend changes')
        path = checkout / 'backend'
        if not path.is_dir():
            raise ValueError(f'{self.side} checkout lacks backend sources')
        return path

    def run(self, command, *, env, timeout):
        """Run the driver command with this revision's backend first on its import path."""
        backend = self.backend()
        pythonpath = os.pathsep.join(filter(None, (str(backend), env.get('PYTHONPATH'))))
        return subprocess.run(
            command,
            cwd=backend,
            env={**env, 'PYTHONPATH': pythonpath, 'PYTHONSAFEPATH': '1'},
            timeout=timeout,
            check=True,
        )
