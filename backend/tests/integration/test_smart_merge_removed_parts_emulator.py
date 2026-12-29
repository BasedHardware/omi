"""Automatic joins on a loopback Firestore emulator."""

import asyncio

import pytest

from tests.integration.test_smart_merge_deleted_marker_emulator import (
    BOTH,
    EARLIER,
    NEWER,
    ConversationAbsorbed,
    ProcessingTrigger,
    pair,
    smart_merge,
)


def finish(pair, early):
    if early:
        try:
            pair.finish()
        except ConversationAbsorbed:
            return True
        return False
    return asyncio.run(
        smart_merge.smart_merge_step(
            pair.uid, NEWER, pair.stored()[NEWER], trigger=ProcessingTrigger.CAPTURE_END, owner='finish'
        )
    )


@pytest.mark.parametrize('early', [True, False])
@pytest.mark.parametrize('cid', BOTH)
@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('stage', ['offer', 'write'])
def test_join_boundary(pair, monkeypatch, early, cid, field, stage):
    if not early:
        monkeypatch.setenv('CONVERSATION_MERGE_BEFORE_PROCESSING', 'false')
        pair.row(NEWER).update({'status': 'completed', 'structured': {'title': 'Notes'}})
    before = {}
    mark = {field: [{'conversation_id': 'part'}]}

    def apply_mark():
        pair.row(cid).update(mark)
        before.update(pair.stored())
        assert before[cid][field] == mark[field]

    if stage == 'offer':
        apply_mark()
    else:
        pair.on_ask = apply_mark
    assert not finish(pair, early)
    assert not finish(pair, early)
    assert pair.asked == int(stage == 'write')
    after = pair.stored()
    if stage == 'write':
        assert after[NEWER].pop('smart_merge_decision')['decision'] == 'kept'
        # The decision write advances the Home projection version.
        for rows in (before, after):
            rows[NEWER].pop('home_source_version', None)
    assert after == before
    assert not pair.user.collection('smart_merge_audit').document(NEWER).get().exists


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_projected_predecessor_precedes_refresh(pair, monkeypatch, field):
    pair.row(EARLIER).update({'smart_merge': {'revision': 1}, field: [{}]})
    refreshes = []
    monkeypatch.setattr(smart_merge, 'refresh_survivor', lambda *a, **kw: refreshes.append(a))
    assert not finish(pair, True)
    assert not refreshes and not pair.asked


@pytest.mark.parametrize('cid', BOTH)
@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_redelivery_between_decision_and_commit(pair, monkeypatch, cid, field):
    def pause(*args, **kwargs):
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(smart_merge, '_absorb', pause)
        with pytest.raises(InterruptedError):
            pair.finish()
    assert pair.stored()[NEWER]['smart_merge_decision']['decision'] == 'merged'
    pair.row(cid).update({field: [{}]})
    before = pair.stored()
    pair.finish()
    assert pair.asked == 1 and pair.stored() == before


@pytest.mark.parametrize('cid', BOTH)
def test_check_precedes_transcript_resolution(pair, monkeypatch, cid):
    db = smart_merge.conversations_db
    pair.row(cid).update({'deleted_spans': [{}], 'transcript_segments': {'pointer': 'fixture'}})
    calls = []
    monkeypatch.setattr(db, 'decode_transcript_segments_blob', lambda *a, **kw: calls.append(a))
    assert not finish(pair, False)
    assert not calls and not pair.asked


@pytest.mark.parametrize('stage', ['offer', 'write'])
@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_prior_part_with_flatten_off(pair, monkeypatch, stage, field):
    monkeypatch.setenv('CONVERSATION_SMART_MERGE_FLATTEN_ENABLED', 'off')
    pair.row(EARLIER).update({'sync_merged_from': ['part']})
    part = pair.row('part')
    part.set({'sync_merged_into': EARLIER, 'deleted': True, 'discarded': True})

    def mark():
        part.update({field: [{}]})

    if stage == 'offer':
        mark()
    else:
        pair.on_ask = mark
    assert not finish(pair, True)
    assert pair.asked == int(stage == 'write')
    assert not pair.stored()[NEWER].get('sync_merged_into')
    assert not pair.user.collection('smart_merge_audit').document(NEWER).get().exists


def test_projected_ancestry_precedes_refresh(pair, monkeypatch):
    pair.row('part').set({'deleted': True, 'discarded': True, 'deleted_spans': [{}]})
    pair.row(EARLIER).update({'smart_merge': {'revision': 1}, 'sync_merged_from': ['part']})
    refreshes = []
    monkeypatch.setattr(smart_merge, 'refresh_survivor', lambda *a, **kw: refreshes.append(a))
    assert not finish(pair, True)
    assert not refreshes and not pair.asked
