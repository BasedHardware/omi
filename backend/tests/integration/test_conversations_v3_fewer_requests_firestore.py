"""The live builder pass with fewer database requests, against the baseline pass, on a real database.

Experiments outline_context_on_demand and tombstone_check_written_rows change how the live builder reads
documents. Here two synthetic accounts get the same recordings, the same late speech and the same model. One
runs the baseline pass, the other the pass with the two experiments on. After every step the two accounts
must hold the same documents, the model must have been asked the same questions, and the new pass must have
used no more reads, writes or round trips than the baseline (one step writes the lease once more). The two differences in outcome the experiments declare each have their own test.

Only the model, Cloud Tasks and the summary stage are stubbed. Every Firestore read, transaction and write
is real. Set V3_FEWER_REQUESTS_REPORT to a file path to save the per-step numbers as JSON lines.

Run: firebase emulators:exec --only firestore --project demo-v3-fewer-requests \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-v3-fewer-requests ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest -s tests/integration/test_conversations_v3_fewer_requests_firestore.py"
"""

from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from unittest.mock import patch
from uuid import uuid4

import pytest

from database import _client
from database import conversations_v3 as store, firestore_write_probe
from testing.firestore_read_budget import delta_reads, snapshot_reads
from utils.conversations.v3 import service
from utils.encryption import decrypt, encrypt
from utils.home_feed.projection import DISPLAY, VERSION, reveal_display
from tests.unit.fixtures.card_cut import cut_card

NEW = 'outline_context_on_demand,tombstone_check_written_rows'
RPCS = ('begin_transaction', 'commit', 'rollback', 'batch_get_documents', 'run_query', 'run_aggregation_query')
STARTED = datetime.now(timezone.utc).replace(microsecond=0)
# Finished speech sits on one UTC day two days back, so "earlier titles of the day" is the same set in every run.
DAY = (STARTED - timedelta(days=2)).replace(hour=9, minute=0, second=0)
STEP, SPOKEN = 8, 6  # one six-second line every eight seconds
# Random values the Home feed's commit hook stamps on every write: they differ between any two commits.
RANDOM_STAMPS = frozenset({VERSION, 'home_source_version', 'generation', 'policy_epoch'})


def segment(rid, index):
    return {
        'id': f'{rid}-s{index}',
        'text': f'Synthetic line {index} of {rid} about the plan for the trip and who books the hotel',
        'speaker': f'SPEAKER_0{index % 2}',
        'speaker_id': index % 2,
        'is_user': index % 2 == 0,
        'start': float(index * STEP),
        'end': float(index * STEP + SPOKEN),
    }


def recording(rid, started, lines, **fields):
    segments = [segment(rid, index) for index in range(lines)]
    return {
        'id': rid,
        'recording': True,
        'status': 'completed',
        'source': 'omi',
        'language': 'en',
        'data_protection_level': 'standard',
        'created_at': started,
        'started_at': started,
        'finished_at': started + timedelta(seconds=segments[-1]['end']),
        'transcript_segments': segments,
        'claims': [],
        'v3_pending': True,
        'v3_pending_since': started,
        **fields,
    }


def live_start():
    """Ninety seconds before the test creates the recording: a capture that is still running at the pass that
    follows, however long after this module was imported the test runs. An instant at or after STARTED
    compares as 'NOW', so this recording's times, and the times its conversation takes from them, are then
    compared as 'NOW' in both accounts; its lines, pieces and every other field are compared by value."""
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=90)


def more_speech(doc, lines):
    """The same recording with later lines landed: what a late batch unit or more live speech does to its row."""
    count = len(doc['transcript_segments']) + lines
    segments = [segment(doc['id'], index) for index in range(count)]
    return {
        'transcript_segments': segments,
        'finished_at': doc['started_at'] + timedelta(seconds=segments[-1]['end']),
        'v3_pending': True,
        'v3_pending_since': datetime.now(timezone.utc),
    }


def answer(messages, *, by):
    """A stand-in model answer whose title is a digest of the prompt, so a different prompt shows as a different title."""
    digest = hashlib.sha256(json.dumps(by(messages), default=str).encode()).hexdigest()[:8]
    return json.dumps(
        {
            'conversations': [
                {'first_line': 1, 'title': f'Topic {digest}', 'line': 'You planned it.', 'kind': 'conversation'}
            ]
        }
    )


def whole_prompt(messages):
    return messages


class Arm:
    def __init__(self, client, user, experiments):
        self.client, self.user, self.experiments = client, user, experiments
        self.coll = user.collection('conversations')
        self.totals = Counter()

    async def run(self, monkeypatch, *, by=whole_prompt):
        """One builder task for the account (its own follow-up passes included), with what it cost."""
        monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', self.experiments)
        api = self.client._firestore_api
        rpcs, paths, prompts, wakes = Counter(), [], [], []
        after = firestore_write_probe._after

        def capture(writes, response, partial):
            after(writes, response, partial)
            if not partial:
                paths.extend('/'.join(firestore_write_probe.write_op(write)[2][2:]) for write in writes)

        def counted(name):
            original = getattr(api, name)

            def call(*args, **kwargs):
                rpcs[name] += 1
                return original(*args, **kwargs)

            return call

        def model(uid, messages):
            prompts.append(json.loads(json.dumps(messages, default=str)))
            return answer(messages, by=by)

        async def no_summaries(uid, **kwargs):
            return None

        with ExitStack() as stack:
            stack.enter_context(patch.object(firestore_write_probe, '_after', side_effect=capture))
            for name in RPCS:
                stack.enter_context(patch.object(api, name, side_effect=counted(name)))
            stack.enter_context(patch.object(service.models, 'outline', model))
            stack.enter_context(patch.object(service.models, 'live_title', lambda uid, segments: 'Live synthetic talk'))
            stack.enter_context(patch.object(service, 'enqueue', lambda uid, **kwargs: wakes.append(sorted(kwargs))))
            stack.enter_context(patch.object(service, 'drain_processing', no_summaries))
            before = snapshot_reads()
            result = await service.reconcile(self.user.id, background=True)
            reads = delta_reads(before)
        cost = {
            'reads': int(reads.reads),
            'writes': len(paths),
            'round_trips': sum(rpcs.values()),
            'lease_writes': sum(1 for path in paths if path.startswith('conversation_v3_leases/')),
            'context_reads': int(sum(n for caller, n in reads.by_caller.items() if '_context:' in str(caller))),
            'model_calls': len(prompts),
        }
        self.totals.update(cost)
        return {'result': result, 'prompts': prompts, 'wakes': wakes, **cost}

    def conversation_of(self, rid):
        """The stored id of the live conversation made from one recording alone."""
        return next(
            doc.id
            for doc in self.coll.stream()
            if (doc.to_dict() or {}).get('v3_derived') and (doc.to_dict() or {}).get('v3_recording_ids') == [rid]
        )

    def state(self):
        """Every document of the account as a reader sees it, without what differs by clock or by account."""
        uid = self.user.id
        out = {}
        for doc in self.coll.stream():
            raw = doc.to_dict() or {}
            row = store.decode_row(uid, doc) if raw.get('v3_derived') else raw
            if isinstance(row.get(DISPLAY), str):
                row[DISPLAY] = reveal_display(uid, row[DISPLAY])
            out[f'conversations/{doc.id}'] = row
        for name in ('deleted_conversations', 'episode_links'):
            for doc in self.user.collection(name).stream():
                out[f'{name}/{doc.id}'] = doc.to_dict() or {}
        lease = self.user.collection('conversation_v3_leases').document('builder').get().to_dict() or {}
        cache = json.loads(decrypt(lease.pop('outline_cache'), uid)) if lease.get('outline_cache') else []
        # The key by lines is the new pass's own addition to a stored outline; everything else must match.
        out['outline_cache'] = [{k: v for k, v in row.items() if k != 'lines_key'} for row in cache]
        out['lease'] = {k: v for k, v in lease.items() if k not in ('token', 'until')}
        # A conversation's id is derived from the account, so name each by its place in the day instead.
        derived = sorted(
            (row['started_at'], row.get('v3_recording_ids') or [], key.split('/', 1)[1])
            for key, row in out.items()
            if key.startswith('conversations/') and row.get('v3_derived')
        )
        names = {uid: 'UID', **{cid: f'conversation-{index}' for index, (_, _, cid) in enumerate(derived)}}
        return _plain(out, names)


def _plain(value, names):
    if isinstance(value, dict):
        return {
            _plain(str(k), names): _plain(v, names)
            for k, v in sorted(value.items(), key=lambda item: str(item[0]))
            if not str(k).startswith('_v3_') and k not in RANDOM_STAMPS
        }
    if isinstance(value, (list, tuple)):
        return [_plain(item, names) for item in value]
    if isinstance(value, datetime):
        return 'NOW' if value >= STARTED else value.isoformat()
    if isinstance(value, str):
        for raw, name in names.items():
            value = value.replace(raw, name)
    return value


def differences(old, new, path=''):
    """Where two accounts' documents differ, as (path, baseline value, new value); empty when they match."""
    if isinstance(old, dict) and isinstance(new, dict):
        return [
            found
            for key in sorted(old.keys() | new.keys())
            for found in differences(old.get(key, '<absent>'), new.get(key, '<absent>'), f'{path}/{key}')
        ]
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return [found for index, (a, b) in enumerate(zip(old, new)) for found in differences(a, b, f'{path}[{index}]')]
    return [] if old == new else [(path, str(old)[:160], str(new)[:160])]


class Pair:
    """The baseline account and the account with the experiments on, kept in step."""

    def __init__(self, client, old, new, monkeypatch):
        self.old, self.new, self.monkeypatch = Arm(client, old, ''), Arm(client, new, NEW), monkeypatch
        self.arms = (self.old, self.new)
        self.steps = []

    def put(self, *docs):
        for arm in self.arms:
            for doc in docs:
                arm.coll.document(doc['id']).set(doc)

    def patch(self, rid, patch_for):
        for arm in self.arms:
            ref = arm.coll.document(rid)
            ref.update(patch_for(ref.get().to_dict()))

    async def step(self, label, *, by=whole_prompt, same=True, cheaper=('reads', 'writes', 'round_trips')):
        old = await self.old.run(self.monkeypatch, by=by)
        new = await self.new.run(self.monkeypatch, by=by)
        self.steps.append((label, old, new))
        _report(label, old, new)
        if same:
            assert new['result'] == old['result'], label
            assert new['prompts'] == old['prompts'], label
            assert new['wakes'] == old['wakes'], label
            found = differences(self.old.state(), self.new.state())
            assert not found, (label, found[:12])
            for key in cheaper:
                assert new[key] <= old[key], (label, key, old[key], new[key])
        return old, new


def _report(label, old, new):
    keys = ('result', 'reads', 'writes', 'round_trips', 'lease_writes', 'context_reads', 'model_calls')
    line = json.dumps({'step': label, 'old': {k: old[k] for k in keys}, 'new': {k: new[k] for k in keys}})
    print(line)
    path = os.getenv('V3_FEWER_REQUESTS_REPORT')
    if path:
        with open(path, 'a') as handle:
            handle.write(line + '\n')


@pytest.fixture
def pair(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    # Compare the legacy experiment arms through the outline policy kill switch.
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'off')
    # Outline Flex (default on) has its own coverage; these arms compare the Standard outline path.
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    # As in the other builder proofs: production keeps the first-week guarantee off until its gates are met.
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    client = _client.get_firestore_client()
    run = uuid4().hex[:12]
    users = [client.collection('users').document(f'{arm}-{run}') for arm in ('old', 'new')]
    for user in users:
        user.set({'time_zone': 'UTC', 'ai_user_profile': {'profile_text': 'Synthetic owner who plans trips.'}})
    try:
        yield Pair(client, *users, monkeypatch)
    finally:
        for user in users:
            client.recursive_delete(user)


def conversations(arm):
    return {
        key: row
        for key, row in arm.state().items()
        if key.startswith('conversations/') and row.get('v3_derived') and not row.get('deleted')
    }


@pytest.mark.asyncio
async def test_a_day_of_recordings_ends_in_the_same_documents_for_fewer_requests(pair):
    morning, noon = recording('morning', DAY, 30), recording('noon', DAY + timedelta(hours=3), 24)
    pair.put(morning, noon)
    old, new = await pair.step('two finished recordings')
    assert old['model_calls'] == 2 and len(conversations(pair.old)) == 2

    await pair.step('nothing new')

    pair.patch('noon', lambda doc: more_speech(doc, 6))
    # The one step that costs the new pass more: outline_context_on_demand stores the grown outline under its key
    # by lines, one more write of the lease document inside the same commit.
    old, new = await pair.step('late speech lands on a finished recording', cheaper=('reads', 'round_trips'))
    assert new['writes'] == old['writes'] + 1 and new['lease_writes'] == old['lease_writes'] + 1

    # A recording whose transcript arrives late, between two conversations that already exist.
    pair.put(recording('between', DAY + timedelta(hours=1, minutes=30), 20))
    await pair.step('an older recording lands late')

    # A capture that is still running: its conversation is open and grows with each pass.
    pair.put(recording('live', live_start(), 4))
    await pair.step('first speech of a running capture')
    for round_ in range(3):
        pair.patch('live', lambda doc: more_speech(doc, 2))
        await pair.step(f'more live speech {round_ + 1}')

    # A discarded recording still carries its marker: the pass clears it and loads nothing for it.
    pair.put(recording('thrown-away', DAY + timedelta(hours=5), 3, discarded=True))
    await pair.step('a discarded recording owes a pass')

    await pair.step('nothing new again')

    old, new = pair.old.totals, pair.new.totals
    assert new['model_calls'] == old['model_calls']
    for key in ('reads', 'round_trips'):
        assert new[key] < old[key], (key, old[key], new[key])
    # The background for the outline prompt is read only on passes that ask the model.
    assert new['context_reads'] < old['context_reads']
    _report('TOTAL', {'result': 'total', **old}, {'result': 'total', **new})


@pytest.mark.asyncio
async def test_a_backlog_larger_than_one_page_drains_to_the_same_documents(pair):
    # 60 pending recordings: more than the terminal scan's 50 and the load page's 32.
    pair.put(
        *(recording(f'r{index:02d}', DAY - timedelta(days=3) + timedelta(minutes=30 * index), 3) for index in range(60))
    )
    for round_ in range(6):
        old, new = await pair.step(f'backlog task {round_ + 1}')
        if not any(doc.get('v3_pending') for doc in pair.old.state().values() if isinstance(doc, dict)):
            break
    assert len(conversations(pair.old)) == 60
    assert not any(doc.get('v3_pending') for doc in pair.new.state().values() if isinstance(doc, dict))


@pytest.mark.asyncio
async def test_a_parked_or_busy_account_is_answered_the_same_without_a_lease_write(pair):
    later = datetime.now(timezone.utc) + timedelta(minutes=30)
    for arm in pair.arms:
        arm.user.collection('conversation_v3_leases').document('builder').set(
            {'v3_blocked_reason': 'target_exists', 'v3_blocked_count': 2, 'v3_backoff_until': later}
        )
    pair.put(recording('morning', DAY, 10))
    # The back-off state is read inside the lease claim: a transaction of three round trips, two reads batched
    # in one BatchGet with the account-deletion fence.
    old, new = await pair.step('parked')
    assert old['result'] == new['result'] == 'backoff'
    assert new['reads'] == old['reads'] == 2 and new['round_trips'] == old['round_trips'] == 3
    assert new['lease_writes'] == old['lease_writes'] == 0
    assert not conversations(pair.new)

    for arm in pair.arms:
        arm.user.collection('conversation_v3_leases').document('builder').set({'token': 'another-task', 'until': later})
    old, new = await pair.step('another task holds the lease')
    assert old['result'] == new['result'] == 'busy'
    assert new['lease_writes'] == 0


@pytest.mark.asyncio
async def test_an_outline_is_kept_when_only_the_background_changed(pair):
    """The one difference outline_context_on_demand declares."""
    pair.put(recording('noon', DAY + timedelta(hours=3), 24))
    await pair.step('one finished recording')
    before = {arm: (conversations(arm), arm.state()['outline_cache']) for arm in pair.arms}
    for arm in pair.arms:
        arm.user.update({'ai_user_profile': {'profile_text': 'Synthetic owner who now plans conferences.'}})
    # The recording owes a pass again although no line changed (a speaker field write does this).
    pair.patch('noon', lambda doc: {'v3_pending': True, 'v3_pending_since': datetime.now(timezone.utc)})
    old, new = await pair.step('same lines, new profile', same=False)
    assert old['result'] == new['result'] == 'committed'
    # Baseline: the prompt changed with the profile, so the stretch is asked about again and stored anew.
    assert old['model_calls'] == 1 and old['context_reads'] > 0
    assert pair.old.state()['outline_cache'] != before[pair.old][1]
    # New: the stretch is found by its lines. No model call, no background read, and the conversation, its
    # title and the stored outline with its fingerprint are what they were.
    assert new['model_calls'] == 0 and new['context_reads'] == 0
    assert (conversations(pair.new), pair.new.state()['outline_cache']) == before[pair.new]


def tombstone(arm, cid):
    arm.user.collection('deleted_conversations').document(cid).set({'deleted': True})


@pytest.mark.asyncio
async def test_a_deleted_conversation_is_handled_the_same_once_the_delete_released_its_claims(pair):
    """A user's delete as the product performs it: the tombstone, then the claims released on the recording."""
    first = recording('first', DAY, 20)
    pair.put(first, recording('second', first['finished_at'] + timedelta(minutes=10), 20))
    await pair.step('two neighbouring recordings')
    for arm in pair.arms:
        cid = arm.conversation_of('first')
        tombstone(arm, cid)
        cut_card(arm.user.id, store.decode_row(arm.user.id, arm.coll.document(cid).get()), firestore_client=arm.client)
    pair.patch('second', lambda doc: more_speech(doc, 4))
    old, new = await pair.step('late speech next to a deleted conversation')
    assert old['result'] == 'committed'
    pair.patch('first', lambda doc: more_speech(doc, 4))
    await pair.step('late speech on the deleted conversation\'s recording')


@pytest.mark.asyncio
async def test_an_unchanged_conversation_with_a_tombstone_no_longer_parks_the_account(pair):
    """The one difference tombstone_check_written_rows declares.

    The state is a delete caught half way: the tombstone exists, the claims are not released yet and the
    conversation document is still there, equal to what the pass plans for it."""
    # Two recordings ten minutes apart: two conversations, each inside the other's neighbour window.
    first = recording('first', DAY, 20)
    pair.put(first, recording('second', first['finished_at'] + timedelta(minutes=10), 20))
    await pair.step('two neighbouring recordings')
    assert len(conversations(pair.old)) == 2
    deleted = {arm: arm.conversation_of('first') for arm in pair.arms}
    for arm in pair.arms:
        tombstone(arm, deleted[arm])
    revisions = {arm: arm.coll.document(deleted[arm]).get().update_time for arm in pair.arms}

    pair.patch('second', lambda doc: more_speech(doc, 4))
    old, new = await pair.step('late speech next to a half-deleted conversation', same=False)
    # Baseline: the whole pass is refused and the account is parked, so the neighbour's speech waits.
    assert old['result'] == 'blocked'
    assert pair.old.state()['lease']['v3_blocked_reason'] == 'target_deleted'
    # New: the neighbour's speech is committed. The tombstoned conversation is not touched in either account.
    assert new['result'] == 'committed'
    assert not pair.new.state()['lease'].get('v3_blocked_reason')
    spoken = lambda arm: sum(
        len(row['transcript_segments']) for row in conversations(arm).values() if row['v3_recording_ids'] == ['second']
    )
    assert (spoken(pair.old), spoken(pair.new)) == (20, 24)
    for arm in pair.arms:
        assert arm.coll.document(deleted[arm]).get().update_time == revisions[arm]


@pytest.mark.asyncio
async def test_a_tombstoned_conversation_is_never_written(pair):
    """The guarantee tombstone_check_written_rows keeps: a tombstoned conversation is never rewritten,
    and confirmed-deleted targets fed by pending recordings are omitted cleanly so the owner stops retrying."""
    pair.put(recording('live', live_start(), 4))
    await pair.step('first speech of a running capture')
    deleted = {arm: arm.conversation_of('live') for arm in pair.arms}
    for arm in pair.arms:
        tombstone(arm, deleted[arm])
    revisions = {arm: arm.coll.document(deleted[arm]).get().update_time for arm in pair.arms}
    # More speech for the open conversation: the pass omits the confirmed-deleted target without writing it.
    pair.patch('live', lambda doc: more_speech(doc, 3))
    old, new = await pair.step('more speech for a tombstoned open conversation')
    assert old['result'] == new['result'] == 'committed'
    for arm in pair.arms:
        assert arm.coll.document(deleted[arm]).get().update_time == revisions[arm]
        rec = arm.coll.document('live').get().to_dict() or {}
        assert rec.get('v3_pending') is False
        assert deleted[arm] in (rec.get('v3_target_deleted') or [])


@pytest.mark.parametrize('experiments', ['', 'outline_context_on_demand'])
@pytest.mark.asyncio
async def test_near_limit_outline_cache_allows_the_owner_to_make_progress(pair, experiments):
    arm = pair.new
    arm.experiments = experiments
    pair.monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', experiments)
    uid, client = arm.user.id, arm.client
    ref = arm.user.collection('conversation_v3_leases').document('builder')
    cache = [{'fingerprint': str(i), 'entries': [{'title': 'a' * 7600}]} for i in range(100)]
    lease = {
        'token': 'active',
        'until': datetime.now(timezone.utc) + timedelta(minutes=2),
        'outline_cache': encrypt(json.dumps(cache), uid),
        'preserved_sibling': 'p' * 18_000,
    }
    ref.set(lease)
    store.save_outline(uid, 'active', 'last', [{'title': 'b' * 10_000}], firestore_client=client)
    cached = json.loads(decrypt(ref.get().get('outline_cache'), uid))
    assert cached[-1]['fingerprint'] == 'last'
    assert 1 < len(cached) < 101
    # Final projection also writes the cache supplied by the pass, which can still be too large.
    additional = {'fingerprint': 'commit', 'entries': [{'title': 'c' * 12_000}]}
    store.commit_projection(uid, 'active', {}, {}, [], [*cache, additional], firestore_client=client)
    assert json.loads(decrypt(ref.get().get('outline_cache'), uid))[-1] == additional
    assert ref.get().get('preserved_sibling') == lease['preserved_sibling']
    store.leases.release(uid, 'builder', 'active', firestore_client=client)
    arm.coll.document('r').set(recording('r', DAY, 18))
    result = await arm.run(pair.monkeypatch)
    assert result['result'] == 'committed'
    assert arm.conversation_of('r')
    assert ref.get().get('preserved_sibling') == lease['preserved_sibling']


def test_uncacheable_outline_does_not_overwrite_older_entries_or_authoritative_fields(pair):
    arm = pair.new
    uid, client = arm.user.id, arm.client
    ref = arm.user.collection('conversation_v3_leases').document('builder')
    token = 'valid'
    ref.set({'token': token, 'until': datetime.now(timezone.utc) + timedelta(minutes=2)})
    store.save_outline(uid, token, 'small', [{'title': 'fits'}], firestore_client=client)
    store.save_outline(uid, token, 'huge', [{'title': 'a' * 800_000}], firestore_client=client)
    assert [entry['fingerprint'] for entry in json.loads(decrypt(ref.get().get('outline_cache'), uid))] == ['small']
    # A nearly full authoritative sibling leaves no cache budget. The tiny previously stored cache fits
    # physically but must be evicted so that normal lease bookkeeping can proceed.
    sibling = 's' * 1_043_000
    ref.update({'sibling': sibling})
    store.save_outline(uid, token, 'tiny', [], firestore_client=client)
    row = ref.get().to_dict()
    assert row['sibling'] == sibling and row['token'] == token
    assert 'outline_cache' not in row
