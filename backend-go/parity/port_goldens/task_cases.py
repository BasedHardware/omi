"""Keep complete task corpora, including their manifests, in deterministic archives."""

import gzip
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .snapshot import canonical

ROOT = Path(__file__).parent / 'tasks'


def pack(directory: Path) -> None:
    ROOT.mkdir(exist_ok=True)
    cases = {p.name: json.loads(p.read_text()) for p in directory.glob('*.json')}
    archive = ROOT / (directory.name + '.json.gz')
    archive.write_bytes(gzip.compress(canonical(cases).encode(), mtime=0))


def record(archive: Path) -> None:
    with TemporaryDirectory() as tmp:
        directory = Path(tmp) / archive.name.removesuffix('.json.gz')
        directory.mkdir()
        for name, case in json.loads(gzip.decompress(archive.read_bytes())).items():
            (directory / Path(name).name).write_text(canonical(case))
        subprocess.run(
            [sys.executable, '-m', 'parity.port_goldens', 'record', '--unit', directory.name,
             '--dir', str(directory), '--jobs', '3'],
            check=True,
        )
        pack(directory)


if __name__ == '__main__':
    for archive in sorted(ROOT.glob('*.json.gz')):
        record(archive)
