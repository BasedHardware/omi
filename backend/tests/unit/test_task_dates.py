"""One small question after the notes gives new tasks the date that was said, and nothing else changes."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from database.action_item_refresh_policy import protected_donor
from models.structured import ActionItem
from utils import executors, task_sync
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


@pytest.fixture
def world(monkeypatch):
    """The model's answer, what it was asked, and the saved rows it may date."""
    world = SimpleNamespace(answer=json.dumps({'due': [ANSWER]}), asked=[], rules=[], rows={}, source={}, zone='UTC')

    class Model:
        def invoke(self, messages):
            world.rules.append(messages[0][1])
            world.asked.append(messages[-1][1])
            if isinstance(world.answer, Exception):
                raise world.answer
            return SimpleNamespace(content=world.answer() if callable(world.answer) else world.answer)

    def stage(_operation, task_id, patch):
        world.rows[task_id].update(patch)

    def snapshot(row):
        return SimpleNamespace(exists=row is not None, to_dict=lambda: row and dict(row), create_time=CREATED)

    items = SimpleNamespace(
        read_control=lambda: {}, read_snapshot=lambda task_id: snapshot(world.rows.get(task_id)), stage_write=stage
    )
    source = SimpleNamespace(get=lambda _fields, transaction: snapshot(world.source))
    path = SimpleNamespace(collection=lambda _name: path, document=lambda name: source if name == 'c' else path)
    tx = SimpleNamespace(action_items=items, transaction=None)
    store = SimpleNamespace(run=lambda write: write(tx), client=path)
    monkeypatch.setattr(task_dates, 'conversation_tombstoned', lambda *_: False)
    monkeypatch.setattr(task_dates, 'get_llm', lambda *_a, **_k: Model())
    monkeypatch.setattr(task_dates, 'FirestoreSpaceStore', lambda _uid: store)
    monkeypatch.setattr(task_dates, 'bump_action_items_list_version', lambda _uid: None)
    monkeypatch.setattr(task_dates, '_room', threading.BoundedSemaphore(task_dates.ROOM))
    monkeypatch.setattr(task_dates.notification_db, 'get_user_time_zone', lambda _uid: world.zone)
    monkeypatch.setattr(
        task_dates.action_items_db,
        'get_action_items_by_ids',
        lambda _uid, ids: [dict(world.rows[i]) for i in ids if i in world.rows and not world.rows[i].get('deleted')],
    )

    def saved(*tasks):
        world.rows.update({row['id']: dict(row) for row in tasks})
        return list(tasks)

    world.saved = saved
    return world


@pytest.mark.parametrize('case', CASES, ids=lambda case: f'{case["words"]} {case["at"]}')
def test_the_words_give_the_date(case):
    zone = ZoneInfo(case['zone'])
    said, ended = (datetime.fromisoformat(case.get(k) or case['at']).replace(tzinfo=zone) for k in ('at', 'until'))
    due = task_dates.due_at(case, [(case['text'], said, ended)], said)
    assert (due and due.astimezone(zone).strftime('%Y-%m-%dT%H:%M')) == case['due']


def test_dates_use_the_task_route_with_separate_spend_attribution(world, monkeypatch):
    from utils.llm.gateway_client import LLM_GATEWAY_USAGE_FEATURE_HEADER, _gateway_usage_headers

    model = Mock(wraps=task_dates.get_llm)
    monkeypatch.setattr(task_dates, 'get_llm', model)
    headers = []
    answer = world.answer

    def reply():
        headers.append(_gateway_usage_headers(feature='conv_action_items'))
        return answer

    world.answer = reply
    assert task_dates.give('u', conversation(), world.saved(task())) == {'t1'}
    model.assert_called_once_with('conv_action_items', request_timeout=15, max_retries=0)
    assert headers[0][LLM_GATEWAY_USAGE_FEATURE_HEADER] == 'spoken_task_dates'


def test_the_question_holds_the_cited_turns_only(world):
    assert task_dates.give('u', conversation(), world.saved(task())) == {'t1'}
    assert world.asked == ["Turns:\n3. Owner: I'll call her the day after tomorrow.\n\nTask 1 (turn 3): Call Ana"]
    assert world.rows['t1']['due_at'] == THE_DAY and world.rows['t1']['due_confidence'] == 1.0


def test_the_date_is_the_servers_change_and_the_next_one_is_the_persons(world):
    task_dates.give('u', conversation(), world.saved(task()))
    row = world.rows['t1']
    assert row['updated_at'] == row['spoken_date_at'] > CREATED and not protected_donor(row, [])
    assert protected_donor({**row, 'updated_at': row['updated_at'] + timedelta(seconds=1)}, [])
    assert protected_donor({**row, 'priority': 'high'}, [])


def test_others_promises_are_named_only_when_the_owners_voice_is_known(world):
    unknown = [segment(n, text, is_user=False) for n, text in enumerate(LINES)]
    for rows in ((), unknown):
        task_dates.give('u', conversation(*rows), world.saved(task()))
    known, unknown = world.rules
    assert known == task_dates.RULES % task_dates.OTHERS and unknown == task_dates.RULES % ''


def test_a_long_turn_is_cut(world):
    task_dates.give('u', conversation(segment(2, 'word ' * 2000)), world.saved(task()))
    assert len(world.asked[0]) < task_dates.TURN_CHARS + 100


@pytest.mark.parametrize(
    'row',
    [task(due_at=THE_DAY), task(completed=True), task(provenance=[]), task('t1', 'gone')],
    ids=['has a date', 'done', 'no turn', 'unknown turn'],
)
def test_nothing_to_ask(world, row):
    assert task_dates.give('u', conversation(), world.saved(row)) == set() and world.asked == []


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
    world.zone = zone
    assert task_dates.give('u', conversation(**changes), world.saved(task())) == set() and world.asked == []


@pytest.mark.parametrize(
    'rows',
    [(segment(2, LINES[2], audio_alignment='unplaced'),), (segment(2, LINES[2]), segment(2, 'No, later.'))],
    ids=['unplaced', 'ID used twice'],
)
def test_no_date_from_a_turn_without_a_moment(world, rows):
    assert task_dates.give('u', conversation(*rows), world.saved(task())) == set()


def test_tomorrow_is_counted_where_the_recording_was_made(world):
    said = datetime(2030, 1, 8, 7, 30, tzinfo=timezone.utc)  # Monday 23:30 in Los Angeles, Tuesday in London
    world.zone = 'Europe/London'
    world.answer = json.dumps({'due': [{'task': 1, 'words': 'tomorrow', 'day': 'tomorrow'}]})
    for place, day in (('America/Los_Angeles', 8), ('Nowhere/Here', 9), (None, 9)):
        there = conversation(segment(2, 'I\'ll call her tomorrow.'), started_at=said, capture_timezone=place)
        assert task_dates.give('u', there, world.saved(task())) == {'t1'}
        zone = ZoneInfo('America/Los_Angeles' if day == 8 else 'Europe/London')
        assert world.rows['t1']['due_at'] == datetime(2030, 1, day, 9, tzinfo=zone)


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
    assert task_dates.give('u', conversation(), world.saved(task())) == set()
    assert len(world.asked) == 1 and world.rows['t1']['due_at'] is None


def test_words_of_the_turn_before_are_not_this_tasks(world):
    asked = segment(1, 'Move your bike before the day after tomorrow.')
    here = conversation(asked, segment(2, "I'll move it this afternoon."))
    assert task_dates.give('u', here, world.saved(task())) == set() and len(world.asked) == 1


def test_a_weekday_beside_next_week_gives_no_date(world):
    day = (START + timedelta(days=3)).strftime('%A')
    world.answer = json.dumps({'due': [{'task': 1, 'words': f'{day} then', 'day': day}]})
    said = segment(2, f"I'll come {day} then.")
    assert task_dates.give('u', conversation(said), world.saved(task()))
    before = segment(1, 'What about next week?')
    assert task_dates.give('u', conversation(before, said), world.saved(task())) == set()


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
        world.rows['t1'].update(meanwhile) if meanwhile else world.rows.clear()
        return json.dumps({'due': [ANSWER]})

    world.answer = answer
    assert task_dates.give('u', conversation(), rows) == set()
    assert world.rows.get('t1', {}).get('due_at') == (meanwhile or {}).get('due_at')


@pytest.mark.parametrize(
    'source', [None, {'deleted': True}, {'sync_merged_into': 'd'}], ids=['gone', 'deleted', 'merged']
)
@pytest.mark.parametrize('when', ['before', 'during'])
def test_a_conversation_that_is_gone_gives_no_date(world, source, when):
    def go():
        world.source = source
        return json.dumps({'due': [ANSWER]})

    world.answer = go
    if when == 'before':
        go()
    assert task_dates.give('u', conversation(), world.saved(task())) == set() and world.rows['t1']['due_at'] is None
    assert len(world.asked) == (when == 'during')


def test_a_task_edited_before_the_question_is_not_asked_about(world):
    edited = task(updated_at=CREATED + timedelta(seconds=1))
    assert task_dates.give('u', conversation(), world.saved(edited)) == set() and world.asked == []


def test_the_switch(world, monkeypatch):
    def answer():
        monkeypatch.setenv(FLAG, 'false')
        return json.dumps({'due': [ANSWER]})

    world.answer = answer
    assert task_dates.give('u', conversation(), world.saved(task())) == set()  # an answer that is already on its way
    assert task_dates.give('u', conversation(), world.saved(task())) == set()
    assert len(world.asked) == 1


@pytest.fixture
def written(world, monkeypatch):
    """The real task writer on the same rows. ``jobs`` wait until they are run; ``log`` is what leaves the server."""
    world.jobs, world.log, world.old = [], [], []

    def replace(_uid, _cid, data):
        made = world.saved(*({**row, 'id': f't{n}'} for n, row in enumerate(data, 1)))
        return writer.Rewrite(live=made, created=[] if world.old else [row['id'] for row in made], kept=len(world.old))

    async def export(_uid, items):
        world.log.append(('export', *(item['due_at'] for item in items)))

    monkeypatch.setattr(writer.action_item_refresh_db, 'replace', replace)
    for quiet in ('delete_action_item_vectors_batch', 'upsert_action_item_vectors_batch', 'emit_product_event'):
        monkeypatch.setattr(writer, quiet, lambda *_a, **_k: None)
    monkeypatch.setattr(writer, 'preserve_refresh_tasks', lambda *_: False)
    monkeypatch.setattr(writer, 'deleted_after_wait', lambda *_: False)
    monkeypatch.setattr(writer, 'may_send_tasks', lambda *_: True)
    monkeypatch.setattr(writer, 'skip_old_creation', lambda *_a, **_k: False)
    monkeypatch.setattr(writer, 'skip_old_export', lambda *_: False)
    monkeypatch.setattr(writer, 'conversation_ended_at', lambda *_: START)
    monkeypatch.setattr(writer, 'auto_sync_action_items_batch', export)
    monkeypatch.setattr(writer, 'submit_with_context', lambda _executor, job, *_a: world.jobs.append(job))
    monkeypatch.setattr(
        writer, 'send_action_item_data_message', lambda **m: world.log.append(('reminder', m['due_at']))
    )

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
    assert written.rows['t1']['due_at'] is None and written.asked == []  # saved, and nothing waits for a model
    written.run()
    assert len(written.asked) == 1 and written.rows['t1']['due_at'] == THE_DAY
    assert written.log == [('export', THE_DAY), ('reminder', THE_DAY.isoformat())]


@pytest.mark.parametrize(
    'meanwhile,log',
    [
        ({'due_at': THE_DAY + timedelta(days=9)}, [('export', THE_DAY + timedelta(days=9))]),
        ({'completed': True}, [('export',)]),
        ({'deleted': True}, [('export',)]),
        ({'apple_reminder_id': 'a'}, [('export',)]),
    ],
    ids=['dated', 'finished', 'deleted', 'linked'],
)
def test_the_export_has_what_the_person_did_during_the_question(written, meanwhile, log):
    def answer():
        written.rows['t1'].update(meanwhile, updated_at=THE_DAY)
        return json.dumps({'due': [ANSWER]})

    written.answer = answer
    written.write()
    written.run()
    assert written.log == log


def test_without_room_the_tasks_are_exported_at_once(written, monkeypatch):
    counter = Mock()
    monkeypatch.setattr(fallback, 'OMI_FALLBACK_TOTAL', counter)
    monkeypatch.setattr(task_dates, '_room', threading.BoundedSemaphore(1))
    written.write()
    with task_dates._room:
        written.run()
    assert written.asked == [] and written.log == [('export', None)]
    counter.labels.assert_called_once_with(
        component='conversation_notes',
        from_mode='spoken_task_dates',
        to_mode='undated_tasks',
        reason='capacity_full',
        outcome='degraded',
    )
    counter.labels.return_value.inc.assert_called_once_with()
    written.write()
    written.run()
    assert len(written.asked) == 1


def test_tasks_that_cannot_be_read_again_are_exported_as_written(written, monkeypatch):
    def down(*_args):
        raise TimeoutError()

    written.write()
    monkeypatch.setattr(task_dates.action_items_db, 'get_action_items_by_ids', down)
    with pytest.raises(TimeoutError):
        written.run()
    assert written.log == [('export', None)]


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
    monkeypatch.setattr(writer, 'submit_with_context', executors.submit_with_context)
    monkeypatch.setattr(writer, 'postprocess_executor', pools[0])
    monkeypatch.setattr(writer, 'auto_sync_action_items_batch', task_sync.auto_sync_action_items_batch)
    monkeypatch.setattr(task_sync, 'db_executor', pools[1])
    monkeypatch.setattr(task_sync, 'create_task_internal', create)
    monkeypatch.setattr(task_sync.users_db, 'get_default_task_integration', lambda _uid: 'todoist')
    monkeypatch.setattr(task_sync.users_db, 'get_task_integration', lambda *_: {'connected': True})
    monkeypatch.setattr(task_sync.action_items_db, 'get_action_item', lambda _uid, task_id: written.rows[task_id])
    monkeypatch.setattr(task_sync.action_items_db, 'update_action_item', lambda *_: True)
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
    assert written.log == [('export', None)]


@pytest.mark.parametrize('trigger', [ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.MERGE])
def test_tasks_that_are_written_again_are_not_asked_about(written, trigger):
    written.write(trigger)
    written.run()
    assert written.asked == [] and written.rows['t1']['due_at'] is None
    assert written.log == [('export', None)]


@pytest.mark.parametrize('had_tasks,asks', [(False, 1), (True, 0)])
def test_recovery_asks_only_on_the_first_write(written, had_tasks, asks):
    trigger = ProcessingTrigger.SERVER_RECOVERY
    written.old = [{**task('old'), 'description': 'Buy bread'}] if had_tasks else []
    written.write(trigger)
    written.run()
    assert len(written.asked) == asks and written.log[0] == ('export', THE_DAY if asks else None)


def test_nothing_leaves_when_the_conversation_is_deleted_during_the_question(written, monkeypatch):
    monkeypatch.setattr(writer, 'may_send_tasks', lambda *_: not written.asked)
    written.write()
    written.run()
    assert len(written.asked) == 1 and written.log == []


def test_a_mixed_retry_exports_both_without_asking(written, monkeypatch):
    live = written.saved(task('old', description='Pay rent'), task())
    result = writer.Rewrite(live=live, created=['t1'])
    monkeypatch.setattr(writer.action_item_refresh_db, 'replace', lambda *_: result)
    written.write(ProcessingTrigger.SERVER_RECOVERY)
    written.run()
    assert written.asked == [] and written.log == [('export', None, None)]


def test_a_retry_does_not_pay_twice(written, monkeypatch):
    written.answer = '{"due": []}'  # Still undated at retry, yet it was already asked about.
    written.write()
    written.old = [{**written.rows['t1'], 'conversation_id': 'c'}]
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


def test_a_task_that_a_later_sync_adds_is_asked_about_before_it_is_delivered(world, monkeypatch):
    log = []

    async def export(_uid, rows):
        log.append(('export', rows[0]['due_at']))

    rows = world.saved({**task(), 'status': 'active'})
    monkeypatch.setattr(refresh.refresh_db, 'pending_rows', lambda *_: rows)
    monkeypatch.setattr(refresh, 'dispatch_action_item_reminder', lambda **m: log.append(('reminder', m['due_at'])))
    monkeypatch.setattr(refresh, 'skip_old_export', lambda *_: False)
    monkeypatch.setattr(refresh, 'may_send_tasks', lambda *_: True)
    monkeypatch.setattr(refresh, 'auto_sync_action_items_batch', export)
    refresh._deliver('u', 'c', rows, START, conversation=conversation())
    assert log == [('reminder', THE_DAY.isoformat()), ('export', THE_DAY)]


def test_a_later_sync_delivers_the_tasks_as_they_stand_after_the_question(world, monkeypatch):
    log, soon = [], THE_DAY + timedelta(days=1)

    async def export(_uid, rows):
        log.append(('export', [row['id'] for row in rows]))

    def answer():
        world.rows['t1'].update(completed=True, updated_at=THE_DAY)
        world.rows['t2'].update(completed=True, updated_at=THE_DAY)
        return json.dumps({'due': [ANSWER]})

    world.answer = answer
    rows = world.saved(task(), task('t2', due_at=soon), task('t3', due_at=soon))
    monkeypatch.setattr(refresh.refresh_db, 'pending_rows', lambda *_: rows)
    monkeypatch.setattr(refresh, 'dispatch_action_item_reminder', lambda **m: log.append(m['action_item_id']))
    monkeypatch.setattr(refresh, 'skip_old_export', lambda *_: False)
    monkeypatch.setattr(refresh, 'may_send_tasks', lambda *_: True)
    monkeypatch.setattr(refresh, 'auto_sync_action_items_batch', export)
    refresh._deliver('u', 'c', rows, START, conversation=conversation())
    assert log == ['t3', ('export', ['t3'])]
    # Deleted during the question: checked before it, and again before anything leaves.
    log.clear(), world.rows.clear()
    world.answer = json.dumps({'due': []})
    rows, open_until = world.saved(task('t4'), task('t5', due_at=soon)), iter([True, False])
    monkeypatch.setattr(refresh, 'may_send_tasks', lambda *_: next(open_until))
    refresh._deliver('u', 'c', rows, START, conversation=conversation())
    assert log == [] and len(world.asked) == 2 and not list(open_until)


@pytest.mark.parametrize('before', [True, False])
def test_a_deletion_marker_prevents_the_question_or_its_save(world, monkeypatch, before):
    monkeypatch.setattr(task_dates, 'conversation_tombstoned', lambda *_: before or bool(world.asked))
    assert not task_dates.give('u', conversation(), world.saved(task()))
    assert len(world.asked) == (0 if before else 1)
    assert world.rows['t1']['due_at'] is None


def test_earlier_account_generation_is_never_asked_about(world):
    assert not task_dates.give('u', conversation(), world.saved(task(account_generation=7)))
    assert not world.asked


def test_deletion_while_queued_prevents_the_first_question(written, monkeypatch):
    written.write()
    monkeypatch.setattr(writer, 'may_send_tasks', lambda *_: False)
    written.run()
    assert not written.asked and not written.log
