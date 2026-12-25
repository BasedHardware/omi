"""Naming-tap simulator (``speakers/tapsim.py``): its whole-voice expansion matches the server's real
``recording_speakers.assign``, and each policy's counts on the synthetic fixtures."""

import pytest

from models.recording_speakers import RecordingSelection, RecordingSpeakerRequest, RecordingTappedLine, RecordingVoice
from testing.pipeline_lab.speakers import tapsim
from utils import recording_speakers as service


def _server_targets(monkeypatch, rows, row_id, segment, tapped=False):
    """What the real ``assign`` writes for one selected line with ``whole_recording``; Firestore stubbed out."""
    written = {}

    def commit(uid, cid, *, segment_ids, **kwargs):
        written.setdefault(cid, set()).update(segment_ids)
        return {'id': cid}, segment_ids, None, None

    monkeypatch.setattr(service, 'members', lambda uid, cid, **kw: ([dict(r) for r in rows], 'complete'))
    monkeypatch.setattr(service, '_current_conversation', lambda uid, cid: next(r for r in rows if r['id'] == cid))
    monkeypatch.setattr(service, 'manual_assignment', lambda *a, **kw: None)
    monkeypatch.setattr(service, 'commit_manual_assignment', commit)
    monkeypatch.setattr(service, 'check_budget', lambda *a, **kw: None)
    monkeypatch.setattr(service, 'record_fallback', lambda **kw: None)
    scope = segment.get('speaker_id_scope')
    selection = RecordingSelection(
        conversation_id=row_id,
        segment_ids=[segment['id']],
        speaker_id=segment.get('speaker_id'),
        voice=RecordingVoice(speaker_id_scope=scope, stream_speaker=segment['speaker']) if scope else None,
    )
    body = RecordingSpeakerRequest(
        person_id='p-x',
        whole_recording=True,
        use_for_speech_training=False,
        selections=[selection],
        tapped_line=RecordingTappedLine(conversation_id=row_id, segment_id=segment['id']) if tapped else None,
    )
    service.assign('u', row_id, body, None)
    return {(cid, sid) for cid, ids in written.items() for sid in ids}


CASES = [
    (recording['key'], row['id'], segment['id'])
    for recording in tapsim.fixtures()
    for row in recording['rows']
    for segment in row['transcript_segments']
]


@pytest.mark.parametrize('tapped', [False, True], ids=['released', 'tapped_line'])
@pytest.mark.parametrize('key,row_id,segment_id', CASES)
def test_expansion_matches_the_real_server_edit(monkeypatch, key, row_id, segment_id, tapped):
    recording = next(r for r in tapsim.fixtures() if r['key'] == key)
    rows = recording['rows']
    segment = next(s for r in rows if r['id'] == row_id for s in r['transcript_segments'] if s['id'] == segment_id)
    assert set(tapsim.expand(rows, row_id, segment_id, 'p-x')) == _server_targets(
        monkeypatch, rows, row_id, segment, tapped
    )


def _card(key, policy):
    return tapsim.simulate(next(r for r in tapsim.fixtures() if r['key'] == key), policy)


def test_clean_voice_names_everything_under_both_voice_policies():
    assert _card('clean_single_voice', 'line')['residual_unnamed_words'] == 10
    for policy in ('voice', 'voice_guarded'):
        card = _card('clean_single_voice', policy)
        assert (card['correct_named_words_added'], card['wrong_name_words'], card['residual_unnamed_words']) == (
            20,
            0,
            0,
        )


def test_guard_cannot_see_a_merged_cluster():
    # Two people in one unnamed voice: every sibling looks safe, so the guard spreads the wrong name too.
    for policy in ('voice', 'voice_guarded'):
        assert _card('merged_two_people', policy)['wrong_name_words'] == 20
    assert _card('merged_two_people', 'line')['wrong_name_words'] == 0


@pytest.mark.parametrize('key', ['partially_named_voice', 'voice_mixes_wearer', 'legacy_unscoped_reused_id'])
def test_server_keeps_labels_where_whole_voice_meets_a_named_line(key):
    # The server skips lines named to someone else or the wearer, so whole voice no longer overwrites them;
    # the client guard still falls back to the tapped line there.
    voice, guarded, line = (_card(key, p) for p in ('voice', 'voice_guarded', 'line'))
    assert voice['overwritten_labels'] == 0 and voice['overwritten_correct_labels'] == 0
    assert guarded['fallbacks'] == 1 and guarded['overwritten_labels'] == 0 and guarded['wrong_name_words'] == 0
    assert {**guarded, 'fallbacks': 0} == line


def test_partially_named_voice_keeps_a_named_sibling_row_outside_the_preview():
    assert _card('partially_named_voice', 'voice')['overwritten_correct_labels'] == 0


def test_split_person_needs_one_tap_per_voice():
    for policy in tapsim.POLICIES:
        assert _card('one_person_four_voices', policy)['taps'] == 4
    assert _card('one_person_four_voices', 'line')['residual_unnamed_true_speakers'] == 1
    assert _card('one_person_four_voices', 'voice_guarded')['residual_unnamed_true_speakers'] == 0


def test_unplaced_and_gap_lines_are_never_reached():
    for policy in tapsim.POLICIES:
        card = _card('unplaced_gap_lines', policy)
        assert card['wrong_name_words'] == 0 and card['residual_unnamed_words'] >= 20


def test_public_corpus_is_clean_under_every_policy_and_the_table_renders():
    table = tapsim.scorecard(tapsim.corpus_recordings('public-libri'))
    for policy in tapsim.POLICIES:
        assert table['pooled'][policy]['wrong_name_words'] == 0
        assert table['pooled'][policy]['overwritten_labels'] == 0
    assert table['pooled']['voice_guarded']['residual_unnamed_words'] == 0
    assert 'voice_guarded' in tapsim.render(table)
