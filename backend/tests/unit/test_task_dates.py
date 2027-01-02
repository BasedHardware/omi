"""One small question after the notes gives new tasks the date that was said, and nothing else changes."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import fakeredis
import pytest

from database import _client, action_item_versions, action_items_cache
from database.action_item_refresh_policy import protected_donor
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.structured import ActionItem
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils import executors, task_sync
from utils.llm.gateway_client import LLM_GATEWAY_USAGE_FEATURE_HEADER, _gateway_usage_headers
from utils.observability import fallback
from utils.conversations import action_item_refresh as refresh, process_conversation as writer, task_dates
from utils.conversations.processing_trigger import ProcessingTrigger

CASES = json.loads((Path(__file__).parent / 'fixtures/task_dates.json').read_text(encoding='utf-8'))
FLAG = 'SPOKEN_TASK_DATES_ENABLED'
START = datetime.now(timezone.utc).replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=1)
THE_DAY = (START + timedelta(days=2)).replace(hour=9)
ANSWER = {'task': 1, 'words': 'the day after tomorrow', 'day': 'day after tomorrow', 'date': None, 'time': None}
# The notes stamp created_at, then the writer updated_at, then the database the moment of creation.
CLOCKS = {'created_at': START, 'updated_at': START + timedelta(seconds=2)}
CREATED = START + timedelta(seconds=3)
LINES = ('Morning.', 'Did you reach Ana?', "I'll call her the day after tomorrow.", 'Good.', 'My PIN is long.')


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


def segment(number=0, text='', **changes):
    row = dict(id=f's{number}', text=text, start=number * 10.0, end=number * 10.0 + 5, speaker='SPEAKER_1')
    return SimpleNamespace(**{**row, 'is_user': number % 2 == 0, **changes})


def conversation(*rows, **changes):
    rows = rows or tuple(segment(n, text) for n, text in enumerate(LINES))
    return SimpleNamespace(
        **{'id': 'c', 'started_at': START, 'transcript_segments': rows, 'language': 'en', 'is_locked': False, **changes}
    )


def task(task_id='t1', *cited, **changes):
    row = {'id': task_id, 'description': 'Call Ana', 'completed': False, 'due_at': None, 'conversation_id': 'c'}
    return {**row, **CLOCKS, 'provenance': [{'transcript_segment_ids': list(cited or ('s2',))}], **changes}


USER = ('users', 'u')
SOURCE = (*USER, 'conversations', 'c')
MARKER = (*USER, TOMBSTONES, 'c')
ITEMS = (*USER, 'action_items')


class TaskStore(StrictFirestore):
    fail_batch = False

    def get_all(self, references, **kwargs):
        if self.fail_batch and references[0].path[:-1] == ITEMS:
            raise TimeoutError()
        # Delivery rechecks the full conversation with a bounded, non-retrying BatchGet.
        if references and references[0].path == SOURCE and kwargs.get('field_paths') is None:
            assert kwargs['retry'] is FIRESTORE_NO_RETRY
            del kwargs['retry']
        return super().get_all(references, **kwargs)

    def saved(self, *tasks):
        for row in tasks:
            self.rows[(*ITEMS, row['id'])] = dict(row)
        return list(tasks)

    @property
    def tasks(self):
        return {key[-1]: row for key, row in self.rows.items() if key[:-1] == ITEMS}

    def remove(self, key):
        self.rows.pop(key, None)


@pytest.fixture
def no_deleted_conversations(monkeypatch):
    """Replace conftest's always-empty marker lookup with the real reader on the test store."""
    world = TaskStore(
        {
            USER: {'time_zone': 'UTC', 'default_task_integration': 'todoist'},
            (*USER, 'task_integrations', 'todoist'): {'connected': True},
            SOURCE: {'id': 'c'},
        }
    )
    monkeypatch.setattr(_client, '_firestore_client', world)
    return world


@pytest.fixture
def world(no_deleted_conversations, monkeypatch):
    world = no_deleted_conversations
    world.answer, world.asked, world.rules = json.dumps({'due': [ANSWER]}), [], []

    class Model:
        def invoke(self, messages):
            world.rules.append(messages[0][1])
            world.asked.append(messages[-1][1])
            if isinstance(world.answer, Exception):
                raise world.answer
            return SimpleNamespace(content=world.answer() if callable(world.answer) else world.answer)

    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'create_time', CREATED, raising=False)
    monkeypatch.setattr(action_item_versions, '_redis', lambda: redis)
    world.cache_client = Mock(return_value=redis)
    monkeypatch.setattr(action_items_cache, '_redis', world.cache_client)
    monkeypatch.setattr(task_dates, 'get_llm', Mock(return_value=Model()))
    monkeypatch.setattr(task_dates, '_room', threading.BoundedSemaphore(task_dates.ROOM))
    return world


@pytest.mark.parametrize('case', CASES, ids=lambda case: f'{case["words"]} {case["at"]}')
def test_the_words_give_the_date(case):
    zone = ZoneInfo(case['zone'])
    said, ended = (datetime.fromisoformat(case.get(k) or case['at']).replace(tzinfo=zone) for k in ('at', 'until'))
    due = task_dates.due_at(case, [(case['text'], said, ended)], said)
    assert (due and due.astimezone(zone).strftime('%Y-%m-%dT%H:%M')) == case['due']


@pytest.mark.parametrize(
    'text',
    [
        "I'll call her Friday the 20th.",
        "I'll call her Friday, the 20th.",
        "I'll call her Friday next week.",
        "I'll call her Friday, next week.",
        "I'll call her a week from Friday.",
        "I'll call her next Friday.",
        "I'll call her Friday week.",
        "I'll call her on Fridays.",
        "Friday sounds good. I'll call her Friday the 20th.",
    ],
)
def test_a_partial_quote_cannot_choose_the_nearest_friday(text):
    said = datetime(2026, 11, 12, 10, tzinfo=timezone.utc)
    assert task_dates.due_at({'words': 'Friday', 'day': 'friday'}, [(text, said, said)], said) is None


@pytest.mark.parametrize(
    'text,words',
    [
        ('我星期五打給她。', '星期五'),
        ('I have 20 copies ready for the meeting and will call her Friday.', 'Friday'),
        ("The number is 20. I'll call Friday.", 'Friday'),
    ],
)
def test_a_whole_quote_can_still_name_friday(text, words):
    said = datetime(2026, 11, 12, 10, tzinfo=timezone.utc)
    due = task_dates.due_at({'words': words, 'day': 'friday'}, [(text, said, said)], said)
    assert due == datetime(2026, 11, 13, 9, tzinfo=timezone.utc)


def test_dates_use_the_task_route_with_separate_spend_attribution(world):
    headers = []
    answer = world.answer

    def reply():
        headers.append(_gateway_usage_headers(feature='conv_action_items'))
        return answer

    world.answer = reply
    assert task_dates.give('u', conversation(), world.saved(task())) == {'t1': THE_DAY}
    task_dates.get_llm.assert_called_once_with('conv_action_items', request_timeout=15, max_retries=0)
    assert headers[0][LLM_GATEWAY_USAGE_FEATURE_HEADER] == 'spoken_task_dates'


def test_the_question_holds_the_cited_turns_only(world):
    assert task_dates.give('u', conversation(), world.saved(task())) == {'t1': THE_DAY}
    assert world.asked == ["Turns:\n3. Owner: I'll call her the day after tomorrow.\n\nTask 1 (turn 3): Call Ana"]
    assert world.tasks['t1']['due_at'] == THE_DAY and world.tasks['t1']['due_confidence'] == 1.0


def test_the_date_is_the_servers_change_and_the_next_one_is_the_persons(world):
    task_dates.give('u', conversation(), world.saved(task()))
    row = world.tasks['t1']
    assert row['updated_at'] == row['spoken_date_at'] > CREATED and not protected_donor(row, [])
    assert protected_donor({**row, 'updated_at': row['updated_at'] + timedelta(seconds=1)}, [])
    assert protected_donor({**row, 'priority': 'high'}, [])


def test_others_promises_are_named_only_when_the_owners_voice_is_known(world):
    unknown = [segment(n, text, is_user=False) for n, text in enumerate(LINES)]
    for rows in ((), unknown):
        task_dates.give('u', conversation(*rows), world.saved(task()))
    known, unknown = world.rules
    assert known == task_dates.RULES % task_dates.OTHERS and unknown == task_dates.RULES % ''


def test_speaker_labels_come_from_the_whole_conversation():
    rows = [segment(1, speaker_id=71), segment(3, 'Tomorrow.', speaker_id=82, speaker='SPEAKER_82')]
    assert task_dates.question(rows, [(task(), [1])]) == 'Turns:\n2. Speaker B: Tomorrow.\n\nTask 1 (turn 2): Call Ana'


def test_a_long_turn_is_cut(world):
    task_dates.give('u', conversation(segment(2, 'word ' * 2000)), world.saved(task()))
    assert len(world.asked[0]) < task_dates.TURN_CHARS + 100


@pytest.mark.parametrize(
    'row',
    [task(due_at=THE_DAY), task(completed=True), task(provenance=[]), task('t1', 'gone')],
    ids=['has a date', 'done', 'no turn', 'unknown turn'],
)
def test_nothing_to_ask(world, row):
    assert task_dates.give('u', conversation(), world.saved(row)) == {} and world.asked == []


MERGED = {'merge_metadata': {'source_details': [{'started_at': '2026-11-04T15:20:00+00:00'}, {'started_at': None}]}}


@pytest.mark.parametrize(
    'zone,changes',
    [
        (None, {}),
        ('Nowhere/Here', {}),
        ('UTC', {'capture_time_trust': 'untrusted'}),
        ('UTC', {'started_at': None}),
        ('UTC', {'external_data': MERGED}),
    ],
    ids=['no zone', 'bad zone', 'untrusted clock', 'no start', 'merged without a start'],
)
def test_no_question_without_a_real_clock(world, zone, changes):
    world.rows[USER]['time_zone'] = zone
    assert task_dates.give('u', conversation(**changes), world.saved(task())) == {} and world.asked == []


@pytest.mark.parametrize(
    'rows',
    [(segment(2, LINES[2], audio_alignment='unplaced'),), (segment(2, LINES[2]), segment(2, 'No, later.'))],
    ids=['unplaced', 'ID used twice'],
)
def test_no_date_from_a_turn_without_a_moment(world, rows):
    assert task_dates.give('u', conversation(*rows), world.saved(task())) == {}


def test_tomorrow_is_counted_where_the_recording_was_made(world):
    said = datetime(2030, 1, 8, 7, 30, tzinfo=timezone.utc)  # Monday 23:30 in Los Angeles, Tuesday in London
    world.rows[USER]['time_zone'] = 'Europe/London'
    world.answer = json.dumps({'due': [{'task': 1, 'words': 'tomorrow', 'day': 'tomorrow'}]})
    for place, day in (('America/Los_Angeles', 8), ('Nowhere/Here', 9), (None, 9)):
        there = conversation(segment(2, 'I\'ll call her tomorrow.'), started_at=said, capture_timezone=place)
        saved = task_dates.give('u', there, world.saved(task()))
        zone = ZoneInfo('America/Los_Angeles' if day == 8 else 'Europe/London')
        assert saved == {'t1': world.tasks['t1']['due_at']}
        assert world.tasks['t1']['due_at'] == datetime(2030, 1, day, 9, tzinfo=zone)


def test_a_turn_counts_from_its_own_moment(world):
    # recorded_start is where the first words begin, and started_at is what the turns are counted from.
    late = conversation(segment(start=3600.0, end=3605.0), recorded_start=START + timedelta(hours=1))
    assert task_dates.turns(late, 'u')['s0'][1:] == (
        START + timedelta(hours=1),
        START + timedelta(hours=1, seconds=5),
    )


@pytest.mark.parametrize(
    'answer',
    [
        TimeoutError(),
        PermissionError('budget'),
        'I cannot help with that.',
        '{"due": [1]}',
        '{"due": []}',
        json.dumps({'due': [{**ANSWER, 'task': 0}, {**ANSWER, 'task': 2}, {**ANSWER, 'task': None}]}),
        json.dumps({'due': [{**ANSWER, 'words': 'the day after next'}]}),
        json.dumps({'due': [ANSWER, {**ANSWER, 'words': 'tomorrow', 'day': 'tomorrow'}]}),
    ],
    ids=['slow', 'refused', 'no JSON', 'not an entry', 'empty', 'no such task', 'never said', 'two answers'],
)
def test_a_bad_answer_is_no_date(world, answer):
    world.answer = answer
    assert task_dates.give('u', conversation(), world.saved(task())) == {}
    assert len(world.asked) == 1 and world.tasks['t1']['due_at'] is None


def test_words_of_the_turn_before_are_not_this_tasks(world):
    asked = segment(1, 'Move your bike before the day after tomorrow.')
    here = conversation(asked, segment(2, "I'll move it this afternoon."))
    assert task_dates.give('u', here, world.saved(task())) == {} and len(world.asked) == 1


def test_a_weekday_beside_next_week_gives_no_date(world):
    day = (START + timedelta(days=3)).strftime('%A')
    world.answer = json.dumps({'due': [{'task': 1, 'words': f'{day} then', 'day': day}]})
    said = segment(2, f"I'll come {day} then.")
    assert task_dates.give('u', conversation(said), world.saved(task()))
    before = segment(1, 'What about next week?')
    assert task_dates.give('u', conversation(before, said), world.saved(task())) == {}


@pytest.mark.parametrize(
    'meanwhile',
    [
        {'completed': True},
        {'deleted': True},
        {'due_at': THE_DAY + timedelta(days=9)},
        {'updated_at': THE_DAY},
        {'conversation_id': 'other'},
        None,
    ],
    ids=['finished', 'deleted', 'dated', 'edited', 'moved', 'gone'],
)
def test_what_a_person_did_meanwhile_stands(world, meanwhile):
    rows = world.saved(task())

    def answer():
        world.tasks['t1'].update(meanwhile) if meanwhile else world.remove((*ITEMS, 't1'))
        return json.dumps({'due': [ANSWER]})

    world.answer = answer
    assert task_dates.give('u', conversation(), rows) == {}
    assert world.tasks.get('t1', {}).get('due_at') == (meanwhile or {}).get('due_at')


@pytest.mark.parametrize(
    'source', [None, {'deleted': True}, {'sync_merged_into': 'd'}], ids=['gone', 'deleted', 'merged']
)
@pytest.mark.parametrize('when', ['before', 'during'])
def test_a_conversation_that_is_gone_gives_no_date(world, source, when):
    def go():
        if source is None:
            world.remove(SOURCE)
        else:
            world.rows[SOURCE] = source
        return json.dumps({'due': [ANSWER]})

    world.answer = go
    if when == 'before':
        go()
    assert task_dates.give('u', conversation(), world.saved(task())) == {} and world.tasks['t1']['due_at'] is None
    assert len(world.asked) == (when == 'during')


def test_a_task_edited_before_the_question_is_not_asked_about(world):
    edited = task(updated_at=CREATED + timedelta(seconds=1))
    assert task_dates.give('u', conversation(), world.saved(edited)) == {} and world.asked == []


def test_the_switch(world, monkeypatch):
    def answer():
        monkeypatch.setenv(FLAG, 'false')
        return json.dumps({'due': [ANSWER]})

    world.answer = answer
    assert task_dates.give('u', conversation(), world.saved(task())) == {}  # an answer that is already on its way
    assert task_dates.give('u', conversation(), world.saved(task())) == {}
    assert len(world.asked) == 1


@pytest.fixture
def delivery(world, monkeypatch):
    """Both writers deliver into the same reminder and task-app recorders."""
    world.log, world.pool = [], None

    async def export(uid, items):
        if world.pool:
            return await task_sync.auto_sync_action_items_batch(uid, items)
        world.log.append(('export', [(row['id'], row['due_at']) for row in items]))

    def remind(**message):
        world.log.append(('reminder', message['action_item_id'], message['due_at']))

    for module, reminder in ((writer, 'send_action_item_data_message'), (refresh, 'dispatch_action_item_reminder')):
        monkeypatch.setattr(module, reminder, remind)
        monkeypatch.setattr(module, 'auto_sync_action_items_batch', export)
    return world


@pytest.fixture
def written(delivery, monkeypatch):
    """Run deferred work explicitly, except when testing shutdown on the real pools."""
    world = delivery
    world.jobs, world.old, world.rewrite = [], [], None

    def replace(_uid, _cid, data):
        if world.rewrite:
            return world.rewrite
        made = world.saved(*({**row, 'id': f't{n}'} for n, row in enumerate(data, 1)))
        return writer.Rewrite(live=made, created=[] if world.old else [row['id'] for row in made], kept=len(world.old))

    def submit(_executor, job):
        if world.pool:
            return executors.submit_with_context(world.pool, job)
        world.jobs.append(job)

    monkeypatch.setattr(writer.action_item_refresh_db, 'replace', replace)
    for quiet in ('upsert_action_item_vectors_batch', 'emit_product_event'):
        monkeypatch.setattr(writer, quiet, lambda *_a, **_k: None)
    monkeypatch.setattr(writer, 'preserve_refresh_tasks', lambda *_: False)
    monkeypatch.setattr(writer, 'submit_with_context', submit)

    def write(trigger=ProcessingTrigger.CAPTURE_END, **kwargs):
        item = ActionItem(description='Call Ana', source_segment_ids=['s2'], updated_at=CLOCKS['updated_at'])
        source = conversation(structured=SimpleNamespace(action_items=[item]))
        writer._write_action_items('u', source, trigger, **kwargs)

    def run():
        while world.jobs:
            world.jobs.pop(0)()

    world.write, world.run = write, run
    return world


def test_the_question_waits_for_the_tasks_and_the_export_for_the_question(written):
    written.write()
    assert written.tasks['t1']['due_at'] is None and written.asked == []  # saved, and nothing waits for a model
    written.run()
    assert len(written.asked) == 1 and written.tasks['t1']['due_at'] == THE_DAY
    assert written.log == [('export', [('t1', THE_DAY)]), ('reminder', 't1', THE_DAY.isoformat())]


@pytest.mark.parametrize(
    'meanwhile,log',
    [
        ({'due_at': THE_DAY + timedelta(days=9)}, [('export', [('t1', THE_DAY + timedelta(days=9))])]),
        ({'completed': True}, [('export', [])]),
        ({'deleted': True}, [('export', [])]),
        ({'apple_reminder_id': 'a'}, [('export', [])]),
    ],
    ids=['dated', 'finished', 'deleted', 'linked'],
)
def test_the_export_has_what_the_person_did_during_the_question(written, meanwhile, log):
    def answer():
        written.tasks['t1'].update(meanwhile, updated_at=THE_DAY)
        return json.dumps({'due': [ANSWER]})

    written.answer = answer
    written.write()
    written.run()
    assert written.log == log


def test_without_room_the_tasks_are_exported_at_once(written):
    counter = fallback.OMI_FALLBACK_TOTAL.labels(
        component='conversation_notes',
        from_mode='spoken_task_dates',
        to_mode='undated_tasks',
        reason='capacity_full',
        outcome='degraded',
    )
    before = counter._value.get()
    written.write()
    for _ in range(task_dates.ROOM):
        assert task_dates._room.acquire(blocking=False)
    written.run()
    task_dates._room.release()
    assert written.asked == [] and written.log == [('export', [('t1', None)])]
    assert counter._value.get() == before + 1
    written.write()
    written.run()
    assert len(written.asked) == 1


@pytest.mark.parametrize('fail_bump,fail_reload', [(False, True), (True, False), (True, True)])
def test_failures_after_commit_still_export_the_date_once(written, fail_bump, fail_reload):
    written.write()
    if fail_bump:
        written.cache_client.side_effect = RuntimeError
    if fail_reload:
        written.fail_batch = True
        with pytest.raises(TimeoutError):
            written.run()
    else:
        written.run()
    written.cache_client.assert_called_once()
    assert written.tasks['t1']['due_at'] == THE_DAY
    assert written.log == [('export', [('t1', THE_DAY)]), ('reminder', 't1', THE_DAY.isoformat())]


def test_a_shutdown_during_the_question_loses_no_export(written, monkeypatch):
    """The real pools and the real task delivery: once they close, nothing more reaches a task app."""
    pools = [executors.MonitoredThreadPoolExecutor(name, max_workers=2) for name in ('postprocess-test', 'db-test')]
    asking, may_answer, sent = threading.Event(), threading.Event(), []

    def answer():
        asking.set()
        assert may_answer.wait(10)
        return json.dumps({'due': [ANSWER]})

    async def create(**kwargs):
        sent.append(kwargs['due_date'])
        return {'success': True}

    written.answer = answer
    written.pool = pools[0]
    monkeypatch.setattr(task_sync, 'db_executor', pools[1])
    monkeypatch.setattr(task_sync, 'create_task_internal', create)
    written.write()
    assert asking.wait(10)
    threading.Timer(0.2, may_answer.set).start()
    task_dates.drain()  # before the worker pools close
    for pool in pools:
        pool.shutdown(wait=False, cancel_futures=True)
    assert sent == [THE_DAY]
    assert not task_dates._room.acquire(blocking=False)  # and nothing more is asked


@pytest.mark.parametrize('server', ['main.py', 'pusher/main.py'])
def test_both_servers_wait_for_the_questions_before_they_close(server):
    source = (Path(__file__).parents[2] / server).read_text(encoding='utf-8')
    stop = source[source.index('async def shutdown_event') :]
    if server == 'main.py':
        assert stop.index('stop_metrics_sidecar_server()') < stop.index('task_dates.drain')
    else:
        assert 0 < stop.index('task_dates.drain') < stop.index('drain_background_tasks(')


def test_a_failed_question_still_exports(written):
    written.answer = TimeoutError()
    written.write()
    written.run()
    assert written.log == [('export', [('t1', None)])]


@pytest.mark.parametrize('trigger', [ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.MERGE])
def test_tasks_that_are_written_again_are_not_asked_about(written, trigger):
    written.write(trigger)
    written.run()
    assert written.asked == [] and written.tasks['t1']['due_at'] is None
    assert written.log == [('export', [('t1', None)])]


@pytest.mark.parametrize('had_tasks,asks', [(False, 1), (True, 0)])
def test_recovery_asks_only_on_the_first_write(written, had_tasks, asks):
    trigger = ProcessingTrigger.SERVER_RECOVERY
    written.old = [{**task('old'), 'description': 'Buy bread'}] if had_tasks else []
    written.write(trigger)
    written.run()
    assert len(written.asked) == asks and written.log[0] == ('export', [('t1', THE_DAY if asks else None)])


def test_nothing_leaves_when_the_conversation_is_deleted_during_the_question(written):
    def answer():
        written.rows[MARKER] = {}
        return json.dumps({'due': [ANSWER]})

    written.answer = answer
    written.write()
    written.run()
    assert len(written.asked) == 1 and written.log == []


def test_a_mixed_retry_exports_both_without_asking(written):
    live = written.saved(task('old', description='Pay rent'), task())
    written.rewrite = writer.Rewrite(live=live, created=['t1'])
    written.write(ProcessingTrigger.SERVER_RECOVERY)
    written.run()
    assert written.asked == [] and written.log == [('export', [('old', None), ('t1', None)])]


def test_a_retry_does_not_pay_twice(written, monkeypatch):
    written.answer = '{"due": []}'  # Still undated at retry, yet it was already asked about.
    written.write()
    written.old = [{**written.tasks['t1'], 'conversation_id': 'c'}]
    written.write()
    written.run()
    assert len(written.asked) == 1

    committed = iter(
        [writer.Rewrite(live=[task()], created=['t1']), writer.Rewrite()]
    )  # the finalizer's transaction creates the tasks for the first attempt only
    monkeypatch.setattr(writer.finalization_tasks, 'commit_capture', lambda *_: next(committed))
    written.saved(task())
    for _ in range(2):
        written.write(finalization_job_id='job')
        written.run()
    assert len(written.asked) == 2


def test_a_task_that_a_later_sync_adds_is_asked_about_before_it_is_delivered(delivery):
    rows = delivery.saved({**task(), 'status': 'active'})
    refresh._deliver('u', 'c', rows, START, conversation=conversation())
    assert delivery.log == [('reminder', 't1', THE_DAY.isoformat()), ('export', [('t1', THE_DAY)])]


def test_a_later_sync_delivers_the_tasks_as_they_stand_after_the_question(delivery):
    soon = THE_DAY + timedelta(days=1)

    def answer():
        delivery.tasks['t1'].update(completed=True, updated_at=THE_DAY)
        delivery.tasks['t2'].update(completed=True, updated_at=THE_DAY)
        return json.dumps({'due': [ANSWER]})

    delivery.answer = answer
    rows = delivery.saved(task(), task('t2', due_at=soon), task('t3', due_at=soon))
    refresh._deliver('u', 'c', rows, START, conversation=conversation())
    assert delivery.log == [('reminder', 't3', soon.isoformat()), ('export', [('t3', soon)])]

    def delete():
        delivery.rows[MARKER] = {}
        return json.dumps({'due': []})

    delivery.log.clear()
    delivery.answer = delete
    rows = delivery.saved(task('t4'), task('t5', due_at=soon))
    refresh._deliver('u', 'c', rows, START, conversation=conversation())
    assert delivery.log == [] and len(delivery.asked) == 2


@pytest.mark.parametrize('before', [True, False])
def test_a_deletion_marker_prevents_the_question_or_its_save(world, before):
    def delete():
        world.rows[MARKER] = {}
        return json.dumps({'due': [ANSWER]})

    if before:
        delete()
    world.answer = delete
    assert not task_dates.give('u', conversation(), world.saved(task()))
    assert len(world.asked) == (0 if before else 1)
    assert world.tasks['t1']['due_at'] is None


def test_earlier_account_generation_is_never_asked_about(world):
    assert not task_dates.give('u', conversation(), world.saved(task(account_generation=7)))
    assert not world.asked


def test_deletion_while_queued_prevents_the_first_question(written):
    written.write()
    written.rows[MARKER] = {}
    written.run()
    assert not written.asked and not written.log


@pytest.mark.parametrize('when', ['before', 'during', 'merged'])
def test_withdrawal_prevents_spoken_dates_and_delivery(delivery, when):
    def withdraw():
        delivery.rows[SOURCE]['v3_text_erased'] = True
        return json.dumps({'due': [ANSWER]})

    if when == 'during':
        delivery.answer = withdraw
    else:
        withdraw()
    rows = delivery.saved(task())
    refresh._deliver('u', 'c', rows, START, conversation(), ask_dates=when != 'merged')
    assert len(delivery.asked) == int(when == 'during')
    assert not delivery.log
