"""Verify generation, reconnect and grouping against current loopback disclosure evidence."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database._client import get_firestore_client
from database import capture_groups, conversations, listen_continuations, transcript_multipart, transcript_pointer
from database.conversation_effect_fence import ConversationEffectSourceChanged
from database.conversation_markers import ConversationMarkersUnavailable
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.integration.test_smart_merge_deleted_marker_emulator import EARLIER, NEWER, pair
from tests.integration.test_v3_multipart_transcript_firestore import encode_fixture, turn
from tests.unit.test_knowledge_ledger_prompt import _row
from utils import ai_profile_refresh
from utils.conversations import generation_disclosure, process_conversation as process, recap_cards, teaching_placement
from utils.conversations.factory import deserialize_conversation
from utils.llms import memory as prompt_memory

pytestmark = pytest.mark.integration


def source(pair, cid):
    row = pair.read(cid)
    start = row['started_at']
    end = row['finished_at']
    key = 'source-' + cid
    pair.row(key).set(
        dict(
            id=key,
            started_at=start,
            finished_at=end,
            recording=True,
            claims=[dict(conversation_id=cid, start=start, end=end)],
        )
    )
    pair.row(cid).update({'v3_recording_ids': [key], 'v3_derived': True})
    return key


@pytest.mark.parametrize('change', ['deleted_spans', 'send_blocked_spans', 'v3_audio_erased', 'marker'])
def test_disclosure_changes_before_dispatch(pair, monkeypatch, change):
    item = deserialize_conversation(pair.read(NEWER))
    fired = Mock()
    monkeypatch.setattr(process.v3_policy, 'full_notes', fired)
    with generation_disclosure.processing_pass():
        assert generation_disclosure.conversation_allowed(pair.uid, item)
        guard = process._memory_model_dispatch_guard(
            pair.uid, get_firestore_client(), process.UndeletedConversation(NEWER), fired, conversation=item
        )
        if change == 'marker':
            pair.mark_deleted(NEWER)
        else:
            pair.row(NEWER).update(
                {
                    change: (
                        True
                        if change == 'v3_audio_erased'
                        else [dict(start=item.started_at, end=item.finished_at, conversation_id='removed')]
                    )
                }
            )
        with pytest.raises(ConversationEffectSourceChanged):
            process.get_structured(pair.uid, 'en', item, conversation_id=NEWER)
        with pytest.raises(ConversationEffectSourceChanged):
            guard()
        fired.assert_not_called()


@pytest.mark.parametrize('scope', ['sync', 'card'])
def test_processing_evidence_reused_only_within_pass(pair, scope):
    if scope == 'card':
        key = source(pair, NEWER)
    else:
        sync(pair, NEWER)
    item = deserialize_conversation(pair.read(NEWER))
    with generation_disclosure.processing_pass():
        assert not process._deleted(pair.uid, item)
        before = snapshot_reads()
        for _ in range(3):
            assert generation_disclosure.conversation_allowed(pair.uid, item)
        assert delta_reads(before).reads == 0
    if scope == 'card':
        pair.row(key).delete()
    else:
        corrupt(pair, NEWER)
    with generation_disclosure.processing_pass(), pytest.raises(ConversationMarkersUnavailable):
        process._deleted(pair.uid, item)


def sync(pair, cid):
    lines = [dict(s, speaker_id_scope='sync:fixture') for s in pair.read(cid)['transcript_segments']]
    pair.row(cid).update({'transcript_segments_compressed': False, 'transcript_segments': lines})


def corrupt(pair, cid):
    start = pair.read(cid)['started_at']
    end = start + timedelta(seconds=15)
    pair.row('broken').set(
        dict(
            started_at=start,
            finished_at=end,
            recording=True,
            deleted_spans=[dict(start=start, end=end, conversation_id='gone')],
            transcript_segments_compressed=True,
            transcript_segments=b'broken',
        )
    )


def test_a_bad_cut_cannot_hide_other_sync_windows(pair):
    rows = []
    for n in range(50):
        cid = f'window-{n}'
        pair.add(cid, 60 * n, status='completed', structured={'title': cid})
        sync(pair, cid)
        rows.append(pair.read(cid))
    corrupt(pair, rows[0]['id'])
    before = snapshot_reads()
    visible = generation_disclosure.context(pair.uid, rows)
    assert visible == rows[1:]
    assert delta_reads(before).reads <= 3


@pytest.mark.parametrize('count', [10, 50, 300])
def test_clean_cached_prompt_and_profile_read_ceiling(pair, monkeypatch, count):
    facts, tasks = [], []
    for n in range(count):
        cid = f'fact-{n}'
        pair.add(cid, n, status='completed', structured={})
        facts.append(_row(cid, conversation_id=cid, content='Remember this', ledger_schema_version=None))
        tasks.append(dict(description='Do this', conversation_id=cid))
    monkeypatch.setitem(prompt_memory._prompt_data_cache, pair.uid, ('Owner', [], [], facts))
    # Marker and Boolean probes, two span fields, two redirects and six withdrawal fields.
    for _ in range(2):
        before = snapshot_reads()
        assert prompt_memory.get_prompt_memories(pair.uid)[1].count('Remember this') == count
        assert delta_reads(before).reads <= 12
    if count == 50:
        monkeypatch.setattr(ai_profile_refresh.action_items_db, 'get_action_items', lambda *a, **k: tasks)
        before = snapshot_reads()
        assert len(ai_profile_refresh._tasks(pair.uid)) == count
        assert delta_reads(before).reads <= 12
    pair.mark_deleted('fact-0')
    assert prompt_memory.get_prompt_memories(pair.uid)[1].count('Remember this') == count - 1


@pytest.mark.parametrize('state', ['missing', 'is_locked', 'processing_deferred', 'marker', 'cut'])
def test_released_fact_and_typed_fact_have_independent_authority(pair, monkeypatch, state):
    if state == 'missing':
        pair.row(NEWER).delete()
    elif state == 'marker':
        pair.mark_deleted(NEWER)
    elif state == 'cut':
        pair.row(NEWER).update({'send_blocked_spans': [{}]})
    else:
        pair.row(NEWER).update({state: True})
    fact = _row('fact', conversation_id=NEWER, content='Generated', ledger_schema_version=None)
    typed = fact.model_copy(update={'manually_added': True, 'content': 'Owner typed'})
    monkeypatch.setitem(prompt_memory._prompt_data_cache, pair.uid, ('Owner', [], [typed], [fact]))
    rendered = prompt_memory.get_prompt_memories(pair.uid)[1]
    assert 'Owner typed' in rendered
    assert ('Generated' in rendered) == (state not in ('marker', 'cut'))


@pytest.mark.parametrize('kind', ['claimed', 'sync'])
def test_live_pointer_survives_an_existing_card(pair, kind):
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=1)
    claim = dict(conversation_id='card', start=start, end=now)
    pair.row(NEWER).update(
        dict(
            status='in_progress',
            started_at=start,
            finished_at=now,
            recorded_start=start,
            recorded_end=now,
            recording=True,
            claims=[claim] if kind == 'claimed' else [],
            has_sync_speech=kind == 'sync',
        )
    )
    if kind == 'sync':
        sync(pair, NEWER)
    link = dict(conversation_id=NEWER, recording_session_id='current')
    pair.user.collection('recording_sessions').document('origin').set(
        dict(uid=pair.uid, recording_session_id='origin', live_continuation=link)
    )

    def resume():
        return listen_continuations.resolve_live_continuation(
            pair.uid, 'origin', source='omi', device_id='pendant', now=now, timeout=120
        )[0]

    assert resume() == link
    pair.row(NEWER).update({'send_blocked_spans': [claim]})
    assert resume() is None


@pytest.mark.parametrize('state', ['locked', 'cards', 'erased'])
def test_group_keeps_each_card_and_its_entitlement(pair, state):
    pair.row(NEWER).update({'status': 'completed', 'is_locked': state == 'locked'})
    if state != 'locked':
        source(pair, EARLIER)
        key = source(pair, NEWER)
        if state == 'erased':
            pair.row(key).update({'v3_audio_erased': True})
    prints = {cid: conversations.get_conversation_for_capture_check(pair.uid, cid)[1] for cid in (EARLIER, NEWER)}
    result = capture_groups.join_capture_group(pair.uid, EARLIER, NEWER, {'shared': 1}, expected_fingerprints=prints)
    assert bool(result) == (state != 'erased')
    assert pair.read(NEWER)['is_locked'] == (state == 'locked')


def test_multipart_memory_and_recap_cannot_outlive_removal(pair, monkeypatch):
    part = encode_fixture(pair.uid, [turn(0)])['transcript_segments']
    key = transcript_multipart.part_id(part)
    child = pair.row(EARLIER).collection(transcript_multipart.COLLECTION).document(key)
    child.set({'blob': part})
    manifest = dict(
        format=transcript_multipart.FORMAT,
        conversation_id=EARLIER,
        parts=[key],
        tail=encode_fixture(pair.uid, [turn(10)])['transcript_segments'],
    )
    pair.row(EARLIER).update({'transcript_segments': manifest, 'transcript_segments_compressed': True})
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: get_firestore_client())
    fact = _row('fact', conversation_id=EARLIER, content='From parts', ledger_schema_version=None)
    monkeypatch.setitem(prompt_memory._prompt_data_cache, pair.uid, ('Owner', [], [], [fact]))
    assert 'From parts' in prompt_memory.get_prompt_memories(pair.uid)[1]
    row = pair.read(EARLIER)
    assert recap_cards.app_cards(pair.uid, [row])
    child.delete()
    transcript_pointer.clear_memo()
    assert 'From parts' not in prompt_memory.get_prompt_memories(pair.uid)[1]
    pair.mark_deleted(EARLIER)
    assert not recap_cards.app_cards(pair.uid, [row])
    with pytest.raises(RuntimeError):
        teaching_placement.require_same_source(pair.uid, EARLIER, row)
