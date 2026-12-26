"""Stand in for the task commit where a test only cares what the notes writer hands it and does after it."""

from database.action_item_refresh import Rewrite


def stub_rewrite(monkeypatch, writer, write, removed=()):
    """``write(uid, rows)`` returns the ids of the rows it was given, as if all of them were created."""

    def replace(uid, conversation_id, rows):
        ids = write(uid, rows)
        return Rewrite(
            live=[{**row, 'id': task_id} for task_id, row in zip(ids, rows)], created=list(ids), removed=list(removed)
        )

    monkeypatch.setattr(writer.action_item_refresh_db, 'replace', replace)
