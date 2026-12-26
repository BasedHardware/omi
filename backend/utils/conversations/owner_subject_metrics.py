"""Content-free count of why captured owner facts keep or lose the owner as subject (SCA-10895)."""

from typing import Any, Sequence

from prometheus_client import Counter

from models.memories import SubjectAttribution
from utils.conversations.owner_attribution import OwnerSubjectReason, owner_subject_reason
from utils.observability.reasons import ReasonFamily, reason_label

OWNER_SUBJECT = Counter(
    'omi_memory_owner_subject_total',
    'Candidate owner facts at capture, by the first guard that decided their subject. Attempts, not unique memories.',
    ['reason'],
)
for _reason in OwnerSubjectReason:  # so increase() sees the first event of a short-lived instance
    OWNER_SUBJECT.labels(reason=reason_label(ReasonFamily.OWNER_SUBJECT, _reason, OwnerSubjectReason))


def observe_owner_subject(resolved: SubjectAttribution, quotes: Sequence[str], segments: Sequence[Any]) -> None:
    reason = owner_subject_reason(resolved.value, quotes, segments)
    OWNER_SUBJECT.labels(reason=reason_label(ReasonFamily.OWNER_SUBJECT, reason, OwnerSubjectReason)).inc()
