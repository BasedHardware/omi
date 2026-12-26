"""How often sound meets a time its owner deleted. Closed labels, never an account, a time or a length."""

from enum import StrEnum
import threading

from prometheus_client import REGISTRY, Counter

from config.deleted_time import Mode, Verdict, mode


class Site(StrEnum):
    UPLOAD = 'upload'
    SEND = 'send'
    GPU = 'gpu'
    REPLAY = 'replay'
    TEXT = 'text'


UNREADABLE = 'unreadable'
_publishing, _published = threading.Lock(), list[bool]()
VERDICTS = Counter(
    'omi_deleted_time_verdicts_total',
    'Pieces of accounts with a deleted time, by what the rule says',
    ['site', 'verdict'],
    registry=None,
)
for _site in Site:
    for _verdict in (*(v.value for v in Verdict), UNREADABLE):
        VERDICTS.labels(_site.value, _verdict)


def publish() -> None:
    """Let the metrics page show the counter. A process with the switch off never does."""
    with _publishing:
        if not _published:
            REGISTRY.register(VERDICTS)
            _published.append(True)


if mode() is Mode.ON:
    publish()


def observe(site: Site, verdict: Verdict | None) -> None:
    """``None``: the time could not be read. Every check counts, so one waiting piece counts many times."""
    publish()
    VERDICTS.labels(Site(site).value, UNREADABLE if verdict is None else verdict.value).inc()
