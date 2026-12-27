"""Replay a second writer after the receipt commit, before dispatch or refresh."""

from datetime import datetime, timezone


def install(edit: str, intent: bool) -> None:
    from database._client import db
    from routers import workstreams
    from utils.task_intelligence import candidate_service

    module, name = (
        (workstreams, 'refresh_workstream_association_index')
        if intent
        else (candidate_service, '_dispatch_task_integration')
    )
    original = getattr(module, name)

    def after_commit(uid, *args, **kwargs):
        user = db.collection('users').document(uid)
        if edit.startswith('stream-'):
            ref = user.collection('workstreams').document(args[0])
            if edit == 'stream-delete':
                ref.delete()
            elif edit == 'stream-invalid':
                ref.update({'unexpected': True})
            elif edit == 'stream-close':
                ref.update({'status': 'completed'})
            else:
                ref.update({'current_state_summary': 'Edited'})
        else:
            ref = user.collection('action_items').document('a' if intent else args[1])
            if edit == 'delete':
                ref.update({'deleted': True})
            elif edit == 'complete':
                ref.update({'completed': True, 'status': 'completed'})
            else:
                ref.update({'description': 'Edited', 'due_at': datetime(2027, 1, 1, tzinfo=timezone.utc)})
        return original(uid, *args, **kwargs)

    setattr(module, name, after_commit)
