"""Eligibility for setting aside a group of pending V3 recordings on a closure budget overflow."""

from datetime import datetime

from config.rollout_cohorts import in_rollout_cohort
from utils.conversations.v3 import policy


def extend_budget_group(uid: str) -> bool:
    """Allow the group to extend beyond the head's speech end for the selected builders."""
    return in_rollout_cohort(uid, 'v3-budget-groups')


def stable_budget_member(row, revision, cutoff):
    """A new or changing source has not waited out the backoff ladder."""
    return (
        policy.builder_eligible(row)
        and row.get('v3_pending') is True
        and row.get('status') == 'completed'
        and isinstance(row.get('finished_at'), datetime)
        and row['finished_at'] >= row['started_at']
        and isinstance(row.get('v3_pending_since'), datetime)
        and isinstance(revision, datetime)
        and row['v3_pending_since'] <= revision <= cutoff
        and not policy.awaiting_batch_transcript(row)
        and (not row.get(policy.SETTLE_UNTIL_FIELD) or row[policy.SETTLE_UNTIL_FIELD] <= cutoff)
    )
