"""Synthetic grounding, effective cache identity and account-bound participants."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
import tiktoken
from models.conversation import Conversation
from models.structured import Structured
from utils.conversations.v3 import context, outline, planner, service
from utils.conversations import process_conversation as process, llm_input_dedupe
from database import conversations_v3_context as sources, conversations_v3 as store
from tests.unit.test_conversations_v3_review import builder, source, AT
from tests.unit.test_conversations_v3_stream import real_notes_seam


@pytest.fixture
def context_notes_seam(real_notes_seam, monkeypatch):
    monkeypatch.setattr(process, 'content_minimum', lambda *a, **k: None)
    monkeypatch.setattr(process, 'quiet_minimum', lambda *a, **k: None)
    return real_notes_seam


def token_count(text):
    if hasattr(tiktoken, 'get_encoding'):
        return len(tiktoken.get_encoding('o200k_base').encode(text))
    return len(text.encode('utf-8'))


def conversation(**extra):
    return Conversation(
        id='c',
        created_at=AT,
        started_at=AT,
        finished_at=AT + timedelta(seconds=40),
        transcript_segments=[
            {'text': 'planning with Alice ' * 110, 'start': 0, 'end': 40, 'person_id': 'alice', 'is_user': False}
        ],
        v3_derived=True,
        kind='conversation',
        structured={},
        **extra,
    )


@pytest.mark.parametrize('foreground', [False, True])
def test_every_v3_summary_gets_background_without_agent_loop(context_notes_seam, monkeypatch, foreground):
    seen = []
    monkeypatch.setattr(context, 'summary', lambda *a: 'BACKGROUND CONTEXT profile goals Alice memories')
    monkeypatch.setattr(llm_input_dedupe, 'notes', lambda *a, **kw: (seen.append(kw) or Structured(title='Plan')))
    with service.models.notes_mode('u', foreground=foreground):
        process._get_structured('u', 'en', conversation())
    assert seen[0]['meeting_context'] == 'BACKGROUND CONTEXT profile goals Alice memories'
    assert seen[0]['rich_context_enabled'] is False  # not meeting-like, still grounded


def test_summary_reuses_composer_gather_and_bounds_rendered_tokens(monkeypatch):
    gather = Mock(
        return_value=(
            'profile goals Alice ' * 600,
            'optional background ' * 1000 + '\n\n- [category=fact] ranked account memories ' * 3000,
        )
    )
    monkeypatch.setattr(context.composer_context, 'gather', gather)
    text = context.summary('u', conversation(), 'en', 'UTC')
    args, kwargs = gather.call_args
    assert args[0] == 'u' and args[1][0]['transcript_segments'][0]['person_id'] == 'alice'
    assert kwargs == {'owner': '', 'language': 'en', 'timezone': 'UTC'}
    assert text.startswith('BACKGROUND CONTEXT') and 'profile goals Alice' in text and 'ranked account memories' in text
    assert token_count(text) <= context.SUMMARY_TOKENS


def test_short_and_covered_rows_do_not_retrieve_context(context_notes_seam, monkeypatch):
    monkeypatch.setattr(context, 'summary', lambda *a: pytest.fail('no summary, no context'))
    monkeypatch.setattr(service.models, 'short_tasks', lambda *a, **kw: Structured())
    short = conversation().model_copy(update={'transcript_segments': conversation().transcript_segments[:1]})
    short.transcript_segments[0].text = 'useful speech ' * 40
    process._get_structured('u', 'en', short)
    covered = conversation(summary_covers_through=AT + timedelta(seconds=40))
    process._get_structured('u', 'en', covered)


def test_outline_context_is_stretch_bound_today_earlier_and_small():
    group = outline.stretches(
        [source(transcript_segments=[{'text': 'talk', 'start': 0, 'end': 10, 'person_id': 'alice'}])],
        AT + timedelta(hours=1),
    )[0]
    data = (
        {'profile_text': 'personal profile ' * 1000, '_timezone': 'America/Los_Angeles'},
        [{'id': 'alice', 'name': 'Alice'}, {'id': 'bob', 'name': 'Bob'}],
        [
            {'started_at': AT - timedelta(minutes=2), 'title': 'Earlier plan'},
            {'started_at': AT + timedelta(minutes=1), 'title': 'Future plan'},
        ],
    )
    text = context.outline_block(group, data)
    assert 'Alice' in text and 'Bob' not in text and 'Earlier plan' in text and 'Future plan' not in text
    assert token_count(text) <= context.OUTLINE_TOKENS


@pytest.mark.asyncio
@pytest.mark.parametrize('policy, after_context', [('key', 2), ('off', 3)])
async def test_effective_outline_cache_invalidates_prompt_and_context(builder, monkeypatch, policy, after_context):
    # OMI_V3_OUTLINE_POLICY=key: the account background is not part of the key, so it alone asks nothing.
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', policy)
    committed, calls = builder
    cache = []
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': source()}, {}, cache))
    await service.reconcile('u')
    cache[:] = committed[-1][5]
    await service.reconcile('u')
    assert len(calls) == 1
    monkeypatch.setattr(service.outline, 'SYSTEM_PROMPT', service.outline.SYSTEM_PROMPT + '\nNew cut rule')
    await service.reconcile('u')
    assert len(calls) == 2
    cache[:] = committed[-1][5]
    monkeypatch.setattr(context, 'outline_sources', lambda *a: ({'profile_text': 'Changed context'}, [], []))
    await service.reconcile('u')
    assert len(calls) == after_context
    cache[:] = committed[-1][5]
    monkeypatch.setattr(context, 'CONTEXT_VERSION', 'next-context-version')
    await service.reconcile('u')
    assert len(calls) == after_context + 1


def test_outline_kill_switch_and_fail_empty(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_OUTLINE_CONTEXT', 'off')
    monkeypatch.setattr(context, 'submit_with_context', lambda *a: pytest.fail('kill switch read context'))
    assert context.outline_sources('u', [{}]) == ({}, [], [])
    monkeypatch.delenv('CONVERSATIONS_V3_OUTLINE_CONTEXT')
    monkeypatch.setattr(context, 'submit_with_context', lambda pool, fn: fn())
    monkeypatch.setattr(sources, 'profile', lambda *a: (_ for _ in ()).throw(ValueError('synthetic')))
    assert context.outline_sources('u', [{}]) == ({}, [], [])


def test_outline_context_keeps_sources_read_before_budget_runs_out(monkeypatch):
    from utils.other.list_budget import ListReadBudgetExhausted

    groups = [{'lines': [{'start': AT, 'segment': {'person_id': 'alice'}}]}]
    fallbacks = []
    monkeypatch.setattr(context, 'record_fallback', lambda **kw: fallbacks.append(kw['to_mode']))
    monkeypatch.setattr(context, 'submit_with_context', lambda pool, fn: fn())
    monkeypatch.setattr(sources, 'profile', lambda *a: {'profile_text': 'Owner', '_timezone': 'UTC'})
    monkeypatch.setattr(sources, 'bound_people', lambda *a: [{'id': 'alice', 'name': 'Alice'}])

    def exhausted(*a):
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(sources, 'earlier_titles', exhausted)
    assert context.outline_sources('u', groups) == (
        {'profile_text': 'Owner', '_timezone': 'UTC'},
        [{'id': 'alice', 'name': 'Alice'}],
        [],
    )
    monkeypatch.setattr(sources, 'bound_people', exhausted)
    assert context.outline_sources('u', groups) == ({'profile_text': 'Owner', '_timezone': 'UTC'}, [], [])
    assert fallbacks == ['partial_context', 'partial_context']
    monkeypatch.setattr(sources, 'earlier_titles', lambda *a: [{'started_at': AT, 'title': 'Earlier'}])
    monkeypatch.setattr(sources, 'bound_people', lambda *a: [])
    assert context.outline_sources('u', groups)[2] == [{'started_at': AT, 'title': 'Earlier'}]
    assert fallbacks == ['partial_context', 'partial_context']


def test_earlier_titles_are_same_local_day():
    group = {'lines': [{'start': AT, 'segment': {}}]}
    data = (
        {'_timezone': 'America/Los_Angeles'},
        [],
        [
            {'started_at': AT - timedelta(hours=2), 'title': 'Same local day'},
            {'started_at': AT - timedelta(hours=20), 'title': 'Previous local day'},
        ],
    )
    text = context.outline_block(group, data)
    assert 'Same local day' in text and 'Previous local day' not in text


def test_non_v3_notes_do_not_gather_v3_context(context_notes_seam, monkeypatch):
    monkeypatch.setattr(context, 'summary', lambda *a: pytest.fail('legacy context changed'))
    process._get_structured('u', 'en', conversation().model_copy(update={'v3_derived': False}))


def test_explicit_background_override_keeps_owner_corrections(context_notes_seam, monkeypatch):
    monkeypatch.setattr(context, 'summary', lambda *a: pytest.fail('override retrieved twice'))
    monkeypatch.setattr(process, 'rich_notes_inputs', lambda *a, **k: (None, '\nConfirmed correction', False, (), 0))
    seen = []
    monkeypatch.setattr(llm_input_dedupe, 'notes', lambda *a, **kw: (seen.append(kw) or Structured(title='Plan')))
    process._get_structured('u', 'en', conversation(), meeting_context_override='BACKGROUND CONTEXT explicit')
    assert seen[0]['meeting_context'] == 'BACKGROUND CONTEXT explicit\nConfirmed correction'


def test_outline_title_read_is_owner_scoped_bounded_and_hides_capture_rows(monkeypatch):
    from tests.support.firestore_shape_recorder import RecordingFirestore
    from utils.other.list_budget import ListReadBudget

    db = RecordingFirestore()
    docs = []
    for name, extra in [
        ('keep', {}),
        ('capture', {'recording': True}),
        ('hidden', {'home_hidden': True}),
        # Listed under the word minimum (CONVERSATIONS_V3_HOME_LIST_SHORT): still not outline context.
        ('short', {'home_hidden': False, 'home_hidden_reason': 'below_word_minimum'}),
        ('short-background', {'home_hidden': False, 'home_hidden_reason': 'uncertain_background_below_word_minimum'}),
        ('deleted', {'deleted': True}),
        ('locked', {'is_locked': True}),
        ('private', {'data_protection_level': 'private'}),
        ('absorbed', {'sync_merged_into': 'other'}),
        ('erasing', {}),
    ]:
        docs.append(
            db.snapshot(f'users/u/conversations/{name}', {'started_at': AT, 'structured': {'title': name}, **extra})
        )
    db.queue_results(docs)
    monkeypatch.setattr(sources.conversations, 'prepare_conversation_for_read', lambda row, *a, **k: row)
    db.queue_results([db.snapshot('users/u/deleted_conversations/erasing', {'id': 'erasing'})])
    rows = sources.earlier_titles(
        'u',
        AT - timedelta(hours=1),
        AT + timedelta(hours=1),
        ListReadBudget(deadline_monotonic=10**30, max_documents=context.MAX_DOCUMENTS),
        firestore_client=db,
    )
    assert rows == [{'started_at': AT, 'title': 'keep'}]
    assert [shape.collection_path for shape in db.shapes] == ['users/u/conversations', 'users/u/deleted_conversations']
    (marker_filter,) = db.shapes[-1].filters
    assert (marker_filter.field, marker_filter.operator) == ('__name__', 'in')
    assert {ref.id for ref in marker_filter.value} == {'keep', 'erasing'}


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['greenhouse plan ' * 160, '温室計画' * 80], ids=['latin', 'cjk'])
@pytest.mark.parametrize('policy, asked', [('key', 1), ('off', 2)])
async def test_context_change_alone_never_schedules_summary_rewrite(builder, monkeypatch, text, policy, asked):
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', policy)
    committed, calls = builder
    existing, cache = {}, []
    recording = source(transcript_segments=[{'text': text, 'start': 0, 'end': 10}])
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, existing, cache))
    await service.reconcile('u')
    row = committed[-1][4][0]
    row.update(
        status='completed', tile_state='done', v3_process_pending=False, summary_covers_through=row['finished_at']
    )
    existing[row['id']] = row
    cache[:] = committed[-1][5]
    monkeypatch.setattr(context, 'outline_sources', lambda *a: ({'profile_text': 'Updated life context'}, [], []))
    await service.reconcile('u')
    assert len(calls) == asked  # off: a changed outline context is evaluated; key: it is not in the key
    rebuilt = committed[-1][4][0]
    assert rebuilt['v3_process_pending'] is False and rebuilt['tile_state'] == 'done'
    assert rebuilt.get('v3_rewrites', 0) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('original', 'addition'),
    [
        ('greenhouse plan ' * 160, 'late detail ' * 80),
        (' '.join(['温室計画' * 4] * 20), '補充說明' * 30),
    ],
    ids=['latin', 'cjk'],
)
async def test_late_speech_rewrite_drops_old_summary_coverage(builder, monkeypatch, original, addition):
    from datetime import datetime

    committed, _calls = builder

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return AT + timedelta(minutes=10)

    monkeypatch.setattr(service, 'datetime', Clock)
    existing, cache = {}, []
    recording = source(transcript_segments=[{'text': original, 'start': 0, 'end': 10}])
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, existing, cache))
    await service.reconcile('u')
    row = committed[-1][4][0]
    row.update(
        status='completed', tile_state='done', v3_process_pending=False, summary_covers_through=row['finished_at']
    )
    existing[row['id']] = row
    cache[:] = committed[-1][5]
    # Late transcription adds well over 10% more words inside the summarized window.
    recording['transcript_segments'].append({'text': addition, 'start': 4, 'end': 8})
    await service.reconcile('u')
    rebuilt = committed[-1][4][0]
    assert rebuilt['v3_rewrites'] == 1 and rebuilt['v3_process_pending'] is True
    assert rebuilt['summary_covers_through'] is None


@pytest.mark.asyncio
async def test_late_audio_metadata_gives_a_finished_conversation_its_pieces(builder, monkeypatch):
    from datetime import datetime

    committed, _calls = builder

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return AT + timedelta(minutes=10)

    monkeypatch.setattr(service, 'datetime', Clock)
    existing, cache = {}, []
    recording = source(transcript_segments=[{'text': 'greenhouse plan ' * 160, 'start': 0, 'end': 10}])
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, existing, cache))
    await service.reconcile('u')
    row = committed[-1][4][0]
    assert row['recording_pieces'] == []
    row.update(status='completed', tile_state='done', v3_process_pending=False)
    existing[row['id']] = row
    cache[:] = committed[-1][5]
    # The sync pipeline writes audio metadata after the window was already reconciled.
    recording['audio_files'] = [{'id': 'f', 'duration': 10, 'chunk_timestamps': [AT.timestamp()]}]
    await service.reconcile('u')
    rebuilt = committed[-1][4][0]
    assert rebuilt['id'] == row['id']
    assert rebuilt['recording_pieces'] == [{'recording_id': 'r', 'audio_file_id': 'f', 'start': 0.0, 'end': 10.0}]


@pytest.mark.asyncio
async def test_a_regrouped_audio_file_replaces_the_finished_conversations_old_piece(builder, monkeypatch):
    # A batch sync recording's chunk group grows with a later upload part, so its audio file id changes.
    # The finished card must play the span once, from the current file, not twice.
    from datetime import datetime

    committed, _calls = builder

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return AT + timedelta(minutes=10)

    monkeypatch.setattr(service, 'datetime', Clock)
    existing, cache = {}, []
    recording = source(transcript_segments=[{'text': 'greenhouse plan ' * 160, 'start': 0, 'end': 10}])
    recording['audio_files'] = [{'id': 'f1', 'duration': 6, 'chunk_timestamps': [AT.timestamp()]}]
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, existing, cache))
    await service.reconcile('u')
    row = committed[-1][4][0]
    assert [p['audio_file_id'] for p in row['recording_pieces']] == ['f1']
    row.update(status='completed', tile_state='done', v3_process_pending=False)
    existing[row['id']] = row
    cache[:] = committed[-1][5]
    recording['audio_files'] = [{'id': 'f2', 'duration': 10, 'chunk_timestamps': [AT.timestamp()]}]
    await service.reconcile('u')
    rebuilt = committed[-1][4][0]
    assert rebuilt['recording_pieces'] == [{'recording_id': 'r', 'audio_file_id': 'f2', 'start': 0.0, 'end': 10.0}]
    assert [af['recording_file_id'] for af in rebuilt['audio_files']] == ['f2']


def test_short_tasks_requests_no_response_format_and_parses_fenced_json(monkeypatch):
    # 2026-11-18: the conv_action_items gateway lane rejects response_format json_object (400
    # capability_not_supported), which failed every short v3 tile.
    from types import SimpleNamespace

    from utils.conversations.v3 import models as v3_models

    bound = {}

    class Model:
        def bind(self, **kwargs):
            bound.update(kwargs)
            return self

        def invoke(self, messages):
            return SimpleNamespace(content='```json\n{"action_items": [{"description": "Send the deck to Sam"}]}\n```')

    monkeypatch.setattr(v3_models, 'require_current_generated_compute', lambda *a, **kw: None)
    monkeypatch.setattr(v3_models, 'get_or_create_omi_gateway_llm', lambda *a, **kw: Model())
    short = conversation().model_copy(update={'transcript_segments': conversation().transcript_segments[:1]})
    structured = v3_models.short_tasks('u', short)
    assert bound == {'reasoning_effort': 'low'}
    assert [item.description for item in structured.action_items] == ['Send the deck to Sam']


@pytest.mark.parametrize(
    'reply, expected',
    [
        ('{"action_items": [{"description": "a"}]}\nNote: use {curly} braces', [{'description': 'a'}]),
        ('Sure {see below}: {"action_items": []}', []),
        ('[{"description": "a"}]', [{'description': 'a'}]),
    ],
)
def test_short_tasks_action_items_parse(reply, expected):
    from utils.conversations.v3 import models as v3_models

    assert v3_models._action_items(reply) == expected


@pytest.mark.parametrize(
    'reply', ['no json here', '{"items": []}', '{"action_items": "later"}', '{"action_items": {}}']
)
def test_short_tasks_action_items_reject_retries(reply):
    from utils.conversations.v3 import models as v3_models

    with pytest.raises(ValueError):
        v3_models._action_items(reply)


@pytest.mark.asyncio
async def test_legacy_end_first_landing_reopens_notes_on_same_row(builder, monkeypatch):
    from utils.conversations.v3 import end_record, policy, summary

    committed, _ = builder
    recording = source()
    end = recording['finished_at']
    start = AT.timestamp()
    cut = {
        'at': end,
        'lines': [[['live words for this synthetic recording', start, start + 9]]],
        'recording': recording,
    }
    (prior,) = end_record.rows('u', [cut], [], {})
    prior.update(
        status='completed',
        tile_state='done',
        v3_notes_written=True,
        summary_covers_through=end,
        structured={'title': 'Old', 'overview': 'Live only'},
    )
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, {prior['id']: prior}, []))
    await service.reconcile('u')
    (rebuilt,) = committed[-1][4]
    assert rebuilt['id'] == prior['id']
    assert rebuilt['transcript_segments'] and not rebuilt[policy.END_RECORD]
    assert rebuilt['v3_process_pending'] and not rebuilt['v3_notes_written']
    assert not rebuilt['structured']['overview']
    assert summary.summary_eligible(rebuilt) and not summary.fresh(rebuilt)


def test_the_memory_search_for_notes_drops_what_a_deleted_or_the_same_conversation_said(monkeypatch):
    """The real reader of ``MemoryService``, which already leaves out memories of a deleted conversation."""
    from database import conversation_sources
    from utils.summary_context import composer_context

    def memory(cid):
        return {'id': cid, 'content': f'greenhouse {cid}', 'source_conversation_id': cid, 'visibility': 'private'}

    monkeypatch.setattr(conversation_sources, 'deleted_ids', lambda uid, ids, **kw: {'gone'} & set(ids))
    rows = [memory(cid) for cid in ('other', 'gone', 'kept')]
    found = conversation_sources.visible_records('u', rows, client=object())
    assert [row['id'] for row in found] == ['other', 'kept']
    members = [{'id': 'kept'}]
    assert composer_context._without_own(members, found) == found
    again = [{'id': 'kept', composer_context.OWN_BACKGROUND_WITHHELD: True}]
    assert [row['id'] for row in composer_context._without_own(again, found)] == ['other']


@pytest.mark.parametrize('listed', [False, True], ids=['searched', 'listed'])
def test_notes_written_again_use_no_memory_of_the_same_conversation(monkeypatch, listed):
    from utils.summary_context import composer_context, composer_context_io, composer_default_context

    monkeypatch.setattr(composer_default_context, 'enabled', lambda: False)
    monkeypatch.setattr(composer_context_io, 'profile', lambda uid, budget: '')
    monkeypatch.setattr(composer_context_io, 'goals', lambda uid, budget: [])
    own = [{'id': 'own', 'content': 'greenhouse', 'source_conversation_id': 'kept'}]
    seen = []
    monkeypatch.setattr(composer_context, '_search_memories', lambda *a, **kw: [] if listed else own)
    monkeypatch.setattr(composer_context, '_list_memories', lambda *a, **kw: own)
    monkeypatch.setattr(composer_context, 'relevant_memories', lambda members, found, **kw: seen.append(found) or '')
    member = {'id': 'kept', composer_context.OWN_BACKGROUND_WITHHELD: True}
    composer_context.gather('u', [member], owner='', language='en', timezone='UTC')
    assert seen == [[]]


@pytest.mark.parametrize('quiet', [True, False])
def test_only_notes_written_again_withhold_their_own_background(monkeypatch, quiet):
    seen = []
    monkeypatch.setattr(context.composer_context, 'gather', lambda uid, members, **kw: seen.extend(members) or ('', ''))
    context.summary('u', conversation().model_copy(update={'v3_quiet_repair': quiet}), 'en', 'UTC')
    assert bool(seen[0].get(context.composer_context.OWN_BACKGROUND_WITHHELD)) is quiet
