"""Exercise the time zone defaults through both action item export CLIs."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@unittest.skipUnless(hasattr(time, "tzset"), "requires a POSIX process time zone")
class ExportTimeZoneTest(unittest.TestCase):
    def export(self, name, *options):
        # Same UTC clock time, on opposite sides of local midnight in winter and summer.
        items = [
            {"description": "Winter", "due_at": "2026-01-15T04:30:00Z"},
            {"description": "Summer", "due_at": "2026-07-15T04:30:00Z"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "items.json"
            output = Path(tmp) / "result"
            source.write_text(json.dumps(items), encoding="utf-8")
            subprocess.run(
                [sys.executable, str(EXAMPLES / f"action_items_to_{name}.py"), str(source), str(output), *options],
                env={**os.environ, "TZ": "EST5EDT,M3.2.0,M11.1.0"},
                capture_output=True,
                check=True,
            )
            return output.read_text(encoding="utf-8")

    def test_org_uses_local_offset_at_each_deadline(self):
        org = self.export("org")
        self.assertIn("DEADLINE: <2026-01-14 Wed 23:30>", org)
        self.assertIn("DEADLINE: <2026-07-15 Wed 00:30>", org)

    def test_todotxt_uses_local_date_at_each_deadline(self):
        tasks = self.export("todotxt")
        self.assertIn("Winter due:2026-01-14", tasks)
        self.assertIn("Summer due:2026-07-15", tasks)

    def test_explicit_offset_stays_fixed(self):
        org = self.export("org", "--utc-offset=-05:00")
        self.assertIn("DEADLINE: <2026-07-14 Tue 23:30>", org)
        tasks = self.export("todotxt", "--utc-offset=-05:00")
        self.assertIn("Summer due:2026-07-14", tasks)
