"""Immutable raw speech, encrypted projections, authority and exact product Undo."""

from copy import deepcopy
import asyncio

import pytest

from database import conversations, review_changes, review_store
from models.agent_edit import HarnessEdit
from tests.unit.test_dream_cleanup_edits import store, UID
from utils.agent_capabilities import tools, transcripts
from utils.agent_capabilities.effects import apply_staged
from utils.agent_capabilities.staging import stage
from utils.agent_capabilities.session import Session
from utils.agent_capabilities.limits import SessionLimits


def correction(target='conversations/one#segment-one', **changes):
    return HarnessEdit.model_validate(
        {
            'kind': 'spelling',
            'target': target,
            'before': 'Qorby',
            'after': 'Qorbi',
            'reason': 'Synthetic explicitly spelled name',
            'evidence': ['conversations/one'],
            'value': 4,
            **changes,
        }
    )


def test_correction_anchor_guard_permits_append_but_refuses_text_replacement_or_reorder():
    original = [{'id': 'one', 'start': 0, 'end': 5, 'text': 'Synthetic captured speech'}]
    entries = [{'segment_index': 0, 'undone': False}]
    appended = [*original, {'id': 'two', 'start': 5, 'end': 10, 'text': 'Later speech'}]
    assert transcripts.preserves_correction_anchors(original, appended, entries)
    assert not transcripts.preserves_correction_anchors(original, list(reversed(appended)), entries)
    assert not transcripts.preserves_correction_anchors(original, [{**original[0], 'text': 'Replacement'}], entries)


def test_undo_survives_unrelated_captured_speech_append(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    edit = correction()
    tools.apply_edit(UID, edit, {'conversations/one': seen()}, authority='dream')
    path = ('users', UID, 'conversations', 'one')
    current = deepcopy(store.rows[path])
    captured = conversations.decode_transcript_segments_verified(UID, current['transcript_segments'], True)
    captured.append({'id': 'two', 'start': 6, 'end': 9, 'text': 'Unrelated appended speech'})
    encoded = conversations.encode_conversation_for_write(UID, {'transcript_segments': captured}, 'enhanced')
    store.rows[path].update(encoded)
    journal = next(
        review_store.decode_doc(UID, row)['change']
        for key, row in store.rows.items()
        if key[2:3] == ('review_changes',)
    )
    review_changes.set_undone(UID, journal['change_id'], True)
    projected = seen()['transcript_segments']
    assert projected[0]['text'].startswith('Qorby') and projected[1]['text'] == 'Unrelated appended speech'


def setup(store, monkeypatch):
    row = store.rows[('users', UID, 'conversations', 'one')]
    row.update(
        id='one',
        data_protection_level='enhanced',
        transcript_segments=[
            {
                'id': 'segment-one',
                'text': 'Qorby plans an invented workshop. Qorbi is the spelling.',
                'is_user': True,
                'start': 0.0,
                'end': 5.0,
            }
        ],
        structured={'title': 'Qorby workshop', 'overview': 'Qorby plans an invented workshop.'},
    )
    raw = conversations.encode_conversation_for_write(UID, row, 'enhanced')
    store.rows[('users', UID, 'conversations', 'one')] = raw
    monkeypatch.setattr(conversations, 'db', store)

    def seen():
        return conversations.prepare_conversation_for_read(store.rows[('users', UID, 'conversations', 'one')], UID)

    monkeypatch.setattr(tools, 'proposal_record', lambda uid, ref, snapshot: seen())
    return seen, deepcopy(raw)


def test_overlay_leaves_original_ciphertext_immutable_and_undo_marks_entry(store, monkeypatch):
    seen, raw = setup(store, monkeypatch)
    edit = correction()
    assert tools.apply_edit(UID, edit, {'conversations/one': seen()}, authority='dream') == 'applied'
    stored = store.rows[('users', UID, 'conversations', 'one')]
    assert stored['transcript_segments'] == raw['transcript_segments']
    projected = seen()
    assert projected['transcript_segments'][0]['text'].startswith('Qorbi plans')
    assert projected['transcript_segments'][0]['original_text'].startswith('Qorby plans')
    overlay = store.rows[('users', UID, 'transcript_corrections', 'one')]
    assert 'Qorby' not in str(overlay) and 'Qorbi' not in str(overlay)
    entry = review_store.decode_doc(UID, overlay)['source'][0]
    assert entry['source'] == 'dream' and entry['segment_id'] == 'segment-one'
    journal = next(row for path, row in store.rows.items() if path[2:3] == ('review_changes',))
    assert 'Qorby' not in str(journal) and 'Qorbi' not in str(journal)
    change_id = entry['change_id']
    # Unrelated owner metadata survives Undo; transcript corrections own no raw text.
    stored['user_title'] = 'Owner title'
    review_changes.set_undone(UID, change_id, True)
    assert seen()['transcript_segments'][0]['text'].startswith('Qorby plans')
    assert stored['transcript_segments'] == raw['transcript_segments']
    assert review_store.decode_doc(UID, store.rows[('users', UID, 'transcript_corrections', 'one')])['source'][0][
        'undone'
    ]
    review_changes.set_undone(UID, change_id, False)
    assert seen()['transcript_segments'][0]['text'].startswith('Qorbi plans')
    assert not review_changes.agent_change_allowed(UID, tools.edit_key(edit, {'conversations/one': projected}))


def test_reprocessing_storage_never_persists_projected_text(store, monkeypatch):
    seen, raw = setup(store, monkeypatch)
    tools.apply_edit(UID, correction(), {'conversations/one': seen()}, authority='user')
    encoded = conversations.encode_conversation_for_write(UID, seen(), 'enhanced')
    original = conversations.decode_transcript_segments_verified(UID, raw['transcript_segments'], True)
    rewritten = conversations.decode_transcript_segments_verified(UID, encoded['transcript_segments'], True)
    assert rewritten == original
    store.rows[('users', UID, 'conversations', 'one')] = encoded
    entry = review_store.decode_doc(UID, store.rows[('users', UID, 'transcript_corrections', 'one')])['source'][0]
    review_changes.set_undone(UID, entry['change_id'], True)
    assert transcripts.originals(seen()['transcript_segments']) == original


def test_processor_preserves_exact_legacy_capture_and_its_projection(store, monkeypatch):
    from database.conversations import _protect_json_value
    from models.transcript_segment import legacy_conversation_segment_id

    seen, _ = setup(store, monkeypatch)
    path = ('users', UID, 'conversations', 'one')
    captured = [{'text': 'Qorby plans a synthetic workshop.', 'start': 0, 'end': 5}]
    store.rows[path]['transcript_segments'] = _protect_json_value(captured, UID, 'enhanced')
    before = deepcopy(store.rows[path])
    assert (
        conversations.update_conversation_segment_text(
            UID,
            'one',
            legacy_conversation_segment_id('one', 0),
            'Qorbi plans a synthetic workshop.',
            firestore_client=store,
        )
        == 'ok'
    )
    candidate = conversations.encode_conversation_for_write(UID, seen(), 'enhanced')
    conversations._reapply_current_manual_assignments(UID, candidate, store.rows[path])
    assert candidate['transcript_segments'] == before['transcript_segments']
    assert candidate['transcript_segments_compressed'] == before['transcript_segments_compressed']
    store.rows[path].update(candidate)
    assert seen()['transcript_segments'][0]['text'].startswith('Qorbi')
    assert (
        conversations.decode_transcript_segments_verified(UID, store.rows[path]['transcript_segments'], True)
        == captured
    )


def test_translation_binds_to_corrected_speech_and_undo_hides_stale_translation(store, monkeypatch):
    seen, raw = setup(store, monkeypatch)
    tools.apply_edit(UID, correction(), {'conversations/one': seen()}, authority='user')
    corrected = seen()['transcript_segments'][0]['text']
    materialized = conversations.materialize_translation(
        UID, 'one', 'segment-one', corrected, 'xx', 'Synthetic translated corrected speech', firestore_client=store
    )
    assert materialized['text'] == corrected and materialized['original_text'].startswith('Qorby')
    assert seen()['transcript_segments'][0]['translations'][0]['text'] == 'Synthetic translated corrected speech'
    journal = next(
        review_store.decode_doc(UID, row)['change']
        for path, row in store.rows.items()
        if path[2:3] == ('review_changes',)
    )
    review_changes.set_undone(UID, journal['change_id'], True)
    assert not seen()['transcript_segments'][0]['translations']
    captured = conversations.decode_transcript_segments_verified(
        UID, store.rows[('users', UID, 'conversations', 'one')]['transcript_segments'], True
    )
    assert captured[0]['text'].startswith('Qorby')


def test_shared_authority_requires_dream_verification_but_user_applies_with_undo(store, monkeypatch):
    seen, raw = setup(store, monkeypatch)
    item = asyncio.run(stage(UID, correction(), {'conversations/one': seen()}, authority='user'))
    assert store.rows[('users', UID, 'conversations', 'one')] == raw
    with pytest.raises(ValueError, match='agent_verification_required'):
        apply_staged(UID, item, authority='dream')
    assert apply_staged(UID, item, authority='user') == 'applied'
    entry = review_store.decode_doc(UID, store.rows[('users', UID, 'transcript_corrections', 'one')])['source'][0]
    assert entry['source'] == 'user'
    review_changes.set_undone(UID, entry['change_id'], True)
    assert seen()['transcript_segments'][0]['text'].startswith('Qorby plans')


def test_user_request_updates_populated_title_with_review_disabled_and_keeps_undo(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'off')
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'false')
    operation = correction(
        kind='title', target='conversations/one', before='Qorby workshop', after='Owner chosen title'
    )
    item = asyncio.run(stage(UID, operation, {'conversations/one': seen()}, authority='user'))
    assert apply_staged(UID, item, authority='user') == 'applied'
    assert seen()['structured']['title'] == 'Owner chosen title'
    journal = next(row for path, row in store.rows.items() if path[2:3] == ('review_changes',))
    change = review_store.decode_doc(UID, journal)['change']
    assert change['before'] == 'Qorby workshop' and change['after'] == 'Owner chosen title'
    review_changes.set_undone(UID, change['change_id'], True)
    assert seen()['structured']['title'] == 'Qorby workshop'
    with pytest.raises(review_store.ReviewConflict, match='review_surface_disabled'):
        review_store.require_enabled(UID)


def test_user_authority_does_not_grant_review_access_to_another_owner(monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'off')
    with review_store.user_request_authority(UID):
        review_store.require_enabled(UID)
        with pytest.raises(review_store.ReviewConflict, match='review_surface_disabled'):
            review_store.require_enabled('synthetic-other-owner')
        with pytest.raises(review_store.ReviewConflict, match='review_surface_disabled'):
            review_store.require_enabled()
    with pytest.raises(review_store.ReviewConflict, match='review_surface_disabled'):
        review_store.require_enabled(UID)


@pytest.mark.asyncio
async def test_immediate_user_edits_still_obey_the_session_edit_cap(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    session = Session(
        UID,
        source=None,
        limits=SessionLimits(edits=1),
        seed={},
        authority='user',
        records={'conversations/one': seen()},
    )
    first = correction(kind='title', target='conversations/one', before='Qorby workshop', after='Owner title')
    assert (await session.propose(first))['status'] == 'applied'
    session.records['conversations/one'] = seen()
    second = first.model_copy(update={'before': 'Owner title', 'after': 'Another owner title'})
    with pytest.raises(ValueError, match='agent_edit_cap'):
        await session.propose(second)
    assert seen()['structured']['title'] == 'Owner title'


def test_original_replacement_blocks_overlay_undo(store, monkeypatch):
    seen, raw = setup(store, monkeypatch)
    tools.apply_edit(UID, correction(), {'conversations/one': seen()})
    entry = review_store.decode_doc(UID, store.rows[('users', UID, 'transcript_corrections', 'one')])['source'][0]
    replacement = {'transcript_segments': [{'id': 'segment-one', 'text': 'Different speech', 'start': 0, 'end': 5}]}
    store.rows[('users', UID, 'conversations', 'one')].update(
        conversations.encode_conversation_for_write(UID, replacement, 'enhanced')
    )
    with pytest.raises(review_store.ReviewConflict, match='Original speech changed'):
        review_changes.set_undone(UID, entry['change_id'], True)


def test_legacy_in_place_receipt_stays_undoable_after_dependent_overlay_is_undone(store, monkeypatch):
    from datetime import datetime, timezone
    from models.review import ReviewChange
    from database.review_changes import AgentEdit

    seen, _ = setup(store, monkeypatch)
    path = ('users', UID, 'conversations', 'one')
    speech = [{'id': 'segment-one', 'start': 0, 'end': 5, 'text': 'Qorby plans. Qorbix is the correct spelling.'}]
    store.rows[path].update(
        conversations.encode_conversation_for_write(UID, {'transcript_segments': speech}, 'enhanced')
    )
    original = deepcopy(store.rows[path]['transcript_segments'])
    historical = deepcopy(speech)
    historical[0]['text'] = historical[0]['text'].replace('Qorby', 'Qorbi')
    encoded = conversations.encode_conversation_for_write(UID, {'transcript_segments': historical}, 'enhanced')
    legacy = ReviewChange(
        change_id='synthetic-old-receipt',
        kind='rename',
        title='Legacy correction',
        created_at=datetime.now(timezone.utc),
    )
    review_changes.record_agent_change(
        UID,
        legacy,
        [
            AgentEdit(
                collection='conversations',
                document_id='one',
                patch={'transcript_segments': encoded['transcript_segments']},
            )
        ],
        edit_key='synthetic-legacy-key',
    )
    tools.apply_edit(UID, correction(before='Qorbi', after='Qorbix'), {'conversations/one': seen()}, authority='user')
    overlay = review_store.decode_doc(UID, store.rows[('users', UID, 'transcript_corrections', 'one')])['source'][0]
    with pytest.raises(review_store.ReviewConflict, match='dependent newer correction'):
        review_changes.set_undone(UID, legacy.change_id, True)
    review_changes.set_undone(UID, overlay['change_id'], True)
    review_changes.set_undone(UID, legacy.change_id, True)
    assert store.rows[path]['transcript_segments'] == original


def test_manual_edit_keeps_capture_and_restores_projection_invalidations(store, monkeypatch):
    seen, original = setup(store, monkeypatch)
    raw = store.rows[('users', UID, 'conversations', 'one')]
    raw['client_processing'] = {'synthetic': True}
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'off')
    assert (
        conversations.update_conversation_segment_text(
            UID, 'one', 'segment-one', 'Owner corrected synthetic workshop text.', firestore_client=store
        )
        == 'ok'
    )
    assert raw['transcript_segments'] == original['transcript_segments']
    assert 'client_processing' not in raw
    assert seen()['transcript_segments'][0]['text'] == 'Owner corrected synthetic workshop text.'
    journal = next(row for path, row in store.rows.items() if path[2:3] == ('review_changes',))
    assert 'Owner corrected' not in str(journal)
    change_id = review_store.decode_doc(UID, journal)['change']['change_id']
    first = review_changes.set_undone(UID, change_id, True)
    assert review_changes.set_undone(UID, change_id, True) == first
    assert raw['client_processing'] == {'synthetic': True}
    assert 'has_user_transcript_corrections' not in raw
    assert seen()['transcript_segments'][0]['text'].startswith('Qorby')
    review_changes.set_undone(UID, change_id, False)
    assert seen()['transcript_segments'][0]['text'] == 'Owner corrected synthetic workshop text.'


def entries(store):
    return review_store.decode_doc(UID, store.rows[('users', UID, 'transcript_corrections', 'one')])['source']


def gain_earlier_speech(store, *, seconds=7.3):
    """What the card builder writes when a finished conversation gains words from before its first line."""
    row = store.rows[('users', UID, 'conversations', 'one')]
    kept = conversations.decode_transcript_segments_verified(UID, row['transcript_segments'], True)
    lines = [{'id': f'earlier-{seconds}', 'start': 0.0, 'end': 2.0, 'text': 'Qorby is here first.'}]
    lines += [{**line, 'start': line['start'] + seconds, 'end': line['end'] + seconds} for line in kept]
    row.update(conversations.encode_conversation_for_write(UID, {'transcript_segments': lines}, 'enhanced'))


def manual(store, text, line='segment-one'):
    return conversations.update_conversation_segment_text(UID, 'one', line, text, firestore_client=store)


@pytest.mark.parametrize('authority', ['person', 'dream'])
def test_a_correction_stays_on_its_line_when_the_conversation_gains_earlier_speech(store, monkeypatch, authority):
    seen, raw = setup(store, monkeypatch)
    if authority == 'person':
        assert manual(store, 'Qorbi plans, corrected by hand.') == 'ok'
    else:
        tools.apply_edit(UID, correction(), {'conversations/one': seen()}, authority='dream')
    corrected = seen()['transcript_segments'][0]['text']
    gain_earlier_speech(store)

    assert [line['text'] for line in seen()['transcript_segments']] == ['Qorby is here first.', corrected]

    review_changes.set_undone(UID, entries(store)[0]['change_id'], True)
    assert seen()['transcript_segments'][1]['text'].startswith('Qorby plans')
    review_changes.set_undone(UID, entries(store)[0]['change_id'], False)
    assert seen()['transcript_segments'][1]['text'] == corrected


def test_a_moved_line_can_be_corrected_again_and_undone_in_order(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    assert manual(store, 'First correction.') == 'ok'
    gain_earlier_speech(store)
    assert manual(store, 'Second correction.') == 'ok'
    assert manual(store, 'The new line, corrected.', line='earlier-7.3') == 'ok'
    gain_earlier_speech(store, seconds=0.1)
    texts = [line['text'] for line in seen()['transcript_segments']]
    assert texts == ['Qorby is here first.', 'The new line, corrected.', 'Second correction.']

    first, second, other = entries(store)
    assert second['depends_on'] == [first['change_id']] and other['depends_on'] == []
    for change in (other, second, first):
        review_changes.set_undone(UID, change['change_id'], True)
    texts = [line['text'] for line in seen()['transcript_segments']]
    assert texts[1] == 'Qorby is here first.' and texts[2].startswith('Qorby plans')


def test_a_newer_correction_of_a_moved_line_stops_the_undo_of_the_first(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    tools.apply_edit(UID, correction(), {'conversations/one': seen()}, authority='dream')
    gain_earlier_speech(store)
    corrected = seen()
    tools.apply_edit(
        UID, correction(before='Qorbi', after='Qorbix'), {'conversations/one': corrected}, authority='dream'
    )
    first, second = entries(store)
    assert (first['segment_index'], second['segment_index']) == (0, 1)
    with pytest.raises(review_store.ReviewConflict, match='newer'):
        review_changes.set_undone(UID, first['change_id'], True)


def test_undo_of_a_moved_line_still_refuses_other_speech(store, monkeypatch):
    setup(store, monkeypatch)
    assert manual(store, 'Corrected by hand.') == 'ok'
    gain_earlier_speech(store)
    row = store.rows[('users', UID, 'conversations', 'one')]
    lines = conversations.decode_transcript_segments_verified(UID, row['transcript_segments'], True)
    lines[1]['text'] = 'Other speech'
    row.update(conversations.encode_conversation_for_write(UID, {'transcript_segments': lines}, 'enhanced'))
    with pytest.raises(review_store.ReviewConflict, match='Original speech changed'):
        review_changes.set_undone(UID, entries(store)[0]['change_id'], True)


@pytest.mark.parametrize('ids', [('twin', 'twin'), (None, None)], ids=['two-lines-one-id', 'lines-without-ids'])
def test_a_line_its_id_cannot_name_is_found_by_place_and_start(ids):
    lines = [{'id': sid, 'start': at, 'end': at + 5, 'text': 'Same words'} for sid, at in zip(ids, (0, 5))]
    entry = {
        'undone': False,
        'segment_index': 1,
        'segment_id': ids[1],
        'start': 5,
        'before': 'Same words',
        'after': 'Corrected',
        'kind': 'transcript',
    }
    assert [line['text'] for line in transcripts.apply_entries(lines, [entry])] == ['Same words', 'Corrected']
    with pytest.raises(review_store.ReviewConflict, match='anchor changed'):  # no place from the end, as in Go
        transcripts.apply_entries(lines, [{**entry, 'segment_index': -1}])
    with pytest.raises(review_store.ReviewConflict, match='anchor changed'):
        transcripts.apply_entries([{**line, 'start': line['start'] + 1} for line in lines], [entry])
    # The line before it is gone, so its place is too.
    with pytest.raises(review_store.ReviewConflict, match='anchor changed'):
        transcripts.apply_entries([{**lines[1], 'id': None}], [{**entry, 'segment_id': None}])


@pytest.mark.parametrize(
    'line, segment_id',
    [
        ({'id': None, 'start': 1, 'end': 6, 'text': 'Same words'}, None),
        ({'id': 'one', 'start': 0, 'end': 5, 'text': 'Other words'}, 'one'),
    ],
    ids=['moved-without-an-id', 'other-words-under-the-id'],
)
def test_a_correction_refuses_a_line_it_cannot_be_sure_of(line, segment_id):
    entry = {'undone': False, 'segment_index': 0, 'segment_id': segment_id, 'start': 0, 'kind': 'transcript'}
    with pytest.raises(review_store.ReviewConflict):
        transcripts.apply_entries([line], [{**entry, 'before': 'Same words', 'after': 'Corrected'}])


def test_two_lines_with_one_id_keep_their_corrections_apart(store, monkeypatch):
    setup(store, monkeypatch)
    row = store.rows[('users', UID, 'conversations', 'one')]
    twins = [
        {'id': 'twin', 'start': at, 'end': at + 5, 'text': text} for at, text in ((0, 'Hello.'), (5, 'Qorby said.'))
    ]
    row.update(conversations.encode_conversation_for_write(UID, {'transcript_segments': twins}, 'enhanced'))

    def seen():
        return conversations.prepare_conversation_for_read(row, UID)

    monkeypatch.setattr(tools, 'proposal_record', lambda uid, ref, snapshot: seen())
    assert manual(store, 'Hello there.', line='twin') == 'ok'
    tools.apply_edit(UID, correction('conversations/one'), {'conversations/one': seen()}, authority='user')
    first, second = entries(store)
    assert (first['segment_index'], second['segment_index'], second['depends_on']) == (0, 1, [])
    assert [line['text'] for line in seen()['transcript_segments']] == ['Hello there.', 'Qorbi said.']
    review_changes.set_undone(UID, first['change_id'], True)
    assert [line['text'] for line in seen()['transcript_segments']] == ['Hello.', 'Qorbi said.']


def test_undo_of_an_old_edit_in_the_speech_sees_a_newer_correction_that_moved(store, monkeypatch):
    from datetime import datetime, timezone
    from models.review import ReviewChange
    from database.review_changes import AgentEdit

    setup(store, monkeypatch)
    assert manual(store, 'Qorbix plans, corrected by hand.') == 'ok'
    gain_earlier_speech(store)
    row = store.rows[('users', UID, 'conversations', 'one')]
    before = deepcopy(row['transcript_segments'])
    lines = conversations.decode_transcript_segments_verified(UID, before, True)
    lines[1]['text'] = lines[1]['text'].replace('invented', 'other')
    edited = conversations.encode_conversation_for_write(UID, {'transcript_segments': lines}, 'enhanced')
    old = ReviewChange(change_id='old', kind='rename', title='Old edit', created_at=datetime.now(timezone.utc))
    patch = {'transcript_segments': edited['transcript_segments']}
    review_changes.record_agent_change(
        UID, old, [AgentEdit(collection='conversations', document_id='one', patch=patch)], edit_key='old-key'
    )
    with pytest.raises(review_store.ReviewConflict, match='dependent newer correction'):
        review_changes.set_undone(UID, 'old', True)


def test_a_line_named_only_by_its_segment_id_is_followed():
    entry = {
        'undone': False,
        'segment_index': 0,
        'segment_id': 'old',
        'start': 0.0,
        'before': 'Qorby',
        'after': 'Corby',
        'kind': 'transcript',
    }
    lines = [{'start': 0.0, 'end': 2.0, 'text': 'x'}, {'segment_id': 'old', 'start': 7.0, 'end': 9.0, 'text': 'Qorby'}]
    assert [line['text'] for line in transcripts.apply_entries(lines, [entry])] == ['x', 'Corby']


def test_a_line_without_times_answers_with_a_conflict_not_an_error():
    line = {'id': 'one', 'start': 7.0, 'end': 9.0, 'text': 'x'}
    row = conversations.encode_conversation_for_write(UID, {'transcript_segments': [line]}, 'enhanced')
    was = {'segment_id': 'one', 'segment_index': 0, 'start': None}
    assert transcripts.original_fingerprint(UID, row, corrections=[was]) == transcripts.original_fingerprint(UID, row)


def test_the_reprocess_guard_follows_a_moved_line():
    moved = [{'id': sid, 'start': at, 'end': at + 1, 'text': sid} for at, sid in enumerate(('earlier', 'one', 'two'))]
    entry = {'segment_index': 0, 'segment_id': 'one', 'undone': False}
    assert transcripts.preserves_correction_anchors(moved, [{**moved[0], 'text': 'x'}, *moved[1:]], [entry])
    assert not transcripts.preserves_correction_anchors(moved, [moved[0], {**moved[1], 'text': 'x'}], [entry])
