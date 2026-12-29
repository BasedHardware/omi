"""Automatic join eligibility on the strict transaction store."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from database import smart_merge
from models.structured import Structured
from tests.unit.test_conversation_smart_merge import UID, World, _path
from tests.unit.test_conversation_smart_merge_flatten import _setup_pair
from tests.unit.test_conversation_smart_merge_wallclock import _add
from tests.unit.test_occasion_merge_before_processing import world
from utils import metrics_smart_merge
from utils.conversations import process_conversation, transcript_for_llm
from utils.conversations.factory import deserialize_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.relevance import RelevanceDecision

FIELDS = ('deleted_spans', 'send_blocked_spans')


@pytest.fixture
def halves(monkeypatch):
    world = World(monkeypatch)
    world.add('earlier', 0, 10)
    world.add('later', 15, 10)
    return world


@pytest.mark.parametrize('role', ['earlier', 'later'])
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('value', [[{'conversation_id': 'part'}], {}, '', False, 0, 'other', [None]])
@pytest.mark.parametrize('stage', ['offer', 'write'])
def test_separate_conversations(halves, role, field, value, stage):
    def mark():
        halves.raw(role)[field] = value

    if stage == 'offer':
        mark()
    else:
        halves.on_ask = mark
    before = deepcopy(halves.store.rows)
    counter = metrics_smart_merge.CONVERSATION_SMART_MERGE_DECISION_TOTAL.labels(
        mode='merge', decision='skip', reason=f'removed_parts_{stage}', gap_bucket='none'
    )
    prior = counter._value.get()
    assert not halves.finish('later')
    assert counter._value.get() == prior + 1
    assert not halves.finish('later')
    assert len(halves.jev_calls) == int(stage == 'write')
    assert not halves.processed and not halves.retracted and not halves.copied
    before[_path(role)][field] = value
    after = deepcopy(halves.store.rows)
    if stage == 'write':
        decision = after[_path('later')].pop('smart_merge_decision')
        assert (decision['decision'], decision['reason']) == ('kept', 'removed_parts_write')
    assert after == before


@pytest.mark.parametrize('role', ['earlier', 'later'])
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('value', [None, []])
@pytest.mark.parametrize('stage', ['offer', 'write'])
def test_empty_spans_are_eligible(halves, role, field, value, stage):
    def mark():
        halves.raw(role)[field] = value

    if stage == 'offer':
        mark()
    else:
        halves.on_ask = mark
    assert halves.finish('later')
    assert len(halves.jev_calls) == len(halves.processed) == 1


def test_nearest_predecessor_stays_in_place(halves):
    halves.add('other', -15, 10)
    halves.raw('earlier')['deleted_spans'] = [{}]
    assert not halves.finish('later', mode='shadow')
    assert not halves.jev_calls


def test_stretch_context(halves):
    halves.add('context', -15, 10, send_blocked_spans=[{}])
    assert not halves.finish('later', mode='shadow')
    assert len(halves.jev_calls) == 1
    assert 'overview context' not in halves.jev_calls[0]['state']


def test_sticky_answer_preserves_separate_rows(halves):
    assert not halves.finish('later', mode='shadow')
    halves.raw('earlier')['send_blocked_spans'] = [{}]
    before = deepcopy(halves.store.rows)
    assert not halves.finish('later')
    assert len(halves.jev_calls) == 1
    assert halves.store.rows == before


@pytest.mark.parametrize('stage', ['offer', 'write'])
def test_latest_fragment(monkeypatch, stage):
    monkeypatch.setenv('CONVERSATION_SMART_MERGE_FLATTEN_ENABLED', 'off')
    world = World(monkeypatch)
    _add(world, 'start', 0, 0, 600)
    _add(world, 'middle', 700, -120, 1200)
    assert world.finish('middle')
    _add(world, 'end', 1300, 900, 1700)

    def mark():
        world.raw('middle')['deleted_spans'] = [{}]

    if stage == 'offer':
        mark()
    else:
        world.on_ask = mark
    assert not world.finish('end')
    if stage == 'write':
        assert world.raw('end')['smart_merge_decision']['reason'] == 'removed_parts_write'
    assert len(world.jev_calls) == 1 + int(stage == 'write')
    assert not world.raw('end').get('sync_merged_into')


@pytest.mark.parametrize('repair', ['on', 'off'])
def test_flatten_keeps_ancestry(monkeypatch, repair):
    world = World(monkeypatch)
    _setup_pair(world)
    monkeypatch.setenv('CONVERSATION_SMART_MERGE_FLATTEN_CHAIN_REPAIR', repair)
    if repair == 'on':
        world.raw('g1')['sync_merged_into'] = 'g2'
    world.raw('g1')['send_blocked_spans'] = [{}]
    before = deepcopy(world.store.rows)
    assert not world.finish('n')
    after = deepcopy(world.store.rows)
    assert after[_path('n')].pop('smart_merge_decision')['reason'] == 'removed_parts_write'
    assert after == before


@pytest.mark.parametrize('stage', ['offer', 'write'])
@pytest.mark.parametrize('cid', ['p', 'n'])
def test_individual_notes(world, monkeypatch, stage, cid):
    pc = process_conversation
    for name, value in {
        'content_minimum': None,
        'quiet_minimum': None,
        '_proposes_task_candidates': False,
        'jev_tier_applies': False,
        'selected_summary_app': False,
        'rich_notes_inputs': (None, None, False, [], 0),
        'conversation_known_spellings': [],
        '_fetch_dedup_candidates_for_query': [],
        'decide_relevance': RelevanceDecision('keep', 'rule', 'synthetic', ProcessingTrigger.CAPTURE_END),
    }.items():
        monkeypatch.setattr(pc, name, Mock(return_value=value))
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', lambda _: 'UTC')
    monkeypatch.setattr(pc.users_db, 'get_user_language_preference', lambda _: 'en')
    monkeypatch.setattr(transcript_for_llm, 'get_user_name', lambda *a, **kw: None)
    notes = Mock(return_value=Structured(title='Individual', overview='Own notes'))
    monkeypatch.setattr(pc, 'get_conversation_notes', notes)

    def mark():
        world.raw(cid)['deleted_spans'] = [{}]

    if stage == 'offer':
        mark()
    else:
        world.on_ask = mark
    structured, discarded = pc._get_structured(UID, 'en', deserialize_conversation(world.get(UID, 'n')))
    assert not discarded and structured.overview == 'Own notes'
    notes.assert_called_once()
    prefix = str(notes.call_args.args[0])
    assert ' n 0' in prefix and ' p 0' not in prefix
    assert not world.marks and not world.processed
    assert len(world.jev_calls) == int(stage == 'write')


def test_survivor_changes_after_selection(halves, monkeypatch):
    def select(*args, **kwargs):
        rows = halves.preceding(*args, **kwargs)
        halves.raw('earlier')['send_blocked_spans'] = [{}]
        return rows

    monkeypatch.setattr(smart_merge, 'find_preceding_conversations', select)
    assert not halves.finish('later')
    assert not halves.jev_calls
