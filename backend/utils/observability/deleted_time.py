"""How often sound meets a time its owner deleted, and when a person must look. Closed labels, never an account."""

from enum import StrEnum
import logging

from prometheus_client import Counter, Gauge

from config.deleted_time import Verdict

logger = logging.getLogger(__name__)


class Site(StrEnum):
    UPLOAD = 'upload'
    TEXT = 'text'
    REPLAY = 'replay'
    SEND = 'send'
    GPU = 'gpu'
    SAVE = 'save'


class Alarm(StrEnum):
    REFRESH_FAILED = 'refresh_failed'
    DIRECT_LOOKUP = 'direct_lookup'
    OLD_LIST = 'old_list'
    FIRST_CONNECTION = 'first_connection'
    NOT_LISTED = 'not_listed'


UNREADABLE = 'unreadable'
ACCOUNTS = Gauge('omi_deleted_time_accounts', 'Accounts with a deleted time in the list this process holds')
VERDICTS = Counter(
    'omi_deleted_time_verdicts_total',
    'Pieces of accounts with a deleted time, by what the rule says',
    ['site', 'verdict'],
)
ALARMS = Counter('omi_deleted_time_alarms_total', 'Events of the deleted time that a person must look at', ['kind'])


def observe(site: Site, verdict: Verdict | None) -> None:
    """``None``: it could not be read. Every check counts, so one waiting piece counts many times."""
    VERDICTS.labels(site.value, UNREADABLE if verdict is None else verdict.value).inc()


def alarm(kind: Alarm, error: BaseException | None = None) -> None:
    """``backend/deploy/monitoring/deleted-time.*.json`` counts this line and tells the operator."""
    ALARMS.labels(kind.value).inc()
    logger.error('event=deleted_time_alarm kind=%s exception_type=%s', kind.value, type(error).__name__)
