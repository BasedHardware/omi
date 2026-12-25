#!/usr/bin/env python3
"""Keep exact engine pins with the store base, outside the admission tests copied into OTA candidates."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("shorebird_release.sh").resolve()


class ShorebirdReleaseTests(unittest.TestCase):
    def test_engine_pins_and_patch_signing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            (root / "scripts/install_shorebird.sh").write_text("exit 0\n")
            cli = root / ".shorebird/bin/shorebird"
            cli.parent.mkdir(parents=True)
            cli.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            cli.chmod(0o755)
            for platform, version in (("ios", "1e52a892ab205ac8e6a0f3305efb206a2a08ff55"), ("android", "3.44.5")):
                with self.subTest(platform=platform):
                    result = subprocess.run(
                        ["bash", str(SCRIPT), platform, "1.0.615", "1815"],
                        env=dict(os.environ, HOME=directory),
                        cwd=root,
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    args = result.stdout.splitlines()[1:]
                    self.assertEqual(args[:3], ["release", platform, f"--flutter-version={version}"])
                    self.assertIn("--patch-signing", args)
                    self.assertIn("--dart-define=OMI_SHOREBIRD=true", args)


if __name__ == "__main__":
    unittest.main()
