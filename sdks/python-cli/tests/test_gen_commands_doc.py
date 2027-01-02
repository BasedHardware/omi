"""Tests for ``tools/gen_commands_doc.py``."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

GENERATOR = Path(__file__).resolve().parents[1] / "tools" / "gen_commands_doc.py"


def test_generator_does_not_depend_on_the_locale_encoding() -> None:
    # Windows defaults to cp1252, which turned every em dash on the page into an
    # invalid byte. EncodingWarning makes a missing encoding= fail on any platform.
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "warn_default_encoding",
            "-W",
            "error::EncodingWarning",
            str(GENERATOR),
            "--check",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr
