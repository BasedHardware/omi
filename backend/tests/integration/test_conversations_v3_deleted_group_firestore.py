"""Speech of a deleted conversation never comes back on Home while its recordings are set aside.

The real loader, planner, commit transaction and lease on a Firestore emulator. Only the model, Cloud Tasks and the
summary stage are stubbed (``Arm.run``). The deleted conversation is one the builder itself made and the user removed;
its recordings are owed again, which is how the stalled accounts look in production.

Run: firebase emulators:exec --only firestore --project demo-v3-deleted-group \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-v3-deleted-group ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_conversations_v3_deleted_group_firestore.py"
"""

import hashlib
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from database import _client, conversations_v3 as store
from database.conversations import is_visible_conversation
from tests.integration.test_conversations_v3_fewer_requests_firestore import DAY, Arm, recording

FLAG = 'CONVERSATIONS_V3_DELETED_TARGET_OWNER_KEY'
LINES = 10  # 78 seconds and 160 words of speech: over the Home word minimum on its own
A, B = DAY, DAY + timedelta(seconds=82)
B_ENDS = B + timedelta(seconds=78)


class Account(Arm):
    def __init__(self, client, user, monkeypatch):
        super().__init__(client, user, '')
        self.monkeypatch = monkeypatch
        self.deleted, self.removed = '', {'a', 'b'}
        self.lease = user.collection('conversation_v3_leases').document('builder')

    def put(self, *rows):
        for row in rows:
            self.coll.document(row['id']).set(row)

    async def passes(self, count=1):
        """Builder passes, each past the owner's backoff. After every one the deleted speech must be off Home."""
        results = []
        for _ in range(count):
            if (self.lease.get().to_dict() or {}).get('v3_backoff_until'):
                self.lease.update({'v3_backoff_until': datetime.now(timezone.utc) - timedelta(minutes=1)})
            results.append((await self.run(self.monkeypatch))['result'])
            self.assert_deleted_speech_is_nowhere()
        return results

    def cards(self):
        rows = [store.decode_row(self.user.id, doc) for doc in self.coll.stream()]
        return [row for row in rows if row and not row.get('recording')]

    def home_text(self):
        shown = [row for row in self.cards() if is_visible_conversation(row, hide_home=True)]
        return ' '.join(segment['text'] for row in shown for segment in row['transcript_segments'])

    def assert_deleted_speech_is_nowhere(self):
        for row in self.cards():
            text = str(row.get('transcript_segments')) + str(row.get('structured'))
            assert not [rid for rid in self.removed if f' of {rid} ' in text], row['id']
            assert not self.removed & set(row.get('v3_recording_ids') or ())

    def held(self):
        return (self.lease.get().to_dict() or {}).get(store.SET_ASIDE_REASON_FIELD) or {}


@pytest.fixture
async def account(monkeypatch, request):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    client, user_id = _client.get_firestore_client(), 'deleted-group-' + uuid4().hex
    user = client.collection('users').document(user_id)
    user.set({'data_protection_level': 'standard'})
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    # As in the other builder proofs: the Standard outline path, which ``Arm.run`` stubs.
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    monkeypatch.setenv(FLAG, hashlib.sha256(user_id.encode()).hexdigest())
    # The emulator stamps every write with the present time: a stable source does not have to be 75 minutes old here.
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_SPAN', timedelta(0))
    account = Account(client, user, monkeypatch)
    account.put(recording('a', A, LINES), recording('b', B, LINES))
    if pause := getattr(request, 'param', None):  # Its third recording, this long after the second one.
        account.removed = {'a', 'b', 'f'}
        account.put(recording('f', B_ENDS + pause, LINES))
    built = await account.run(monkeypatch)
    assert built['result'] == 'committed'
    (card,) = account.cards()
    assert set(card['v3_recording_ids']) == account.removed
    # The user deletes it. Its recordings are then owed again without their claims.
    user.collection('deleted_conversations').document(card['id']).set({'conversation_id': card['id']})
    account.coll.document(card['id']).delete()
    for rid in account.removed:
        owed = {'v3_pending': True, 'v3_pending_since': DAY} if rid != 'f' else {}  # The third one comes back later.
        account.coll.document(rid).update({'claims': [], **owed})
    account.deleted = card['id']
    account.put(recording('c', DAY + timedelta(hours=3), LINES))
    try:
        yield account
    finally:
        client.recursive_delete(user)


def sources(account):
    return {
        rid: (row['transcript_segments'], row['claims'], row['v3_pending'])
        for rid in 'ab'
        for row in [account.coll.document(rid).get().to_dict()]
    }


@pytest.mark.asyncio
async def test_deleted_speech_stays_off_home_while_other_recordings_get_their_cards(account, monkeypatch):
    owed = sources(account)
    assert await account.passes(store.HEAD_SET_ASIDE_PASSES) == ['blocked'] * store.HEAD_SET_ASIDE_PASSES
    assert account.held() == dict.fromkeys('ab', store.DELETED_GROUP)
    assert await account.passes() == ['committed']
    assert ' of c ' in account.home_text()

    # Another talk soon after the deleted one, uploaded late: it gets its own card.
    account.put(recording('d', B_ENDS + timedelta(minutes=16), LINES))
    assert await account.passes() == ['committed']
    assert ' of d ' in account.home_text() and account.held()

    # The deleted words uploaded once more, cut elsewhere: alone they would plan a card under a new, undeleted id.
    copy = recording('a', A + timedelta(seconds=30), LINES)
    account.put({**copy, 'id': 'e'})
    assert 'committed' not in await account.passes(3)
    # The same for a cut that starts before it.
    account.put({**recording('a', A - timedelta(seconds=5), LINES), 'id': 'e'})
    assert 'committed' not in await account.passes(2) and account.held()
    account.put({**copy, 'id': 'e'})

    # The hold lapses: the group is tried again and refused again by the tombstone.
    lapsed = datetime.now(timezone.utc) - store.SIZE_QUARANTINE_HOLD
    account.lease.update({f'{store.SIZE_QUARANTINE_AT_FIELD}.{rid}': lapsed for rid in 'ab'})
    assert 'committed' not in await account.passes(2)

    # The switch goes off.
    monkeypatch.delenv(FLAG)
    assert 'committed' not in await account.passes(2)

    assert sources(account) == owed
    assert account.user.collection('deleted_conversations').document(account.deleted).get().exists
    assert not account.coll.document(account.deleted).get().exists


@pytest.mark.asyncio
@pytest.mark.parametrize('account', [timedelta(seconds=30), timedelta(minutes=4)], indirect=True)
async def test_the_rest_of_the_deleted_conversation_gets_no_card_when_it_comes_back_later(account):
    await account.passes(store.HEAD_SET_ASIDE_PASSES)
    assert account.held() == dict.fromkeys('ab', store.DELETED_GROUP)
    assert await account.passes() == ['committed'] and ' of c ' in account.home_text()
    account.coll.document('f').update({'v3_pending': True, 'v3_pending_since': DAY + timedelta(hours=5)})
    assert 'committed' not in await account.passes(3)
    assert account.coll.document('f').get().to_dict()['v3_pending'] is True


@pytest.mark.asyncio
async def test_without_the_switch_the_account_stays_blocked(account, monkeypatch):
    monkeypatch.delenv(FLAG)
    passes = store.HEAD_SET_ASIDE_PASSES + 2
    assert await account.passes(passes) == ['blocked'] * passes
    assert account.held() == {} and account.home_text() == ''
