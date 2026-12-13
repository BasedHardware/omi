"""Shared projection finish and follow-up clocks for state transitions."""

from google.cloud import firestore
from prometheus_client import Counter

from database.batch_pipeline_projection_followup_clock import state_fields as followup_state_fields

PROJECTION_FINISH_DUE_FIELD = 'projection_finish_due_at'
PROJECTION_FINISH_STEP_FIELD = 'projection_finish_backoff_step'
# Below every real due clock. Legacy queries still see it on rollback.
PROJECTION_FINISH_ASYNC_CLOCK = -1.0
# The page that this clock bounds. Assignment keeps its own pending-only page.
PROJECTION_FINISH_STATES = ('persisted', 'ready')

HOLD_FIELD_CHANGES = Counter(
    'omi_batch_pipeline_projection_hold_field_changes_total',
    'Committed quarantine hold updates that changed a projection field',
    ['field'],
)


def projection_finish_state_fields(state: str | None, now: float, *, async_projection: bool = False) -> dict:
    """Patch fields for a state move: due now in a finish state, retired otherwise.

    Both clocks are stamped on state moves. Async policy retains its negative
    finish hint while independent follow-up discovery uses its own due clock.
    Callers without a pinned async policy remain due for classification.
    """
    if state in PROJECTION_FINISH_STATES:
        return {
            PROJECTION_FINISH_DUE_FIELD: PROJECTION_FINISH_ASYNC_CLOCK if async_projection else now,
            PROJECTION_FINISH_STEP_FIELD: 0,
            **followup_state_fields(state, now),
        }
    return {
        PROJECTION_FINISH_DUE_FIELD: firestore.DELETE_FIELD,
        PROJECTION_FINISH_STEP_FIELD: firestore.DELETE_FIELD,
        **followup_state_fields(state, now),
    }


def projection_finish_entry_fields(state: str | None, now: float, *, async_projection: bool = False) -> dict:
    """The same fields for a whole-document ``set``, where sentinels are not values."""
    if state not in PROJECTION_FINISH_STATES:
        return {}
    return {
        PROJECTION_FINISH_DUE_FIELD: PROJECTION_FINISH_ASYNC_CLOCK if async_projection else now,
        PROJECTION_FINISH_STEP_FIELD: 0,
        **followup_state_fields(state, now, entry=True),
    }


def stored_matches(stored: dict, patch: dict) -> bool:
    """Whether ``transaction.update(ref, patch)`` would leave ``stored`` (read in the same transaction) unchanged.

    DELETE_FIELD matches an absent field. Any other value must be present with the same type and value, so
    an int/float or bool/int pair and every other sentinel count as a change and keep the write.
    """
    for field, value in patch.items():
        if value is firestore.DELETE_FIELD:
            if field in stored:
                return False
        elif field not in stored or type(stored[field]) is not type(value) or stored[field] != value:
            return False
    return True


def count_hold_field_changes(field_diffs: dict[str, int], before: dict, fields: dict) -> None:
    """Add, per field, whether a staged hold update differs from its transaction preimage."""
    for field, value in fields.items():
        previous = before.get(field)
        changed = type(previous) is not type(value) or previous != value
        field_diffs[field] = field_diffs.get(field, 0) + changed


def record_hold_field_changes(field_diffs: dict[str, int]) -> None:
    for field, count in field_diffs.items():
        HOLD_FIELD_CHANGES.labels(field).inc(count)
