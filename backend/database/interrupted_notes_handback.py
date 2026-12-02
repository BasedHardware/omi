"""Fences for adopting a parked Go notes receipt in the Python finalization job."""

from collections.abc import Mapping

from models.finalization_owner import CUSTODY_FIELD, EPOCH_FIELD, python_owns_finalization
from utils.llm.finalization_notes_operation import INTERRUPTED_RECEIPT_FIELD, InterruptedNotesReceipt


def interrupted_notes_resume(job_id: str, job: Mapping, conversation: Mapping) -> InterruptedNotesReceipt | None:
    """Require the same receipt, original binding and live Python owner epoch."""
    custody = conversation.get(CUSTODY_FIELD)
    marker = job.get(INTERRUPTED_RECEIPT_FIELD)
    if not isinstance(custody, Mapping) or type(custody.get(EPOCH_FIELD)) is not int:
        return None
    if (
        not python_owns_finalization(job)
        or not python_owns_finalization(conversation)
        or type(job.get(EPOCH_FIELD)) is not int
        or job[EPOCH_FIELD] != conversation.get(EPOCH_FIELD)
        or job[EPOCH_FIELD] != custody[EPOCH_FIELD] + 1
    ):
        return None
    if (
        job.get('notes_gateway_protocol') != 2
        or job.get('requires_byok')
        or conversation.get('deleted')
        or conversation.get('is_deleted')
        or conversation.get('discarded')
        or conversation.get('sync_merged_into')
        or conversation.get('finalization_job_id') != job_id
        or conversation.get('finalization_revision') != job.get('finalization_revision')
        or custody.get('job_id') != job_id
        or marker != custody.get(INTERRUPTED_RECEIPT_FIELD)
    ):
        return None
    try:
        receipt = InterruptedNotesReceipt.from_marker(marker, job_id)
    except ValueError:
        return None
    revision = conversation.get('sync_content_revision')
    return receipt if type(revision) is int and revision >= receipt.input_revision else None
