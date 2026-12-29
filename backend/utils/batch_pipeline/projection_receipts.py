"""Apply release policy to persisted batch projection receipts in part order."""

from config import historical_tier


def followup_receipt(entry: dict, receipt: dict) -> dict:
    """A released piece owes no notes, even when a live target owes its own retry.

    Also cover receipts persisted by an older worker before a crash. Keep the
    decision on the piece so an unchanged target retains its ordinary policy.
    """
    if receipt and (receipt.get('backlog_release') is True or historical_tier.release_transcript_only(entry)):
        return {**receipt, 'backlog_release': True, 'silent_redrive': True, 'enrichment_required': False}
    return receipt


def followup_parts(entry: dict):
    parts = entry.get('projection_parts')
    if not parts:
        yield None, followup_receipt(entry, entry['projection'])
        return
    for key in sorted(parts, key=int):
        yield int(key), followup_receipt(entry, parts[key])
