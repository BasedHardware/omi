"""Replay a second writer after the receipt commit, before dispatch."""

from datetime import datetime, timezone


def install(edit: str) -> None:
    from database._client import db
    from utils.task_intelligence import candidate_service

    original = candidate_service._dispatch_task_integration

    def after_commit(uid, *args, **kwargs):
        ref = db.collection('users').document(uid).collection('action_items').document(args[1])
        if edit == 'delete':
            ref.update({'deleted': True})
        elif edit == 'complete':
            ref.update({'completed': True, 'status': 'completed'})
        else:
            ref.update({'description': 'Edited', 'due_at': datetime(2027, 1, 1, tzinfo=timezone.utc)})
        return original(uid, *args, **kwargs)

    candidate_service._dispatch_task_integration = after_commit
