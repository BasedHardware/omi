"""Pipeline lab: the Cloud Tasks queue model, split-stage tasks in the driver, and the scenario format that
scripts them (queues, switches, model failures, faults, queue and memory checks). Pure, no stack."""

import asyncio
import copy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest
from google.api_core.exceptions import NotFound

from testing.pipeline_lab import determinism
from testing.pipeline_lab.llm_proxy.fake_upstream import FakeUpstream
from testing.pipeline_lab.scenario import metrics as metric_registry
from testing.pipeline_lab.scenario.checks import conversation_row, evaluate, notes_digest
from testing.pipeline_lab.scenario.ops import memory_input_digests
from testing.pipeline_lab.scenario.run import queue_models
from testing.pipeline_lab.scenario.spec import ScenarioError, parse_scenario, plan_events
from testing.pipeline_lab.scenario.standins import stand_in_notes
from testing.pipeline_lab.v3 import compare_metrics
from testing.pipeline_lab.v3.driver import V3Driver, staged
from testing.pipeline_lab.v3.tasks import MEMORY_PATH, RECONCILE_PATH, LoopbackTasks, QueueModel

T0 = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc)
URL = 'http://lab.invalid'


class Clock:
    def __init__(self, start):
        self._now = start

    def set(self, instant):
        self._now = instant

    def now(self):
        return self._now


def at(seconds):
    return (T0 + timedelta(seconds=seconds)).timestamp()


def queue(**models):
    clock = Clock(T0)
    names = {name.replace('_', '-'): model for name, model in models.items()}
    return LoopbackTasks(clock.now, queues=names, default=QueueModel()), clock


def take(tasks, clock):
    """Run the loop's own step: move the clock to the next start and take that task."""
    due = tasks.next_due()
    if due is None:
        return None
    clock.set(max(clock.now(), datetime.fromtimestamp(due, timezone.utc)))
    return tasks.pop_due(clock.now().timestamp())


def offset(clock):
    return (clock.now() - T0).total_seconds()


# ---- the queue model ------------------------------------------------------------------------------


def test_an_unmodelled_queue_behaves_as_it_always_did():
    clock = Clock(T0)
    tasks = LoopbackTasks(clock.now)
    assert tasks.enqueue('q', URL + RECONCILE_PATH, 'a', {'uid': 'u'}) is True
    assert tasks.enqueue('q', URL + RECONCILE_PATH, 'a', {'uid': 'u'}) is False
    assert tasks.enqueue('q', URL + RECONCILE_PATH, 'b', {'uid': 'u'}) is True
    first = take(tasks, clock)
    assert tasks.done(first, held=600, retry=True) == 'dropped'  # no retries, and no slot to hold
    assert offset(clock) == 0 and take(tasks, clock).name == 'b'
    assert tasks.stats() == {'q': {'created': 2, 'dropped': 1, 'duplicates': 1}}


def test_slots_make_tasks_wait_for_the_one_before():
    tasks, clock = queue(q=QueueModel(slots=1))
    for name in 'abc':
        tasks.enqueue('q', URL + RECONCILE_PATH, name, {'uid': 'u'})
    starts = []
    while (task := take(tasks, clock)) is not None:
        starts.append((task.name, offset(clock)))
        tasks.done(task, held=10)
    assert starts == [('a', 0), ('b', 10), ('c', 20)]


def test_two_slots_run_two_at_once_and_other_queues_do_not_wait():
    tasks, clock = queue(q=QueueModel(slots=2))
    for name in 'abc':
        tasks.enqueue('q', URL + RECONCILE_PATH, name, {'uid': 'u'})
    tasks.enqueue('free', URL + RECONCILE_PATH, 'x', {'uid': 'u'})
    starts = {}
    while (task := take(tasks, clock)) is not None:
        starts[task.name] = offset(clock)
        tasks.done(task, held=10)
    assert starts == {'a': 0, 'b': 0, 'x': 0, 'c': 10}


def test_filler_holds_a_slot_and_is_not_product_work():
    tasks, clock = queue(q=QueueModel(slots=1))
    tasks.fill('q', at(0), 2, 100)
    tasks.enqueue('q', URL + RECONCILE_PATH, 'mine', {'uid': 'u'}, schedule_at=int(at(50)))
    assert tasks.pending() == 1
    order = []
    while (task := take(tasks, clock)) is not None:
        order.append((task.name, offset(clock)))
        assert tasks.done(task, held=task.filler or 0) == ('filler' if task.filler else 'ran')
    assert order == [('filler-0', 0), ('filler-1', 100), ('mine', 200)]
    assert tasks.stats()['q'] == {'created': 1, 'filler': 2, 'ran': 1}


def test_a_failed_task_is_delivered_again_after_the_queue_backoff_until_its_attempts_run_out():
    tasks, clock = queue(q=QueueModel(min_backoff=30, max_backoff=100, max_attempts=4))
    tasks.enqueue('q', URL + MEMORY_PATH, 'a', {'uid': 'u', 'cid': 'c'})
    seen = []
    while (task := take(tasks, clock)) is not None:
        seen.append((task.attempt, offset(clock)))
        fate = tasks.done(task, held=1, retry=True)
    assert seen == [(0, 0), (1, 31), (2, 92), (3, 193)]  # 30, 60, then the 100 s cap, each after 1 s of work
    assert fate == 'dropped'
    assert tasks.stats()['q'] == {'created': 1, 'dropped': 1, 'retries': 3}


def test_a_missing_queue_refuses_the_task_as_cloud_tasks_does():
    tasks, _ = queue(gone=QueueModel(missing=True))
    with pytest.raises(NotFound):
        tasks.enqueue('gone', URL + RECONCILE_PATH, 'a', {'uid': 'u'})
    assert tasks.pending() == 0 and tasks.stats() == {'gone': {'refused': 1}}


def test_a_queue_that_loses_tasks_accepts_them_keeps_their_names_and_never_delivers_them():
    tasks, clock = queue(q=QueueModel(lose=1))
    assert tasks.enqueue('q', URL + MEMORY_PATH, 'a', {'uid': 'u', 'cid': 'c'}) is True  # the create succeeded
    assert tasks.pending() == 0 and take(tasks, clock) is None
    assert tasks.enqueue('q', URL + MEMORY_PATH, 'a', {'uid': 'u', 'cid': 'c'}) is False  # the name stays taken
    assert tasks.enqueue('q', URL + MEMORY_PATH, 'b', {'uid': 'u', 'cid': 'c'}) is True  # only the first is lost
    assert take(tasks, clock).name == 'b'
    assert tasks.stats()['q'] == {'created': 2, 'duplicates': 1, 'lost': 1}


# ---- the driver -----------------------------------------------------------------------------------


class StageOps:
    def __init__(self, answers=None):
        self.calls = []
        self.answers = list(answers or [])
        self.model_calls = 0

    async def reconcile(self, uid):
        self.calls.append('reconcile')
        return 'committed'

    async def stage_task(self, uid, task):
        self.calls.append((task.path, task.payload.get('stage') or task.payload.get('lane'), task.attempt))
        self.model_calls += 2
        answer = self.answers.pop(0) if self.answers else {'outcome': 'done'}
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    async def sweep(self):
        return 0

    def pending(self, uid):
        return False

    async def settle(self):
        return {'left': 0}


def drive(tasks, clock, ops, **kwargs):
    driver = V3Driver(uid='u', ops=ops, tasks=tasks, clock=clock, horizon=T0 + timedelta(hours=2), **kwargs)
    return asyncio.run(driver.run([]))


def test_staged_payloads_are_recognised():
    tasks, clock = queue()
    for name, path, payload in (
        ('plain', RECONCILE_PATH, {'uid': 'u'}),
        ('native', RECONCILE_PATH, {'uid': 'u', 'trigger': 'native_manual_ready'}),
        ('summary', RECONCILE_PATH, {'uid': 'u', 'stage': 'summary', 'cid': 'c'}),
        ('user', RECONCILE_PATH, {'uid': 'u', 'lane': 'user'}),
        ('memory', MEMORY_PATH, {'uid': 'u', 'cid': 'c'}),
    ):
        tasks.enqueue('q', URL + path, name, payload)
    kinds = {}
    while (task := take(tasks, clock)) is not None:
        kinds[task.name] = staged(task)
    assert kinds == {'plain': False, 'native': False, 'summary': True, 'user': True, 'memory': True}


def test_the_driver_runs_stage_tasks_through_their_own_handler():
    tasks, clock = queue()
    ops = StageOps()
    tasks.enqueue('conversations-v3', URL + RECONCILE_PATH, 'wake', {'uid': 'u'})
    tasks.enqueue('conversations-v3-summary', URL + RECONCILE_PATH, 's', {'uid': 'u', 'stage': 'summary', 'cid': 'c'})
    tasks.enqueue('conversations-v3-user', URL + RECONCILE_PATH, 'e', {'uid': 'u', 'lane': 'user'})
    tasks.enqueue('conversations-v3-memory', URL + MEMORY_PATH, 'm', {'uid': 'u', 'cid': 'c'})
    report = drive(tasks, clock, ops)
    assert ops.calls == [
        'reconcile',
        (RECONCILE_PATH, 'summary', 0),
        (RECONCILE_PATH, 'user', 0),
        (MEMORY_PATH, None, 0),
    ]
    assert [(e.outcome, e.detail.get('queue')) for e in report.events] == [
        ('committed', None),
        ('done', 'conversations-v3-summary'),
        ('done', 'conversations-v3-user'),
        ('done', 'conversations-v3-memory'),
    ]


def test_a_retry_answer_or_a_failure_is_delivered_again_and_is_not_a_failed_run():
    tasks, clock = queue()
    ops = StageOps([{'outcome': 'retry', 'retry': True, 'status': 503}, RuntimeError('boom')])
    tasks.enqueue('conversations-v3-memory', URL + MEMORY_PATH, 'm', {'uid': 'u', 'cid': 'c'})
    report = drive(tasks, clock, ops)
    assert [call[2] for call in ops.calls] == [0, 1, 2]
    assert [e.outcome for e in report.events] == ['retry', 'retry', 'done']
    assert report.events[1].detail['failed'] == 'RuntimeError' and report.events[1].error is None
    assert report.summary()['failed'] == 0
    assert offset(clock) == 30 + 60  # the queue's backoff between deliveries


def test_a_task_that_runs_out_of_deliveries_fails_the_run():
    tasks, clock = queue(conversations_v3_memory=QueueModel(max_attempts=2, min_backoff=5))
    ops = StageOps([{'outcome': 'retry', 'retry': True}] * 2)
    tasks.enqueue('conversations-v3-memory', URL + MEMORY_PATH, 'm', {'uid': 'u', 'cid': 'c'})
    report = drive(tasks, clock, ops)
    assert [e.outcome for e in report.events] == ['retry', 'error']
    assert report.events[-1].error == 'RetriesExhausted'


def test_a_task_holds_its_slot_for_its_own_and_its_model_calls_cost():
    tasks, clock = queue(conversations_v3_summary=QueueModel(slots=1))
    ops = StageOps()
    for name in 'ab':
        payload = {'uid': 'u', 'stage': 'summary', 'cid': name}
        tasks.enqueue('conversations-v3-summary', URL + RECONCILE_PATH, name, payload)
    report = drive(tasks, clock, ops, task_seconds=1, model_call_seconds=8, model_calls=lambda: ops.model_calls)
    starts = [(datetime.fromisoformat(e.at) - T0).total_seconds() for e in report.events]
    assert starts == [0, 1 + 2 * 8]


def test_ops_without_a_stage_handler_leave_stage_tasks_unsupported():
    class Plain(StageOps):
        stage_task = None

    tasks, clock = queue()
    tasks.enqueue('conversations-v3-memory', URL + MEMORY_PATH, 'm', {'uid': 'u', 'cid': 'c'})
    report = drive(tasks, clock, Plain())
    assert report.events[0].outcome == 'unsupported' and 'not run by the v3 replay' in report.warnings[0]


# ---- the scenario format --------------------------------------------------------------------------

BASE = {
    'name': 'tiny',
    'origins': [{'id': 'O'}],
    'recordings': [{'id': 'A', 'origin': 'O', 'audio': [0, 20], 'speech': [{'fill': [0, 20], 'every': 4, 'words': 5}]}],
    'expect': [{'conversation_of': 'A', 'memory_runs': 1, 'memory_final': True, 'summary_owed': False}],
}


def scenario(**changes):
    raw = copy.deepcopy(BASE)
    raw.update(changes)
    return parse_scenario(raw)


def test_a_scenario_without_a_queues_block_keeps_the_unmodelled_queue():
    plain = scenario()
    assert plain.queues is None and queue_models(plain) == {}
    assert plain.switches == () and plain.llm_failures == () and plain.memory_faults == 0


def test_the_queues_block_becomes_the_queue_model():
    parsed = scenario(
        queues={
            'cost': {'task': 1, 'llm_call': 8},
            'limits': {
                'conversations-v3-summary': {'slots': 2, 'min_backoff': 5, 'max_attempts': 3},
                'conversations-v3-user': {'lose': 1},
            },
            'missing': ['conversations-v3-memory'],
            'filler': [{'queue': 'conversations-v3', 'at': 60, 'tasks': 4, 'seconds': 300}],
        }
    )
    assert (parsed.queues.task_seconds, parsed.queues.llm_call_seconds) == (1, 8)
    models = queue_models(parsed)
    assert models['default'] == QueueModel()
    assert models['queues']['conversations-v3-summary'] == QueueModel(slots=2, min_backoff=5, max_attempts=3)
    assert models['queues']['conversations-v3-memory'].missing is True
    assert models['queues']['conversations-v3-user'] == QueueModel(lose=1)
    assert [(f.queue, f.at, f.tasks, f.seconds) for f in parsed.queues.filler] == [('conversations-v3', 60, 4, 300)]
    assert queue_models(scenario(queues={})) == {'queues': {}, 'default': QueueModel()}


@pytest.mark.parametrize(
    'block',
    [
        {'limits': {'Bad Name': {'slots': 1}}},
        {'limits': {'q': {'slots': 0}}},
        {'limits': {'q': {'lose': 0}}},
        {'limits': {'q': {'speed': 1}}},
        {'limits': {'q': {'slots': 1}}, 'missing': ['q']},
        {'filler': [{'queue': 'q', 'at': 0, 'tasks': 0, 'seconds': 10}]},
        {'filler': [{'queue': 'q', 'at': 0, 'tasks': 1, 'seconds': 0}]},
        {'missing': ['q'], 'filler': [{'queue': 'q', 'at': 0, 'tasks': 1, 'seconds': 10}]},
        {'cost': {'task': -1}},
        {'unknown': 1},
    ],
)
def test_a_malformed_queues_block_is_refused(block):
    with pytest.raises(ScenarioError):
        scenario(queues=block)


def test_switches_become_env_events_first_at_their_instant():
    parsed = scenario(
        switches=[{'at': 0, 'env': {'OMI_RELIABILITY_EXPERIMENTS': ''}}],
        expect=[{'at': 0, 'conversation_of': 'A', 'visible': True}],
    )
    kinds = [event.kind for event in plan_events(parsed) if event.instant == parsed.t0]
    assert kinds == ['env', 'capture_start', 'checkpoint']
    for bad in ({'at': 0}, {'at': 0, 'env': {}}, {'at': 0, 'env': {'A': 1}}, {'at': 0, 'env': {'A': 'b'}, 'x': 1}):
        with pytest.raises(ScenarioError):
            scenario(switches=[bad])


def test_model_failures_and_faults_are_parsed_and_checked():
    parsed = scenario(llm={'fail': [{'model': 'conversation-v3-summary', 'times': 2}]}, faults={'memory_extraction': 1})
    assert [(f.model, f.times, f.status) for f in parsed.llm_failures] == [('conversation-v3-summary', 2, 503)]
    assert parsed.memory_faults == 1
    for bad in (
        {'fail': [{'model': ''}]},
        {'fail': [{'model': 'm', 'times': 0}]},
        {'fail': [{'model': 'm', 'status': 200}]},
    ):
        with pytest.raises(ScenarioError):
            scenario(llm=bad)
    with pytest.raises(ScenarioError):
        scenario(faults={'summary': 1})


def test_a_queue_check_reads_the_loopback_counts():
    parsed = scenario(
        expect=[
            {'queue': 'conversations-v3-summary', 'created': 1, 'ran': 1, 'retries': 0},
            {'queue': 'conversations-v3-user', 'created': 0},
        ]
    )
    facts = {'queues': {'conversations-v3-summary': {'created': 1, 'ran': 1}}}
    assert [evaluate(check, [], None, facts).ok for check in parsed.checks] == [True, True]
    facts['queues']['conversations-v3-summary']['retries'] = 2
    result = evaluate(parsed.checks[0], [], None, facts)
    assert not result.ok and 'retries=2 (want 0)' in result.detail
    for bad in (
        {'queue': 'Bad Queue', 'ran': 1},
        {'queue': 'q'},
        {'queue': 'q', 'ran': -1},
        {'queue': 'q', 'visible': True},
    ):
        with pytest.raises(ScenarioError):
            scenario(expect=[bad])


def test_conversation_rows_say_whether_the_summary_is_owed_and_digest_the_notes():
    row = {'id': 'abcdef0123', 'v3_recording_ids': ['scn-a'], 'structured': {'title': 'T', 'overview': 'O'}}
    owed = conversation_row({**row, 'v3_process_pending': True}, lambda doc: 'A', 5)
    done = conversation_row(row, lambda doc: 'A', 5)
    assert (owed['summary_owed'], done['summary_owed']) == (True, False)
    assert done['notes_digest'] == notes_digest(row) and len(done['notes_digest']) == 12
    assert notes_digest({'structured': {'title': 'T', 'overview': 'other'}}) != done['notes_digest']
    assert notes_digest({'structured': {}}) == '' and 'T' not in json.dumps(done)
    parsed = scenario()
    snapshot = [{**done, 'recordings': ['A'], 'memory_runs': 1, 'memory_final': True}]
    assert evaluate(parsed.checks[0], snapshot, None).ok
    snapshot[0]['memory_runs'] = 2
    assert not evaluate(parsed.checks[0], snapshot, None).ok


def test_stand_in_notes_name_filler_faults_and_scripted_model_failures():
    notes = stand_in_notes(
        {
            'stand_ins': {'memory_fault': 1},
            'queues': {'conversations-v3': {'filler': 3, 'ran': 2}, 'conversations-v3-memory': {'lost': 1}},
            'llm_failures': [{'model': 'm', 'status': 503, 'served': 2, 'left': 0}],
        }
    )
    assert {(row['name'], row['count']) for row in notes if row['count']} == {
        ('memory_fault', 1),
        ('queue_filler', 3),
        ('queue_lost_tasks', 1),
        ('model_failures', 2),
    }
    assert all(row['text'] for row in notes)
    assert [row['name'] for row in stand_in_notes({'stand_ins': {}})] == ['outline_model']


# ---- repeat comparison ----------------------------------------------------------------------------


def test_repeats_compare_equal_when_only_a_random_conversation_id_differs(tmp_path):
    """A user-ended conversation has a random id; a stage task's name carries its hash."""
    owner = 'a' * 32

    def run(name, conversation, content, other):
        folder = tmp_path / name
        folder.mkdir()
        rows = [
            {'event': 'enqueue', 'name': f'conversations-v3-{owner}-29000000', 'queue': 'conversations-v3'},
            {'event': 'enqueue', 'name': f'conversations-v3-summary-{owner}-{conversation}-1-0-0-493000'},
            {'event': 'enqueue', 'name': f'conversations-v3-memory-{owner}-{conversation}-{content}-0-493000'},
            {'event': 'enqueue', 'name': f'conversations-v3-memory-{owner}-{other}-{content}-0-493000'},
        ]
        (folder / 'v3_tasks.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return folder

    tasks_only = [determinism.Artifact('v3_tasks.jsonl')]
    first = run('one', '1' * 16, '2' * 16, '3' * 16)
    same = run('two', 'c' * 16, 'd' * 16, 'e' * 16)
    assert determinism.compare_runs(first, same, tasks_only).same
    # The same conversation where the first run had two is a real difference, not a renamed id.
    different = run('three', 'c' * 16, 'd' * 16, 'c' * 16)
    assert not determinism.compare_runs(first, different, tasks_only).same
    # A builder wake's name is not a stage task: its digits are compared as they are.
    changed = run('four', '1' * 16, '2' * 16, '3' * 16)
    text = (changed / 'v3_tasks.jsonl').read_text().replace('29000000', '29000001')
    (changed / 'v3_tasks.jsonl').write_text(text)
    assert not determinism.compare_runs(first, changed, tasks_only).same


# ---- the fake gateway -----------------------------------------------------------------------------


def post(url, model):
    body = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': 'hello there'}]}).encode()
    request = urllib.request.Request(url + '/v1/chat/completions', body, {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def test_the_fake_gateway_fails_scripted_requests_then_answers():
    upstream = FakeUpstream(failures=[{'model': 'summary', 'times': 2, 'status': 503}]).start()
    try:
        statuses = [
            post(upstream.url, model) for model in ('lane-summary', 'lane-outline', 'lane-summary', 'lane-summary')
        ]
        assert statuses == [503, 200, 503, 200]
        assert [row['model'] for row in upstream.requests] == [
            'lane-summary',
            'lane-outline',
            'lane-summary',
            'lane-summary',
        ]
        assert upstream.failures_served() == [{'model': 'summary', 'status': 503, 'served': 2, 'left': 0}]
    finally:
        upstream.stop()


# ---- the compare metric ---------------------------------------------------------------------------


def test_the_stages_metric_reports_what_each_scenario_ended_with(tmp_path):
    rows = [
        {
            'recordings': ['A'],
            'titled': True,
            'has_notes': True,
            'notes_digest': 'aaa',
            'memory_runs': 1,
            'memory_final': True,
            'memory_input': {'segments': 's1', 'fields': 'f1', 'participants': 'p1'},
        },
        {'recordings': ['B'], 'titled': True, 'has_notes': False, 'summary_owed': True, 'notes_digest': 'bbb'},
        {'recordings': ['C'], 'deleted': True, 'memory_runs': 4},
    ]
    queues = {
        'conversations-v3': {'ran': 5},
        'conversations-v3-summary': {'ran': 1},
        'conversations-v3-memory': {'refused': 2},
    }
    (tmp_path / 'verdict.json').write_text(json.dumps({'scenarios': [{'name': 's'}]}))
    (tmp_path / 's').mkdir()
    (tmp_path / 's' / 'result.json').write_text(json.dumps({'conversations': rows, 'queues': queues}))
    assert 'stages' in metric_registry.registered()
    out = compare_metrics.stage_metrics(tmp_path)
    notes = out.pop('s.notes')
    given = {part: out.pop(f's.memory_input_{part}') for part in ('segments', 'fields', 'participants')}
    assert all(len(digest) == 16 for digest in given.values())
    assert out == {
        's.conversations': 2,
        's.titled': 2,
        's.with_notes': 1,
        's.summary_owed': 1,
        's.memory_runs': 1,
        's.memory_final': 1,
        's.stage_tasks': 1,
        's.refused': 2,
    }
    rows[1]['notes_digest'] = 'changed'
    rows[0]['memory_input']['segments'] = 'another transcript'
    (tmp_path / 's' / 'result.json').write_text(json.dumps({'conversations': rows, 'queues': queues}))
    again = compare_metrics.stage_metrics(tmp_path)
    assert again['s.notes'] != notes and len(notes) == 16
    assert again['s.memory_input_segments'] != given['segments']
    assert again['s.memory_input_fields'] == given['fields']


def test_memory_input_digests_ignore_ids_stamps_and_the_pass_state_only():
    def conversation(**changes):
        data = {
            'id': 'random-1',
            'source': 'omi',
            'tile_state': 'writing',
            'v3_process_pending': True,
            'structured': {'title': 'T', 'participants': [{'name': 'A'}]},
            'transcript_segments': [{'id': 'seg-1', 'text': 'hello there', 'is_user': True, 'person_id': None}],
            **changes,
        }
        return SimpleNamespace(model_dump=lambda mode: copy.deepcopy(data))

    base = memory_input_digests(conversation())
    # The same conversation read after the settle, under another id: the same input.
    settled = conversation(id='random-2', tile_state='done', v3_process_pending=False, updated_at='later')
    assert memory_input_digests(settled) == base
    assert memory_input_digests(conversation(source='phone'))['fields'] != base['fields']
    retitled = memory_input_digests(conversation(structured={'title': 'Other', 'participants': [{'name': 'A'}]}))
    assert retitled['fields'] != base['fields'] and retitled['participants'] == base['participants']
    other_people = memory_input_digests(conversation(structured={'title': 'T', 'participants': []}))
    assert other_people['participants'] != base['participants'] and other_people['fields'] == base['fields']
    reattributed = [{'id': 'seg-9', 'text': 'hello there', 'is_user': False, 'person_id': 'p'}]
    changed = memory_input_digests(conversation(transcript_segments=reattributed))
    assert changed['segments'] != base['segments'] and changed['fields'] == base['fields']
