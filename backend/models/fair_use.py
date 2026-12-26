from enum import Enum


class SoftCapTrigger(str, Enum):
    """Which rolling window triggered the soft cap."""

    DAILY = "daily"
    THREE_DAY = "3day"
    WEEKLY = "weekly"
