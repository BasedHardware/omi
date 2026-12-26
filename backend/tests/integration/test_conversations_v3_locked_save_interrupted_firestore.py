"""A locked-closure save that stops between two of its batches, on the real builder and the emulator.

A save of up to 16 batches (CONVERSATIONS_V3_LOCKED_MAX_BATCHES) is one transaction per batch, so it can stop with
some of them stored: the process dies, the lease runs out, or the batch limit is lowered before the rest is written.
Each test stops a save after its eighth batch and asserts what is stored at that moment and after the next pass:
every stored conversation is already whole, nothing is owned twice, nothing is lost, and the recordings stay owed
until the last batch. Only the LLM, Cloud Tasks and notes drain are stubbed.

Run: FIRESTORE_EMULATOR_HOST=127.0.0.1:<port> GOOGLE_CLOUD_PROJECT=demo-v3-closure-cost \\
     pytest -s tests/integration/test_conversations_v3_locked_save_interrupted_firestore.py
"""

from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store, conversations_v3_leases as leases
from tests.integration.test_conversations_v3_locked_closure_cost_firestore import (  # noqa: F401 -- owner is a fixture
    ROOT,
    STEP,
    _report,
    append_tail,
    custody,
    one_pass,
    owner,
    recording,
    seed,
)

# A measured closure (1,156 rows over 20 recordings, 12 batches) at a third of its size, with the bounds scaled down
# the same way, so the suite stays short. Every one of the recordings is waiting.
SHAPE = dict(heavy=240, neighbours=9, per_neighbour=20)
ROWS = 'rows_400_waiting_10'
RECORDINGS = ['heavy', *(f'n{k:02d}' for k in range(SHAPE['neighbours']))]
STOP_AFTER = 8


class ProcessDied(Exception):
    """The instance is gone: nothing after this point runs, so the lease is never released."""


@pytest.fixture
def waiting(owner, monkeypatch):
    """A closure past the ordinary bound that needs 10 to 16 batches, with lines owed in every recording."""
    client, user = owner
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 256)
    monkeypatch.setattr(store, 'LOCKED_MAX_BATCHES', 16)
    monkeypatch.setattr(store, 'BATCH_ROW_BYTES', 72 * 1024)  # stored speech is what splits a real closure
    seed(user, tail=3, eligible=False, **SHAPE)
    coll = user.collection('conversations')
    for rid in RECORDINGS[1:]:
        # Lines 8-11 of every neighbour lose their card: unplaced speech between two locked fragments.
        doc = coll.document(rid).get().to_dict()
        gone = {f'frag-{rid}-s{i}' for i in range(8, 12)}
        for cid in gone:
            coll.document(cid).delete()
        coll.document(rid).update(
            {
                'claims': [c for c in doc['claims'] if c['conversation_id'] not in gone],
                'v3_pending': True,
                'v3_pending_since': ROOT,
            }
        )
    return client, user


def lease_of(user):
    return user.collection('conversation_v3_leases').document('builder')


def stored(user):
    return {d.id: (d.update_time, d.to_dict()) for d in user.collection('conversations').stream()}


def lines(row):
    return tuple(s['id'] for s in row.get('transcript_segments') or () if isinstance(s, dict))


def shown(live):
    return {cid: row for cid, row in live.items() if row.get('home_hidden') is not True}


def assert_complete(user, recordings=RECORDINGS):
    """Nothing owed, every segment owned by exactly one live conversation, no claim on a missing one."""
    docs, live, lease, owners, segments, claims = custody(user, recordings=recordings)
    assert not lease.get('v3_blocked_reason')
    assert [rid for rid in recordings if docs[rid].get('v3_pending')] == []
    assert {sid: owners[sid] for sid in segments if owners[sid] != 1} == {}
    assert {cid for rid in recordings for cid, *_ in claims[rid]} <= live.keys()
    return live


def assert_whole_prefix(user, before):
    """What an interrupted save left behind: only whole conversations, no line shown twice, every recording owed."""
    docs, live, _, owners, _, claims = custody(user, recordings=RECORDINGS)
    added = live.keys() - before.keys()
    assert all(docs[rid]['v3_pending'] for rid in RECORDINGS)
    assert [sid for sid, count in owners.items() if count > 1] == []
    claimed = Counter(cid for rid in RECORDINGS for cid, *_ in claims[rid])
    assert claimed.keys() <= live.keys() and all(claimed[cid] for cid in added)  # row and claim land together
    for cid in live.keys() & before.keys():
        assert lines(live[cid]) == lines(before[cid]), 'a locked conversation changed its lines'
    return live


def reset(user, docs):
    """Put every conversation back as it was, for a second run over the same closure."""
    for cid in stored(user).keys() - docs.keys():
        user.collection('conversations').document(cid).delete()
    for cid, (_, row) in docs.items():
        user.collection('conversations').document(cid).set(row)
    lease_of(user).set({'v3_bounded_pending_attempted': True})


class Save:
    """One reconcile whose save is stopped, or joined by another writer, right before batch ``at`` + 1 starts."""

    def __init__(self, at, during):
        self.at, self.during, self.batches, self.ran = at, during, 0, False

    async def run(self, client, user, monkeypatch, *, dies=False):
        real = leases.renew

        def renew(uid, key, token, **kwargs):
            if self.batches == self.at and not self.ran:
                self.ran = True
                self.during()
            return real(uid, key, token, **kwargs)

        def stored_one():
            self.batches += 1

        with monkeypatch.context() as patched:
            patched.setattr(leases, 'renew', renew)
            if dies:
                patched.setattr(leases, 'release', lambda *a, **k: None)  # a dead process releases nothing
            return await one_pass(client, user, outline_every=0, after_batch=stored_one)


def die():
    raise ProcessDied()


async def finish(client, user, label):
    result = await one_pass(client, user, outline_every=0)
    _report(ROWS, 'serving_timing', label, result)
    assert result['result'] == 'committed'
    return assert_complete(user)


async def stopped_at_eight(client, user, monkeypatch):
    """A save whose process died after its eighth batch, with its lease left behind."""
    before = {cid: row for cid, row in custody(user, recordings=RECORDINGS)[1].items()}
    save = Save(STOP_AFTER, die)
    with pytest.raises(ProcessDied):
        await save.run(client, user, monkeypatch, dies=True)
    assert save.batches == STOP_AFTER
    prefix = assert_whole_prefix(user, before)
    assert prefix.keys() - before.keys(), 'the stopped save stored no new conversation, so it proves nothing'
    return before, prefix


@pytest.mark.asyncio
async def test_a_dead_process_leaves_whole_conversations_and_the_next_pass_finishes(waiting, monkeypatch):
    client, user = waiting
    before, prefix = await stopped_at_eight(client, user, monkeypatch)
    # The dead pass still holds the lease: nobody writes over it until it runs out.
    held = await one_pass(client, user, outline_every=0)
    assert held['result'] == 'busy' and held['writes_conversations'] == 0
    lease_of(user).update({'until': datetime.now(timezone.utc)})
    finished = await finish(client, user, 'finished_after_stop')
    for cid in prefix:
        assert cid in finished, 'a stored conversation disappeared'
        for field in ('started_at', 'finished_at', 'v3_recording_ids'):
            assert prefix[cid][field] == finished[cid][field], 'a half-built conversation was stored'
        assert lines(prefix[cid]) == lines(finished[cid]), 'a half-built conversation was stored'
    # Home between the two passes: only cards it showed before, or cards that stay once the save is complete.
    assert shown(prefix).keys() <= shown(before).keys() | shown(finished).keys()


@pytest.mark.asyncio
async def test_a_stopped_save_ends_where_an_unbroken_one_does(waiting, monkeypatch):
    client, user = waiting
    start = stored(user)
    unbroken = Save(None, die)
    whole = await unbroken.run(client, user, monkeypatch)
    _report(ROWS, 'serving_timing', 'unbroken', whole)
    assert whole['result'] == 'committed' and 10 <= unbroken.batches <= 16
    expected = assert_complete(user)
    cards = lambda live: sorted((lines(row), row.get('home_hidden') is True) for row in live.values())
    wanted = cards(expected)
    reset(user, start)
    await stopped_at_eight(client, user, monkeypatch)
    lease_of(user).update({'until': datetime.now(timezone.utc)})
    assert cards(await finish(client, user, 'finished_like_unbroken')) == wanted


@pytest.mark.asyncio
async def test_a_lease_that_runs_out_stops_the_save_and_the_other_pass_finishes_it(waiting, monkeypatch):
    client, user = waiting
    before = custody(user, recordings=RECORDINGS)[1]

    def another_pass_took_over():
        now = datetime.now(timezone.utc)
        lease_of(user).update({'token': 'another', 'until': now + timedelta(seconds=leases.LEASE_SECONDS)})

    save = Save(STOP_AFTER, another_pass_took_over)
    late = await save.run(client, user, monkeypatch)
    assert late['result'] == 'raced' and save.batches == STOP_AFTER  # not one batch after the lease was gone
    assert_whole_prefix(user, before)
    assert lease_of(user).get().to_dict()['token'] == 'another'  # the late pass does not release another's lease
    lease_of(user).update({'until': datetime.now(timezone.utc)})
    await finish(client, user, 'finished_after_lease_lost')


@pytest.mark.asyncio
async def test_a_recording_uploaded_between_batches_waits_for_the_next_pass(waiting, monkeypatch):
    client, user = waiting
    started = ROOT + timedelta(seconds=SHAPE['heavy'] * STEP + 60)

    def upload():
        doc, _ = recording('late', started, 4, pending=True, claimed=0, eligible=False)
        user.collection('conversations').document('late').set(doc)

    save = Save(STOP_AFTER, upload)
    first = await save.run(client, user, monkeypatch)
    assert first['result'] == 'committed' and save.batches >= 10
    assert_complete(user)  # the save that was running is whole without it
    late = user.collection('conversations').document('late').get().to_dict()
    assert late['v3_pending'] is True and not late['claims']
    second = await one_pass(client, user, outline_every=0)
    assert second['result'] == 'committed'
    assert_complete(user, [*RECORDINGS, 'late'])


@pytest.mark.asyncio
async def test_new_speech_on_a_loaded_recording_between_batches_is_placed_by_the_next_pass(waiting, monkeypatch):
    client, user = waiting
    save = Save(STOP_AFTER, lambda: append_tail(user, 3))
    first = await save.run(client, user, monkeypatch)
    _report(ROWS, 'serving_timing', f'speech_between_batches_{first["result"]}', first)
    docs, live, _, owners, segments, _ = custody(user, recordings=RECORDINGS)
    assert docs['heavy']['v3_pending'] is True  # the new lines are still owed
    assert max(owners.values()) == 1
    assert {sid for sid in segments if not owners[sid]} >= {s['id'] for s in docs['heavy']['transcript_segments'][-3:]}
    await finish(client, user, 'finished_after_new_speech')


@pytest.mark.asyncio
async def test_the_limit_can_go_back_to_six_while_a_save_is_half_done(waiting, monkeypatch):
    client, user = waiting
    _, prefix = await stopped_at_eight(client, user, monkeypatch)
    lease_of(user).update({'until': datetime.now(timezone.utc)})
    halfway = stored(user)
    monkeypatch.setattr(store, 'LOCKED_MAX_BATCHES', 6)
    parked = await one_pass(client, user, outline_every=0)
    _report(ROWS, 'serving_timing', 'back_to_six', parked)
    assert parked['result'] == 'blocked' and parked['writes_conversations'] == 0 and parked['transactions_commit'] == 0
    assert stored(user) == halfway  # not one recording or conversation changed
    assert lease_of(user).get().to_dict()['v3_blocked_reason'] == 'v3_derived_budget'
    # Raising it again picks up where the save stopped.
    monkeypatch.setattr(store, 'LOCKED_MAX_BATCHES', 16)
    lease_of(user).update({'v3_backoff_until': datetime.now(timezone.utc) - timedelta(minutes=1)})
    finished = await finish(client, user, 'finished_after_six')
    assert prefix.keys() <= finished.keys()
