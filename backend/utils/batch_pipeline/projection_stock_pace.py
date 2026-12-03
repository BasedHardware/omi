"""Pace for the first scan's reads of old stock: the main cursor and the finish page.

The newest-commits read is not paced, so a freshly committed row is offered on every pass
whatever the interval. Process-local on purpose: a restart reads the stock at once. The interval
is ``push_pace.stock_interval_seconds``: above zero only while rule batch_scan_pace is on.
"""

import time

from utils.batch_pipeline import push_pace
from utils.batch_pipeline.metrics import PROJECTION_STOCK_PASSES


class StockPace:
    def __init__(self):
        self.monotonic = time.monotonic
        self.last: float | None = None
        # What the last stock read said about async follow-ups. A paced pass repeats it, so
        # pacing this scan never schedules the follow-up drain less often than before.
        self.async_seen = False

    def due(self) -> bool:
        """True when this pass reads the stock. Interval 0 is always due."""
        interval = push_pace.stock_interval_seconds()
        if interval <= 0 or self.last is None:
            return True
        return self.monotonic() - self.last >= interval

    def read(self, async_seen: bool) -> None:
        """A pass read the stock."""
        if push_pace.stock_interval_seconds() > 0:
            PROJECTION_STOCK_PASSES.labels('read').inc()
        self.last = self.monotonic()
        self.async_seen = async_seen

    def paced(self) -> bool:
        """A pass skipped the stock; returns what the last stock read said about async rows."""
        PROJECTION_STOCK_PASSES.labels('paced').inc()
        return self.async_seen
