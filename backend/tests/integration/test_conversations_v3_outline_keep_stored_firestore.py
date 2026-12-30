"""Experiment ``outline_keep_stored`` against the baseline, on a real database.

Each test tells one story twice, to two accounts in the same Firestore emulator: ``off`` (the baseline: no
flag rule admits it) and ``on`` (admitted through the per-account resolver, as a flag store rule would). Both
receive the same recordings at the same instants and the same builder passes. After every pass everything
stored under the two accounts is compared, apart from the builder's own lease document (the stored outline
list lives there, and that list is what the experiment changes):

- every conversation: title, overview, transcript, time span, status, visibility, discard and hidden marks,
  the recordings it was cut from, the summary it owes or has;
- every recording row: pending marks and the claims conversations hold on it;
- the Home feed rows;
- which summaries were written and from what input, and which conversation-created deliveries went out;
- whether a conversation kept its id from one pass to the next.

What runs for real: the builder pass (``service.reconcile``: load, stretches, outline cache, planner, commit),
its lease and per-key attempt counters, the summary stage's begin and settle writes, the created-delivery
claim, and the speaker write that re-arms a recording (``update_conversation_segments``). What is faked: the
outline and live-title models, the summary writer's model (it writes a digest of its input through the real
persist), Cloud Tasks and the integrations fanout.

The outline model here answers by prompt: its answer carries a digest of everything it was asked, so a prompt
that differs by one word shows as another title. ``steady`` gives the same answer to the same prompt, so any
difference between the accounts comes from the experiment alone. ``drifting`` answers a repeated prompt
differently each time, as a real model does.

What the stories establish. With a steady model nothing stored differs, in every story but one: the baseline's
third visit to an unchanged stretch, where it has spent both model attempts and plans from the fallback
outline. With a drifting model the same happens one visit earlier. In those two stories the accounts hold the
same conversations with the same cuts, transcripts, statuses, summaries owed and deliveries, and only the
model's wording of titles outlined afterwards is left out of the comparison (``wording_may_differ``).

The v3 settings are production's own (``deploy/runtime_env.yaml``, service ``backend-sync``).

Run: FIRESTORE_EMULATOR_HOST=127.0.0.1:<port> GOOGLE_CLOUD_PROJECT=demo-outline-keep-stored \\
     pytest -q tests/integration/test_conversations_v3_outline_keep_stored_firestore.py
"""

from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
from unittest.mock import patch
from uuid import uuid4

import pytest

from config import reliability_experiments
from database import _client
from database import conversations as conversations_db, conversations_v3 as store, pipeline_ledger
from testing.pipeline_lab.stack.runtime_env import overlay_from_runtime_env
from utils import cloud_tasks
from utils.conversations import process_conversation
from utils.conversations.v3 import created, outline as outline_module, service
from utils.encryption import decrypt

EXPERIMENT = reliability_experiments.OUTLINE_KEEP_STORED_FLAG_KEY
RUNTIME_ENV = Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml'
LEASES = 'conversation_v3_leases'
OPAQUE = '<written during the run>'
UNANSWERABLE = 'zqx-no-outline'  # speech the fake outline model answers with something that is not an outline
# Every fake model answer carries its digest, so the model's words can be told from everything else.
WORDING = re.compile(r'(Topic|Summary|Live) [0-9a-f]{8}(?: take \d+)?')
TOKEN = re.compile(r'[0-9a-f]{32}')
SEALED = re.compile(r'[A-Za-z0-9+/]+={0,2}')


def speech(rid, start, end, *, every=5, topic='the plan for the trip'):
    """One line every ``every`` seconds from ``start`` to ``end`` (seconds into the recording), two speakers."""
    lines = []
    for index, offset in enumerate(range(int(start), int(end), every)):
        lines.append(
            {
                'id': f'{rid}-{offset}',
                'text': f'synthetic line {offset} of {rid} about {topic} that we talked through today',
                'speaker': f'SPEAKER_0{index % 2}',
                'speaker_id': index % 2,
                'is_user': index % 2 == 0,
                'start': float(offset),
                'end': float(offset + every - 1),
            }
        )
    return lines


def recording(rid, started, segments, landed):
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
        'v3_pending': True,
        'v3_pending_since': landed,
        'v3_speech_landed_at': landed,
    }


class Account:
    def __init__(self, client, arm, run):
        self.arm = arm
        self.run = run
        self.user = client.collection('users').document(f'outline-{arm}-{uuid4().hex}')
        self.uid = self.user.id
        self.prompts = []  # one digest per outline model call
        self.asked = Counter()
        self.context = []  # the preceding-conversation line of every prompt that had one
        self.summaries = []  # (pass, conversation, digest of what the summary writer was given, of its speech)
        self.deliveries = []  # (pass, conversation): conversation-created fanouts
        self.tasks = 0
        self.names = {}  # conversation id -> a name that is the same in both accounts
        self.ids = {}  # that name -> every id it has had
        self.stamps = {}  # field -> the random version stamps it has held

    @property
    def conversations(self):
        return self.user.collection('conversations')

    def stored_outlines(self):
        lease = self.user.collection(LEASES).document('builder').get().to_dict() or {}
        return json.loads(decrypt(lease['outline_cache'], self.uid)) if lease.get('outline_cache') else []

    def attempts(self):
        lease = self.user.collection(LEASES).document('builder').get().to_dict() or {}
        return sorted((lease.get('outline_attempts') or {}).values())


class World:
    """Two accounts and the fakes around the real pipeline code."""

    def __init__(self, client, model='steady'):
        self.client = client
        self.model = model
        # Story instants are whole seconds before the story starts; anything stamped later is a write time.
        self.run = datetime.now(timezone.utc).replace(microsecond=0)
        # Recording A starts eight hours back, recording B six. A lasts 26 minutes; when that span would cross
        # midnight UTC it starts half an hour earlier, because a run in those 26 minutes of the day outlines
        # one more stretch in the baseline and the counts below no longer hold (seen 2026-12-01 07:53 UTC).
        self.A, self.B = self.ago(hours=8), self.ago(hours=6)
        if self.A.date() != (self.A + timedelta(seconds=1560)).date():
            self.A -= timedelta(minutes=30)
        self.off, self.on = Account(client, 'off', self.run), Account(client, 'on', self.run)
        self.accounts = {account.uid: account for account in (self.off, self.on)}
        self.steps = 0
        self.wording_may_differ = False

    def ago(self, **delta):
        return self.run - timedelta(**delta)

    def seconds_into_a(self, name):
        """How far into recording A the conversation of this name starts."""
        started = float(name.split('@')[1].split('s')[0])
        return started - (self.A - self.run).total_seconds()

    def named(self, started):
        """The name ``view`` gives the conversation that starts at this instant."""
        return f'conversation@{(started - self.run).total_seconds():+.0f}s'

    # -- fakes ---------------------------------------------------------------------------------------------

    def outline(self, uid, messages):
        account = self.accounts[uid]
        prompt = hashlib.sha256(json.dumps(messages, default=str, sort_keys=True).encode()).hexdigest()[:8]
        account.prompts.append(prompt)
        account.asked[prompt] += 1
        account.context.extend(text for _, text in messages if text.startswith('Preceding conversation: '))
        if UNANSWERABLE in json.dumps(messages, default=str):
            return 'not an outline'
        answer = prompt if self.model == 'steady' else f'{prompt} take {account.asked[prompt]}'
        return json.dumps({'answer': answer})

    @staticmethod
    def parse(real_parse):
        def parse(content, group):
            answer = json.loads(content)['answer']
            count = len(group['lines'])
            # A long stretch holds two topics with different people, so one outline yields two conversations.
            firsts = [1, count // 2 + 1] if count >= 100 else [1]
            chapters = [
                {
                    'first_line': first,
                    'title': f'Topic {answer} part {part}',
                    'line': f'You talked about {answer}.',
                    'kind': 'conversation',
                    'people': [f'Person {part}'],
                }
                for part, first in enumerate(firsts, 1)
            ]
            return real_parse(json.dumps({'conversations': chapters}), group)

        return parse

    def live_title(self, uid, segments):
        text = ' '.join(str(segment.get('text') or '') for segment in segments)
        return 'Live ' + hashlib.sha256(text.encode()).hexdigest()[:8]

    def summarise(self, uid, language, conversation, *, persistence_observer, **kwargs):
        """The summary writer: the real persist of a result that is a digest of what the writer was given."""
        account = self.accounts[uid]
        row = service._load_processing_row(uid, conversation.id)
        heard = {
            'kind': row.get('kind'),
            'span': [row.get('started_at'), row.get('finished_at')],
            'lines': [
                [segment.get('text'), segment.get('speaker'), segment.get('is_user'), segment.get('person_id')]
                for segment in row.get('transcript_segments') or []
            ],
        }
        given = {**heard, 'title': (row.get('structured') or {}).get('title')}
        digest, speech_digest = (
            hashlib.sha256(json.dumps(part, default=str, sort_keys=True).encode()).hexdigest()[:8]
            for part in (given, heard)
        )
        # The second digest leaves the title out: it is the speech the summary was written from.
        account.summaries.append((self.steps, conversation.id, f'Summary {digest}', speech_digest))
        structured = {
            **(row.get('structured') or {}),
            'overview': f'Summary {digest} of {len(heard["lines"])} lines.',
            'category': 'other',
        }
        payload = {**row, 'status': 'completed', 'structured': structured}
        persistence_observer(conversations_db.persist_processing_result_with_lifecycle(uid, payload))
        return conversation.model_copy(update={'status': 'completed'})

    async def fanout(self, uid, conversation, **kwargs):
        account = self.accounts[uid]
        account.deliveries.append((self.steps, conversation.id))

    def tasks_client(self):
        world = self

        class Tasks:
            queue_path = staticmethod(cloud_tasks.tasks_v2.CloudTasksClient.queue_path)
            task_path = staticmethod(cloud_tasks.tasks_v2.CloudTasksClient.task_path)

            def create_task(self, *, parent, task):
                uid = json.loads(task.http_request.body)['uid']
                world.accounts[uid].tasks += 1

        return Tasks()

    def patches(self):
        stack = ExitStack()
        stack.enter_context(patch.object(service.models, 'outline', self.outline))
        stack.enter_context(patch.object(outline_module, 'parse', self.parse(outline_module.parse)))
        stack.enter_context(patch.object(service.models, 'live_title', self.live_title))
        stack.enter_context(patch.object(process_conversation, 'process_conversation', self.summarise))
        stack.enter_context(patch.object(created, 'trigger_external_integrations', self.fanout))
        stack.enter_context(patch.object(cloud_tasks, '_get_tasks_client', self.tasks_client))
        stack.enter_context(patch.object(cloud_tasks, '_invoker_sa', lambda: 'tasks@example.test'))
        return stack

    # -- the story -----------------------------------------------------------------------------------------

    def land(self, rid, started, segments, landed):
        """A recording row with its speech arrives, owing the builder a pass."""
        for account in self.accounts.values():
            account.conversations.document(rid).set(recording(rid, started, segments, landed))

    def grow(self, rid, started, segments, landed):
        """More speech of a recording that is still being captured becomes visible."""
        for account in self.accounts.values():
            account.conversations.document(rid).update(
                {
                    'transcript_segments': segments,
                    'finished_at': started + timedelta(seconds=segments[-1]['end']),
                    'v3_pending': True,
                    'v3_pending_since': landed,
                    'v3_speech_landed_at': landed,
                }
            )

    def name_speaker(self, rid, segments, index, person):
        """The user names a speaker on one line: the real field write, which re-arms the recording."""
        segments[index]['person_id'] = person
        for account in self.accounts.values():
            assert conversations_db.update_conversation_segments(
                account.uid, rid, [dict(segment) for segment in segments], segment_update_fields=('person_id',)
            )
            assert account.conversations.document(rid).get().to_dict()['v3_pending'] is True

    async def builder(self, **options):
        """One builder wake for each account, then the comparison of what the two accounts now hold."""
        self.steps += 1
        outcomes = {}
        for account in self.accounts.values():
            outcomes[account.arm] = await service.reconcile(account.uid, **options)
        assert outcomes['off'] == outcomes['on'], outcomes
        return self.compare()

    async def opened(self, name):
        """The app opens one conversation: the on-open pass for it."""
        self.steps += 1
        outcomes = {}
        for account in self.accounts.values():
            cid = next(cid for cid, known in account.names.items() if known == name)
            outcomes[account.arm] = await service.reconcile(account.uid, on_open=True, conversation_id=cid)
        assert outcomes['off'] == outcomes['on'], outcomes
        self.compare()
        return outcomes['off']

    def compare(self):
        """The two accounts hold the same things. While ``wording_may_differ`` the model's own words are left
        out of the comparison (titles, overviews, live titles); everything else still has to match."""
        off, on = view(self.off), view(self.on)
        if self.wording_may_differ:
            off, on = _without_wording(off), _without_wording(on)
        assert set(off) == set(on), f'pass {self.steps}: documents differ: {sorted(set(off) ^ set(on))}'
        different = {path: _difference(off[path], on[path]) for path in off if off[path] != on[path]}
        assert not different, f'pass {self.steps}: the accounts differ\n' + json.dumps(different, indent=1)[:6000]
        return off

    def titles(self, account):
        """Title and overview of every conversation of the account, by its name."""
        return {
            path.split('/', 1)[1]: [(row.get('structured') or {}).get(key) for key in ('title', 'overview')]
            for path, row in view(account).items()
            if path.startswith('conversations/conversation@')
        }

    def close(self):
        for account in self.accounts.values():
            self.client.recursive_delete(account.user)


def _open(value, uid):
    quiet = logging.getLogger('utils.encryption')
    was, quiet.disabled = quiet.disabled, True  # a string that is not sealed is not an error here
    try:
        return decrypt(value, uid)
    finally:
        quiet.disabled = was


def _without_wording(value):
    if isinstance(value, dict):
        return {key: _without_wording(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_wording(item) for item in value]
    return WORDING.sub(r'\1 <the model\'s words>', value) if isinstance(value, str) else value


def _difference(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return {
            key: _difference(left.get(key), right.get(key))
            for key in sorted(set(left) | set(right))
            if left.get(key) != right.get(key)
        }
    return {'off': left, 'on': right}


def _documents(reference):
    """Every document at any depth under ``reference``: one query per collection directly under it, which also
    returns documents whose parent document does not exist."""
    below = len(reference.path) + 1
    for collection in reference.collections():
        for snapshot in collection.recursive().stream():
            yield snapshot.reference.path[below:], snapshot.reference.parent.id, snapshot


def view(account):
    """Everything stored under the account except the builder's and the summaries' leases, in a form two
    accounts can be compared in: conversation ids become names by start time, the account id is masked, sealed
    fields are opened, and an instant stamped during the run is not a fact about the story."""
    found = [(path, name, snapshot) for path, name, snapshot in _documents(account.user) if name != LEASES]
    derived = {}
    for path, name, snapshot in found:
        if name == 'conversations' and (snapshot.to_dict() or {}).get('v3_derived'):
            derived[snapshot.id] = store.decode_row(account.uid, snapshot)
    order = sorted(derived, key=lambda cid: (derived[cid]['started_at'], derived[cid]['finished_at'], cid))
    taken = Counter()
    for cid in order:
        if cid not in account.names:
            base = f"conversation@{(derived[cid]['started_at'] - account.run).total_seconds():+.0f}s"
            taken[base] = sum(1 for known in account.names.values() if known.split('#')[0] == base)
            account.names[cid] = base if not taken[base] else f'{base}#{taken[base] + 1}'
        account.ids.setdefault(account.names[cid], set()).add(cid)

    run_epoch = account.run.timestamp()
    run_epoch_us = int(run_epoch * 1_000_000)
    account_owner_key = pipeline_ledger.owner_key(account.uid)

    def plain(value, where=''):
        if isinstance(value, datetime):
            return value.isoformat() if value < account.run else OPAQUE
        if isinstance(value, float) and value >= run_epoch:
            return OPAQUE
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and where.endswith('.revision')
            and value >= run_epoch_us
        ):
            return OPAQUE
        if isinstance(value, dict):
            # ``_v3_*`` keys are the decoder's own bookkeeping, not stored fields.
            return {
                plain(key): plain(item, f'{where}.{key}')
                for key, item in value.items()
                if not str(key).startswith('_v3_')
            }
        if isinstance(value, (list, tuple)):
            return [plain(item, f'{where}[{index}]') for index, item in enumerate(value)]
        if isinstance(value, bytes):
            return f'<{len(value)} bytes>'
        if isinstance(value, str):
            if value == account_owner_key:
                return '<account_key>'
            if TOKEN.fullmatch(value):
                # A random version stamp: what two accounts can share is how often it changed here.
                seen = account.stamps.setdefault(where, [])
                if value not in seen:
                    seen.append(value)
                return f'<stamp {seen.index(value) + 1} of this field>'
            if len(value) >= 40 and len(value) % 4 == 0 and SEALED.fullmatch(value):
                opened = _open(value, account.uid)
                if opened != value:
                    try:
                        return plain(json.loads(opened), where)
                    except ValueError:
                        return plain(opened, where)
            for cid, name in account.names.items():
                value = value.replace(cid, name)
            return value.replace(account.uid, '<account>')
        return value

    rows = {}
    recording_facts = []
    for path, name, snapshot in found:
        if name == 'recording_facts':
            recording_facts.append(plain(snapshot.to_dict(), 'recording_facts'))
            continue
        row = derived.get(snapshot.id) if name == 'conversations' else None
        shown = plain(path)
        rows[shown] = plain(row if row is not None else snapshot.to_dict(), shown)
    if recording_facts:
        rows['<recording facts>'] = sorted(recording_facts, key=lambda item: json.dumps(item, sort_keys=True))
    # Within one pass the order follows document ids, which are per account: compared as a set per pass.
    rows['<summaries written>'] = sorted([step, plain(cid), *digests] for step, cid, *digests in account.summaries)
    rows['<created deliveries>'] = sorted([step, plain(cid)] for step, cid in account.deliveries)
    rows['<ids each conversation has had>'] = {name: len(ids) for name, ids in sorted(account.ids.items())}
    return rows


@lru_cache(maxsize=1)
def _production_settings():
    """Every v3 builder setting production's backend-sync service runs with (read once: the file is large)."""
    profile, _ = overlay_from_runtime_env(RUNTIME_ENV, environment='prod', service='backend-sync')
    return {
        name: str(value)
        for name, value in (profile.get('env') or {}).items()
        if name.startswith('CONVERSATIONS_V3') and value != ''
    }


@pytest.fixture
def world(monkeypatch, request):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    for name, value in _production_settings().items():
        monkeypatch.setenv(name, value)
    # Compare the legacy experiment arms through the outline policy kill switch.
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'off')
    # Outline Flex (default on) has its own coverage; these arms compare the Standard outline path.
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'demo-outline-keep-stored')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'us-central1')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    made = World(_client.get_firestore_client(), model=getattr(request, 'param', 'steady'))
    # One account is admitted, as a flag store rule with that account on its allow list would do. Patched
    # rather than configured: the product binds its own resolver when ``utils.rollout_cohorts`` loads.
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda key, uid: key == EXPERIMENT and uid == made.on.uid)
    monkeypatch.setattr(reliability_experiments, '_warmer', None)
    try:
        with made.patches():
            yield made
    finally:
        made.close()


def test_the_flag_admits_one_account_only(world):
    assert reliability_experiments.enabled(EXPERIMENT, world.on.uid)
    assert not reliability_experiments.enabled(EXPERIMENT, world.off.uid)
    assert not reliability_experiments.enabled(EXPERIMENT)


def repeats(account):
    """Outline prompts the account sent to the model more than once."""
    return sorted(prompt for prompt, count in account.asked.items() if count > 1)


A_SPEECH = speech('A', 1, 300) + speech('A', 900, 1490)
FIRST_WORDS = ' '.join(A_SPEECH[0]['text'].split()[:7])  # the fallback outline's title for A's first stretch


async def morning_and_afternoon(world):
    """Recording A holds two stretches with ten minutes of silence between them; recording B is a later stretch
    of its own. Each is outlined, published and summarised. The pass for B loads B only. Returns A's and B's
    lines."""
    a_speech = [dict(segment) for segment in A_SPEECH]
    world.land('A', world.A, a_speech, world.A + timedelta(seconds=1560))
    await world.builder()
    b_speech = speech('B', 1, 295, topic='the budget')
    world.land('B', world.B, b_speech, world.B + timedelta(seconds=360))
    await world.builder()
    return a_speech, b_speech


def late_piece(world, rid, offset, landed):
    """A device sync delivers a piece that follows A's second stretch: the builder loads recording A again."""
    world.land(rid, world.A + timedelta(seconds=offset), speech(rid, 0, 37), landed)


async def test_a_late_piece_reloads_an_unchanged_stretch_and_nothing_stored_differs(world):
    """A's first stretch has not changed when the late piece makes the builder load A again. The baseline
    sends that stretch to the model a second time; the experiment answers it from the stored list."""
    await morning_and_afternoon(world)
    assert world.off.prompts == world.on.prompts and not repeats(world.off)
    assert [row.get('kept') for row in world.on.stored_outlines()] == [True, True, None]
    assert len(world.off.stored_outlines()) == 1  # the pass for B dropped A's two outlines

    late_piece(world, 'F', 1492, world.ago(hours=5))
    await world.builder()

    assert len(repeats(world.off)) == 1 and not repeats(world.on)
    assert len(world.off.prompts) == len(world.on.prompts) + 1
    assert Counter(world.on.prompts) <= Counter(world.off.prompts)  # the experiment asks nothing new
    assert world.off.attempts().count(2) == 1 and world.on.attempts().count(2) == 0
    # A later recording still finds both accounts alike.
    c = world.ago(hours=4)
    world.land('C', c, speech('C', 1, 295, topic='the move'), c + timedelta(seconds=360))
    await world.builder()
    assert len(world.off.summaries) == len(world.on.summaries) >= 5
    assert world.off.deliveries and len(world.off.deliveries) == len(world.on.deliveries)
    assert set(view(world.on)['<ids each conversation has had>'].values()) == {1}


async def test_the_third_visit_is_the_one_place_the_accounts_part(world):
    """A cache key gets two model attempts. On its third visit to A's unchanged first stretch the baseline has
    spent both, plans from the fallback outline (the first seven words as the title) and hands that title to
    the model as the preceding conversation of the next stretch. The experiment still holds the model's
    outline. Conversations, cuts, transcripts, statuses, summaries owed and deliveries stay the same; what the
    model answers to the differently worded prompt may not."""
    await morning_and_afternoon(world)
    late_piece(world, 'F', 1492, world.ago(hours=5))
    await world.builder()
    c = world.ago(hours=4)
    world.land('C', c, speech('C', 1, 295, topic='the move'), c + timedelta(seconds=360))
    await world.builder()
    before = {account.arm: world.titles(account) for account in world.accounts.values()}
    assert before['off'] == before['on']
    assert not any(FIRST_WORDS in line for account in world.accounts.values() for line in account.context)

    world.wording_may_differ = True
    late_piece(world, 'G', 1532, world.ago(hours=3))
    await world.builder()
    d = world.ago(hours=2)
    world.land('D', d, speech('D', 1, 295, topic='the garden'), d + timedelta(seconds=360))
    await world.builder()
    late_piece(world, 'H', 1572, world.ago(hours=1))
    await world.builder()

    assert any(FIRST_WORDS in line for line in world.off.context)
    assert not any(FIRST_WORDS in line for line in world.on.context)
    assert not repeats(world.on) and len(world.on.prompts) < len(world.off.prompts)
    after = {account.arm: world.titles(account) for account in world.accounts.values()}
    for arm in ('off', 'on'):
        # No stand-in title reaches a conversation, and what was on Home before keeps its title and overview.
        assert not any(FIRST_WORDS in str(title) for title, _ in after[arm].values())
        assert {name: after[arm][name] for name in before[arm]} == before[arm]
    # With CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD on, late pieces F/G/H no longer inherit chapter 2's
    # outline title (which starts inside A), so stored titles may even stay identical; any divergence stays
    # strictly outside conversations that were already on Home, while the outline prompts still diverge.
    parted = {name for name in after['on'] if after['on'][name] != after['off'][name]}
    assert set(world.off.context) != set(world.on.context)
    assert parted.isdisjoint(before['on'])


async def test_naming_a_speaker_rearms_a_recording_and_nothing_stored_differs(world):
    """The user names a speaker on a line of A's second stretch. The field write re-arms the whole recording.
    The first stretch's speech and prompt are the same, and the baseline's stored list no longer holds its
    outline: it is sent to the model again."""
    a_speech, _ = await morning_and_afternoon(world)
    world.name_speaker('A', a_speech, 70, 'person-1')
    await world.builder()
    assert len(repeats(world.off)) == 1 and not repeats(world.on)
    assert len(world.off.prompts) == len(world.on.prompts) + 1
    world.name_speaker('A', a_speech, 71, 'person-1')
    await world.builder()
    # The baseline's pass before this one visited A, so its list holds A again: no further repeat.
    assert len(world.off.prompts) == len(world.on.prompts) + 1
    assert Counter(world.on.prompts) <= Counter(world.off.prompts)
    assert world.off.tasks == world.on.tasks > 0


async def test_opening_one_conversation_and_nothing_stored_differs(world):
    """The app opens A's first conversation. The baseline's stored list held B's outline only, so its on-open
    pass sends A's first stretch to the model again and writes the list without B's outline. A late piece near
    B then makes the builder load B again, and B's unchanged speech is sent a second time too."""
    await morning_and_afternoon(world)
    assert await world.opened(world.named(world.A + timedelta(seconds=1))) == 'committed'
    assert len(repeats(world.off)) == 1 and not repeats(world.on)
    assert len(world.off.stored_outlines()) == 1
    assert [row.get('kept') for row in world.on.stored_outlines()] == [True, True, None]

    world.land('BF', world.B + timedelta(seconds=700), speech('BF', 0, 37), world.ago(hours=5))
    await world.builder()
    assert len(repeats(world.off)) == 2 and not repeats(world.on)
    assert len(world.off.prompts) == len(world.on.prompts) + 2
    assert Counter(world.on.prompts) <= Counter(world.off.prompts)


async def test_speech_the_model_cannot_outline_and_nothing_stored_differs(world):
    """A failed outline is never kept: both accounts ask again when the stretch is loaded again, and both end
    on the same fallback once the two attempts are spent."""
    x = world.ago(hours=12)
    world.land('X', x, speech('X', 1, 120, topic=UNANSWERABLE), x + timedelta(seconds=200))
    await world.builder()
    await morning_and_afternoon(world)
    for index, hours in enumerate((5, 4, 3)):
        # Each late piece is a stretch of its own near X, so X is loaded again with its speech unchanged.
        offset = 500 + 400 * index
        world.land(f'X{index}', x + timedelta(seconds=offset), speech(f'X{index}', 0, 37), world.ago(hours=hours))
        await world.builder()
    assert world.off.prompts == world.on.prompts
    assert world.off.attempts() == world.on.attempts() and world.off.attempts().count(2) == 1
    # The fallback title (the first words) is what both accounts show for that speech.
    assert any(str(title).startswith('synthetic line') for title, _ in world.titles(world.on).values())


async def test_an_outline_that_aged_out_of_the_bounds_is_asked_again_and_nothing_stored_differs(world, monkeypatch):
    monkeypatch.setattr(outline_module, 'STORED_OUTLINES', 2)
    await morning_and_afternoon(world)
    c = world.ago(hours=4)
    world.land('C', c, speech('C', 1, 295, topic='the move'), c + timedelta(seconds=360))
    await world.builder()
    assert [row.get('kept') for row in world.on.stored_outlines()] == [True, None]  # B kept, C; A aged out
    late_piece(world, 'F', 1492, world.ago(hours=3))
    await world.builder()
    assert repeats(world.off) == repeats(world.on) and len(repeats(world.on)) == 1


async def test_a_capture_in_progress_and_nothing_stored_differs(world):
    """A recording is being captured now: its conversation is open, untitled by the outline, and loaded by
    every pass. A late piece for the morning arrives meanwhile."""
    await morning_and_afternoon(world)
    live = world.ago(minutes=4)
    world.land('L', live, speech('L', 0, 120, topic='tonight'), world.ago(seconds=90))
    await world.builder()
    late_piece(world, 'F', 1492, world.ago(seconds=80))
    await world.builder()
    world.grow('L', live, speech('L', 0, 180, topic='tonight'), world.ago(seconds=30))
    await world.builder()
    assert len(repeats(world.off)) >= 1 and not repeats(world.on)
    open_rows = [
        row
        for path, row in view(world.on).items()
        if path.startswith('conversations/conversation@') and row.get('status') == 'in_progress'
    ]
    assert len(open_rows) == 1


async def test_the_comparison_sees_a_single_changed_title(world):
    await morning_and_afternoon(world)
    cid = next(cid for cid, name in world.on.names.items() if name == world.named(world.A + timedelta(seconds=1)))
    world.on.conversations.document(cid).update({'structured.title': 'Another title'})
    with pytest.raises(AssertionError, match='the accounts differ'):
        world.compare()


@pytest.mark.parametrize('world', ['drifting'], indirect=True)
async def test_a_model_that_answers_a_repeat_differently(world):
    """A real model does not give the same answer twice. The baseline's repeated call returns other words for
    a stretch that is already published; they are not shown on that conversation, but they are the preceding
    conversation in the next stretch's prompt. The experiment keeps the first answer. Everything but the
    model's words still matches, and in neither account does a conversation's title change once it has one."""
    world.wording_may_differ = True
    shown = {account.arm: {} for account in world.accounts.values()}

    async def step():
        await world.builder()
        for account in world.accounts.values():
            for name, (title, _) in world.titles(account).items():
                assert shown[account.arm].setdefault(name, title) == title, (account.arm, name)

    a_speech = [dict(segment) for segment in A_SPEECH]
    world.land('A', world.A, a_speech, world.A + timedelta(seconds=1560))
    await step()
    for rid, hours, late, offset in (('B', 6, 'F', 1492), ('C', 4, 'G', 1532), ('D', 2, 'H', 1572)):
        started = world.ago(hours=hours)
        world.land(rid, started, speech(rid, 1, 295, topic=f'topic {rid}'), started + timedelta(seconds=360))
        await step()
        late_piece(world, late, offset, world.ago(hours=hours - 1))
        await step()
    world.name_speaker('A', a_speech, 70, 'person-1')
    await step()
    assert len(world.on.prompts) < len(world.off.prompts)
    assert not repeats(world.on)
    # The drifting repeat still sends different Preceding-conversation context on off vs on; with
    # CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD on, chapter 2's title (starting inside A) no longer bleeds
    # onto the late pieces, so any title divergence stays within those pieces (or is eliminated altogether).
    off, on = world.titles(world.off), world.titles(world.on)
    parted = {name for name in on if on[name] != off[name]}
    pieces = {name for name in on if 1490 <= world.seconds_into_a(name) <= 1620}
    assert set(world.off.context) != set(world.on.context)
    assert parted <= pieces
