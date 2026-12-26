"""How often sound meets a time its owner deleted. Closed labels, never an account, a time or a length."""

from enum import StrEnum

from prometheus_client import Counter

from config.deleted_time import Mode, Verdict


class Site(StrEnum):
    UPLOAD = 'upload'
    SEND = 'send'
    GPU = 'gpu'
    PLACEMENT = 'placement'
    TEXT = 'text'


UNREADABLE = 'unreadable'
VERDICTS = Counter(
    'omi_deleted_time_verdicts_total',
    'Pieces of accounts with a deleted time, by what the rule says. Only mode="on" acts, and never at placement or text',
    ['site', 'mode', 'verdict'],
)
for _site in Site:
    for _mode in (Mode.COUNT, Mode.ON):
        for _verdict in (*(v.value for v in Verdict), UNREADABLE):
            VERDICTS.labels(_site.value, _mode.value, _verdict)


def observe(site: Site, mode: Mode, verdict: Verdict | None) -> None:
    """``None``: the time could not be read. Every check counts, so one waiting piece counts many times."""
    if mode is Mode.OFF:
        return
    VERDICTS.labels(Site(site).value, mode.value, UNREADABLE if verdict is None else verdict.value).inc()
