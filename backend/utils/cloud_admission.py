"""Cloud transcription policy. All times are Unix seconds supplied by the caller."""

from dataclasses import dataclass
from enum import Enum, auto


class FundingReason(Enum):
    PAID = auto()
    TRIAL = auto()
    ONE_TIME_DECLINED_TRIAL_GRACE = auto()
    BYOK = auto()
    SUPPORT_CREDIT = auto()
    EXPLICIT_USER_CLICK = auto()  # Reserved. No producer.


class RefuseReason(Enum):
    UNENTITLED = 'plan_allowance_exhausted'
    INACTIVE = 'subscription_inactive'
    UNAVAILABLE = 'allowance_unavailable'
    INVALID_USAGE = 'usage_invalid'


def _valid_invoice_id(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class Grace:
    invoice_id: str
    started_at: int
    expires_at: int
    consumed_at: int | None

    def __post_init__(self):
        if not _valid_invoice_id(self.invoice_id) or self.expires_at != self.started_at + 172800:
            raise ValueError('Invalid trial grace')

    def live(self, now: float) -> bool:
        return self.consumed_at is None and self.started_at <= now < self.expires_at


@dataclass(frozen=True)
class Facts:
    now: float
    byok: bool = False
    active: bool = True
    paid: bool = False
    trialing: bool = False
    grace: Grace | None = None
    support_seconds: int = 0
    unavailable: bool = False
    invalid_usage: bool = False


@dataclass(frozen=True)
class AdmitCloud:
    reason: FundingReason


@dataclass(frozen=True)
class RefuseKeepOnDevice:
    reason: RefuseReason


def admit_cloud(facts: Facts) -> AdmitCloud | RefuseKeepOnDevice:
    if facts.unavailable:
        return RefuseKeepOnDevice(RefuseReason.UNAVAILABLE)
    if facts.invalid_usage:
        return RefuseKeepOnDevice(RefuseReason.INVALID_USAGE)
    if facts.byok:
        return AdmitCloud(FundingReason.BYOK)
    if not facts.active:
        return RefuseKeepOnDevice(RefuseReason.INACTIVE)
    if facts.paid:
        return AdmitCloud(FundingReason.TRIAL if facts.trialing else FundingReason.PAID)
    grace = facts.grace
    if grace and grace.live(facts.now):
        return AdmitCloud(FundingReason.ONE_TIME_DECLINED_TRIAL_GRACE)
    if facts.support_seconds > 0:
        return AdmitCloud(FundingReason.SUPPORT_CREDIT)
    return RefuseKeepOnDevice(RefuseReason.UNENTITLED)
