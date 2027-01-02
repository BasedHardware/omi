"""Shared datetime input formats for the CLI's API-facing options."""

from datetime import datetime, time, timezone
from typing import Any

import click

# Keep Typer's original date/naive formats and accept API timestamps with
# fractions and UTC offsets. strptime's %z also accepts the UTC designator Z.
ISO_DATETIME_FORMATS = [
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S.%f%z",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S.%f%z",
    "%Y-%m-%d %H:%M:%S.%f",
]


class EndDate(click.DateTime):
    """An upper bound where a date without a time covers that whole day."""

    def __init__(self) -> None:
        super().__init__(formats=ISO_DATETIME_FORMATS)

    def convert(self, value: Any, param: click.Parameter | None, ctx: click.Context | None) -> datetime:
        moment: datetime = super().convert(value, param, ctx)
        if isinstance(value, str):
            try:
                return datetime.combine(datetime.strptime(value, "%Y-%m-%d"), time.max)
            except ValueError:
                pass
        return moment


def as_utc(value: datetime) -> datetime:
    """Return ``value`` on the UTC axis so naive and aware inputs stay comparable.

    The accepted formats mix naive and offset-aware timestamps, and comparing
    those directly raises ``TypeError``. Naive inputs have no offset to honor,
    so they are read as UTC — the axis the API serializes them onto.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
