"""Regression: the exporters' default zone must follow daylight saving (#17539 follow-up).

Run from New York in winter, both exporters used ``datetime.now().astimezone().tzinfo``
-- a fixed winter offset (-05:00) -- for every deadline, so a task due
2027-07-15T04:30:00Z exported as July 14 (23:30) instead of July 15 (00:30 EDT).
The default must resolve the local offset of each timestamp, while --utc-offset
keeps one fixed offset.
"""

from __future__ import annotations

import argparse  # noqa: F401  (pre-imported so the scripts never re-import datetime)
import json
import os
import pathlib  # noqa: F401
import re  # noqa: F401
import runpy
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime as real_datetime
from datetime import timedelta as real_timedelta
from datetime import timezone as real_timezone
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
ORG_SCRIPT = EXAMPLES / "action_items_to_org.py"
TODO_SCRIPT = EXAMPLES / "action_items_to_todotxt.py"

# "Now" frozen in New York winter: a fixed EST instant like datetime.now() gives
# there in January, which is exactly the wrong offset the bug applied to July.
WINTER_NOW = real_datetime(2027, 1, 15, 12, 0, 0,
                           tzinfo=real_timezone(-real_timedelta(hours=5)))


def _frozen_datetime_module():
    module = types.ModuleType("datetime")

    class FrozenDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return WINTER_NOW if tz is None else WINTER_NOW.astimezone(tz)

    module.datetime = FrozenDatetime
    module.timedelta = real_timedelta
    module.timezone = real_timezone
    return module


@unittest.skipUnless(hasattr(time, "tzset"), "needs time.tzset")
class ExporterLocalDstTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.source = self.tmp / "action_items.json"
        self.source.write_text(json.dumps([
            {"id": "a1", "description": "Ship the July release", "completed": False,
             "due_at": "2027-07-15T04:30:00Z"},
        ]), encoding="utf-8")
        self._old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        time.tzset()

    def tearDown(self):
        if self._old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._old_tz
        time.tzset()
        self._tmp.cleanup()

    def run_script(self, script, destination, *flags):
        """Run one exporter's CLI entry point with `now` frozen in New York winter."""
        old_argv, old_datetime = sys.argv, sys.modules.get("datetime")
        sys.argv = [str(script), str(self.source), str(destination), *flags]
        sys.modules["datetime"] = _frozen_datetime_module()
        try:
            runpy.run_path(str(script), run_name="__main__")
        finally:
            sys.argv = old_argv
            if old_datetime is not None:
                sys.modules["datetime"] = old_datetime
        return destination.read_text(encoding="utf-8")

    def test_default_zone_resolves_dst_per_timestamp(self):
        org = self.run_script(ORG_SCRIPT, self.tmp / "out.org")
        self.assertIn("DEADLINE: <2027-07-15 Thu 00:30>", org)  # EDT, not 23:30 EST
        todo_text = self.run_script(TODO_SCRIPT, self.tmp / "todo.txt")
        self.assertIn("due:2027-07-15", todo_text)

    def test_explicit_offset_stays_fixed(self):
        org = self.run_script(ORG_SCRIPT, self.tmp / "fixed.org", "--utc-offset", "+09:00")
        self.assertIn("DEADLINE: <2027-07-15 Thu 13:30>", org)
        todo_text = self.run_script(TODO_SCRIPT, self.tmp / "fixed.txt", "--utc-offset", "+09:00")
        self.assertIn("due:2027-07-15", todo_text)


if __name__ == "__main__":
    unittest.main()
