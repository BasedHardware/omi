"""One owner's notice that cannot be delivered must not hold back the notices behind it."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from database import _client, batch_go_privacy, go_conversation_purge, legal_holds

DUE = datetime(2026, 1, 1, tzinfo=timezone.utc)


class _Notices:
    """The due query and the two writes ``reconcile`` makes, over rows keyed by owner."""

    def __init__(self, *owners):
        self.rows = {
            owner: {'go_owner': owner, 'conversation_id': 'c', 'go_notice_due_at': DUE + timedelta(seconds=place)}
            for place, owner in enumerate(owners)
        }

    def collection(self, _name):
        return self

    def where(self, **_kwargs):
        return self

    order_by = limit = lambda self, _value: self

    def write_option(self, **_kwargs):
        return None

    def stream(self, **_kwargs):
        due = [row for row in self.rows.values() if row['go_notice_due_at'] <= datetime.now(timezone.utc)]
        for row in sorted(due, key=lambda item: item['go_notice_due_at']):
            owner = row['go_owner']
            reference = SimpleNamespace(
                delete=lambda owner=owner, **_kwargs: self.rows.pop(owner),
                update=lambda patch, owner=owner, **_kwargs: self.rows[owner].update(patch),
            )
            yield SimpleNamespace(to_dict=lambda row=row: dict(row), reference=reference, update_time=None)


def test_an_unreadable_hold_defers_its_own_notice_and_later_owners_are_served(monkeypatch):
    notices = _Notices('unreadable', 'held', 'later')
    sent = []

    def permitted(uid):
        if uid == 'unreadable':
            raise legal_holds.LegalHoldAuthorityUnavailable('malformed')
        if uid == 'held':
            raise legal_holds.LegalHoldActive('held')

    monkeypatch.setattr(go_conversation_purge, 'workerd_url', lambda: 'https://workerd.example')
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: notices)
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', permitted)
    monkeypatch.setattr(
        batch_go_privacy, 'push_conversation_deletion', lambda uid, _cid, required: sent.append(uid) or True
    )

    started = datetime.now(timezone.utc)
    assert go_conversation_purge.reconcile() == 1
    assert sent == ['later']  # neither protected owner's words were purged
    assert set(notices.rows) == {'unreadable', 'held'}  # both notices are still owed
    assert all(row['go_notice_due_at'] > started for row in notices.rows.values())
