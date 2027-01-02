"""Check cold GPU worker imports outside pytest's preloaded encryption modules."""

from pathlib import Path
import subprocess
import sys


def test_batch_pipeline_import_without_encryption_secret(monkeypatch):
    monkeypatch.delenv('ENCRYPTION_SECRET', raising=False)
    subprocess.run(
        [sys.executable, '-c', 'import diarizer.batch_pipeline'],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
    )
