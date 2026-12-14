"""Queue membership stored as fields on a conversation document."""

from utils.observability.queue_flow_transaction import stage_queue_rows


def stage_conversation_flow(transaction, prior, patch):
    if 'summary_due_at' in patch:
        owed = prior.get('summary_due_at') is not None
        owes = patch['summary_due_at'] is not None
        if owed != owes:
            stage_queue_rows(
                transaction,
                'summary_debt',
                'in' if owes else 'done',
                accepted_at=None if owes else prior.get('summary_first_pending_at'),
            )
    if 'v3_pending' in patch:
        pending = patch['v3_pending'] is True
        if pending != (prior.get('v3_pending') is True):
            stage_queue_rows(transaction, 'conversations_v3', 'in' if pending else 'done')
