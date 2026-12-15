"""Card cleanup for conversations v3: short recognizer loops, sparse script noise on Home, stale inherited notes,
media named by the outline, and no follow-ups on dictation to an agent.

Synthetic rows only; no model calls or customer fixtures.
"""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations import admission, followups_section
from utils.conversations.v3 import outline, planner, pre_filter, visibility

T0 = datetime(2026, 12, 13, 21, 31, tzinfo=timezone.utc)


def said(text, start, end, **extra):
    return {'text': text, 'start': start, 'end': end, 'is_user': False, 'speaker': 'SPEAKER_00', **extra}


def other(text, start, end, **extra):
    # Speaker resolution positively proved this is not the wearer.
    return said(text, start, end, speaker_identity_status='not_user', **extra)


# --- c. one- and two-word recognizer loops ---------------------------------------------------------------------------


def takk_card(speaker=said):
    # The 12-13 shape: eleven minutes of "Takk." in seventeen segments, a laugh and an "Okay." in between.
    segments = [speaker('Takk. ' * 10 + 'フフフ。 Takk. Okay. Takk.', 0.0, 40.0)]
    segments += [speaker('Takk.', 40.0 + 40 * i, 42.0 + 40 * i) for i in range(14)]
    segments += [speaker('Takk. Okay.', 620.0, 625.0), speaker('Takk. Takk.', 680.0, 690.0)]
    return segments


def test_non_owner_long_run_of_a_one_word_clause_keeps_one_copy():
    kept, removed = pre_filter.collapse_segments(takk_card(other))
    assert [s['text'] for s in kept] == ['Takk. フフフ。 Takk. Okay. Takk.', 'Takk.', 'Takk. Okay.', 'Takk. Takk.']
    assert removed == 22


@pytest.mark.parametrize('status', [None, 'unknown', 'ambiguous', 'no_match'])
def test_unresolved_short_loop_keeps_every_copy_in_the_projection(status):
    # It may be the wearer: an unresolved "No." eight times is kept word for word, in one segment or across eight.
    extra = {'speaker_identity_status': status} if status else {}
    across = [said('No.', i, i + 1, **extra) for i in range(8)]
    assert pre_filter.collapse_segments(across) == (across, 0)
    inside = [said('No. ' * 8, 0, 8, **extra)]
    assert pre_filter.collapse_segments(inside) == (inside, 0)
    takk = takk_card(lambda *args: said(*args, **extra))
    assert pre_filter.collapse_segments(takk) == (takk, 0)


def test_unspaced_script_backchannels_never_collapse():
    # A listener says はい through the wearer's turn: real Japanese speech.
    segments = [other('はい。', 2.0 * i, 2.0 * i + 1) for i in range(10)]
    kept, removed = pre_filter.collapse_segments(segments)
    assert (len(kept), removed) == (10, 0)


def test_non_owner_takk_card_leaves_home_as_a_fragment():
    kept, _ = pre_filter.collapse_segments(takk_card(other))
    row = card('takk', 690, kept)
    assert visibility.hide_fragments([row], {}) == ['takk']
    assert row['transcript_segments'] == kept  # Home only: hidden, not rewritten


@pytest.mark.parametrize('status', [None, 'unknown', 'ambiguous', 'no_match'])
def test_unresolved_short_loop_gets_no_home_discount(status):
    # It may be the wearer: neither the projection's collapse nor Home's fragment floor takes a copy away.
    extra = {'speaker_identity_status': status} if status else {}
    for segments in ([said('No.', i, i + 1, **extra) for i in range(8)], [said('No. ' * 8, 0, 8, **extra)]):
        row = card('no', 8, segments)
        assert visibility._fragment_words(row) == visibility._words(row) == 8
    takk = card('takk', 690, takk_card(lambda *args: said(*args, **extra)))
    assert visibility._fragment_words(takk) >= visibility.UNCERTAIN_FRAGMENT_WORDS  # only the フフフ island drops
    assert visibility.hide_fragments([takk], {}) == []


def test_no_match_short_loop_is_discounted_only_after_an_owner_comparison():
    # The projection's rule: ``no_match`` proves a non-owner only when a resolved receipt compared the voiceprint.
    row = card('takk', 690, takk_card(lambda *args: said(*args, speaker_identity_status='no_match')))
    assert visibility.hide_fragments([row], {}) == []
    row['speaker_resolution'] = {'status': 'resolved', 'owner_profile_compared': True}
    assert visibility.hide_fragments([row], {}) == ['takk']


def test_unresolved_takk_card_leaves_home_as_a_hollow_envelope():
    # The real 973da180 shape: eleven minutes, "Takk." forty times, speaker identity unresolved. No loop rule
    # touches it; the write-time hollow-envelope rule (>= 10 min, < 50 words) takes it off Home, transcript intact.
    segments = [said('Takk.', 16.0 * i, 16.0 * i + 1, speaker_identity_status='unknown') for i in range(40)]
    assert pre_filter.collapse_segments(segments) == (segments, 0)
    row = card('takk', 660, segments)
    assert visibility._fragment_words(row) == visibility._words(row) == 40
    reason = admission.home_hide_reason(
        title='Takk', words=visibility._words(row), seconds=660.0, manual_end=False, segments=segments
    )
    assert reason == admission.HOLLOW_REASON


@pytest.mark.parametrize('speaker', [said, other], ids=['unresolved', 'non_owner'])
def test_unspaced_script_short_loop_counts_every_copy(speaker):
    # はい ten times inside one segment is Japanese backchannel: neither the projection nor Home's count drops a copy.
    segments = [speaker('はい。' * 10, 0, 20), speaker('We should book the train before Friday then.', 20, 30)]
    assert pre_filter.collapse_segments(segments, language='ja') == (segments, 0)
    row = card('hai', 30, segments, language='ja')
    assert visibility._fragment_words(row) == visibility._words(row) >= visibility.UNCERTAIN_FRAGMENT_WORDS
    assert visibility.hide_fragments([row], {}) == []


def test_owner_loop_counts_every_word_on_home():
    row = card('yes', 60, [said('Yes. ' * 25, 0, 60, is_user=True)])
    assert visibility.hide_fragments([row], {}) == []


@pytest.mark.parametrize('text', ['yeah. yeah. yeah.', 'Okay. ' * 7, 'Thank you. ' * 7])
def test_backchannel_under_the_run_length_stays(text):
    assert pre_filter.collapse_text(text, short=True) == (text, 0)


def test_two_word_clause_loop_collapses_only_when_short_loops_are_allowed():
    assert pre_filter.collapse_text('Thank you. ' * 8, short=True) == ('Thank you.', 7)
    assert pre_filter.collapse_text('Thank you. ' * 8) == ('Thank you. ' * 8, 0)


def test_owner_short_loop_is_never_collapsed():
    owner = [said('Yes.', i, i + 1, is_user=True) for i in range(10)]
    assert pre_filter.collapse_segments(owner) == (owner, 0)


def test_short_run_across_segments_stops_at_other_speech():
    segments = [other('Takk.', i, i + 1) for i in range(5)] + [other('Where is the station?', 5, 7)]
    segments += [other('Takk.', 8 + i, 9 + i) for i in range(5)]
    assert pre_filter.collapse_segments(segments) == (segments, 0)


def test_junk_loop_guards_off_restores_short_loops(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_JUNK_LOOP_GUARDS', 'off')
    assert pre_filter.collapse_text('Takk. ' * 12, short=True) == ('Takk. ' * 12, 0)
    segments = [other('Takk.', i, i + 1) for i in range(12)]
    assert pre_filter.collapse_segments(segments) == (segments, 0)
    row = card('takk', 690, takk_card(other))
    assert visibility.hide_fragments([row], {}) == []


# --- c. sparse script with no recognised owner (resolution abstained) ------------------------------------------------


def card(cid, seconds, segments, *, language='en', reason='below_word_minimum'):
    return {
        'id': cid,
        'v3_derived': True,
        'language': language,
        'started_at': T0,
        'finished_at': T0 + timedelta(seconds=seconds),
        'home_hidden': False,
        'home_hidden_reason': reason,
        'structured': {'title': 'Hmm.'},
        'transcript_segments': segments,
    }


def cough_card(**extra):
    # The 1379e265 shape: "Hmm." and a cough between sparse Japanese fragments; speaker resolution abstained, so
    # pre_filter keeps the script (it drops only segments positively not the owner).
    return [
        said('Hmm. 喉 に入ってくる。 Cough.', 0.0, 25.0, **{'speaker_identity_status': 'unknown', **extra}),
        said('失礼します。 Oh.', 25.0, 50.0, speaker_identity_status='unknown'),
        said('ハハハハ! The.', 50.0, 75.0, speaker_identity_status='unknown'),
        said('すでに地図を作ることができない場合は、地図を作ることができない場合は', 75.0, 100.0),
    ]


def test_sparse_script_card_with_abstained_speakers_leaves_home():
    row = card('cough', 100, cough_card())
    assert visibility._words(row) >= visibility.UNCERTAIN_FRAGMENT_WORDS  # the leak: script letters count as words
    assert visibility.hide_fragments([row], {}) == ['cough']
    assert len(row['transcript_segments']) == 4  # Home only: the transcript keeps every word


@pytest.mark.parametrize(
    'extra', [{'is_user': True}, {'speaker_identity_status': 'user'}, {'speaker_label_source': 'manual'}]
)
def test_owner_speech_keeps_a_sparse_script_card(extra):
    assert visibility.hide_fragments([card('cough', 100, cough_card(**extra))], {}) == []


@pytest.mark.parametrize('language', ['ja', 'zh', 'zh-Hans', 'ko', 'multi', ''])  # only a known spaced label
def test_card_in_an_unspaced_script_language_stays(language):
    assert visibility.hide_fragments([card('cough', 100, cough_card(), language=language)], {}) == []


def test_real_mandarin_and_japanese_in_an_english_card_stay():
    mandarin = [said('我们今天讨论一下产品发布的进度安排还有下周的客户会议', 0.0, 9.0)]
    japanese = [said('明日の会議の資料はもう準備できましたか、確認してください', 9.0, 18.0)]
    assert visibility.hide_fragments([card('dense', 20, mandarin + japanese)], {}) == []


def test_junk_loop_guards_off_restores_script_words(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_JUNK_LOOP_GUARDS', 'off')
    assert visibility.hide_fragments([card('cough', 100, cough_card())], {}) == []


# --- d. a rebuilt card drops notes that describe speech it lost -----------------------------------------------------

ENTRY = {'first_line': 1, 'kind': 'conversation', 'title': 'Short remark', 'line': 'A short remark.', 'people': []}


def recording(segments):
    return {'id': 'rec', 'started_at': T0, 'transcript_segments': segments}


def plan(rec, now):
    groups = outline.stretches([rec], now)
    return planner.windows(groups, [[dict(ENTRY)] for _ in groups])


def summarized(rec):
    """The card as its notes left it: in progress, summarized through its last speech."""
    row = planner.build('uid', plan(rec, T0 + timedelta(minutes=1))[0], {'rec': rec})
    row['status'] = 'in_progress'
    row['structured'].update(overview='A speaker recounts a DMV appointment.', title='DMV appointment')
    row.update(title_locked=True, v3_notes_written=True, summary_covers_through=row['finished_at'])
    return row


def talk(seconds):
    return [
        {'id': str(s), 'start': s, 'end': s + 3, 'text': f'synthetic speech number {s}', 'speaker': 'SPEAKER_00'}
        for s in seconds
    ]


def test_shrunk_card_drops_the_notes_of_speech_it_lost():
    rec = recording(talk(range(0, 300, 10)))
    existing = summarized(rec)
    rec['transcript_segments'] = talk([0])  # a re-plan leaves this card three seconds of its old speech
    row = planner.build('uid', plan(rec, T0 + timedelta(minutes=1))[0], {'rec': rec}, existing)
    assert row['structured']['overview'] == 'A short remark.'
    assert row['structured']['title'] == 'Short remark'
    assert row['summary_covers_through'] is None and row['v3_notes_written'] is False


def test_grown_card_keeps_its_notes():
    rec = recording(talk(range(0, 300, 10)))
    existing = summarized(rec)
    rec['transcript_segments'] = talk(range(0, 400, 10))
    row = planner.build('uid', plan(rec, T0 + timedelta(minutes=1))[0], {'rec': rec}, existing)
    assert row['structured']['overview'] == 'A speaker recounts a DMV appointment.'
    assert row['structured']['title'] == 'DMV appointment'
    assert row['v3_notes_written'] is True


@pytest.mark.parametrize(
    'extra', [{'manual_end': True}, {'backfilled': True}, {'starred': True}, {'user_title': 'My title'}]
)
def test_ended_backfilled_or_curated_cards_keep_their_notes(extra):
    rec = recording(talk(range(0, 300, 10)))
    existing = {**summarized(rec), **extra}
    rec['transcript_segments'] = talk([0])
    row = planner.build('uid', plan(rec, T0 + timedelta(minutes=1))[0], {'rec': rec}, existing)
    assert row['v3_notes_written'] is True


def test_stale_overview_reset_off_keeps_inherited_notes(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_STALE_OVERVIEW_RESET', 'off')
    rec = recording(talk(range(0, 300, 10)))
    existing = summarized(rec)
    rec['transcript_segments'] = talk([0])
    row = planner.build('uid', plan(rec, T0 + timedelta(minutes=1))[0], {'rec': rec}, existing)
    assert row['structured']['overview'] == 'A speaker recounts a DMV appointment.'


# --- e. a background chapter the outline describes as a recording is media ------------------------------------------


@pytest.mark.parametrize(
    'title,line',
    [
        ('Foldable iPhone review video', 'A review video plays.'),
        ('Space elevator', 'A scripted advertisement for a space elevator plays.'),
        ('Whitney museum audio', 'Narration about colour theory plays.'),
        ('Next stop', 'A train announcement plays over the platform speakers.'),
        ('Train announcement playing on the platform', ''),
        ('Shipbreaking in Bangladesh', 'A documentary about ship recycling plays.'),
        ('Phone duo', 'A review video plays in the background.'),
    ],
)
def test_background_named_as_a_recording_is_media(title, line):
    assert planner.media_kind({'kind': 'background', 'title': title, 'line': line}) == 'media'


@pytest.mark.parametrize(
    'window',
    [
        {'kind': 'background', 'title': 'Customer requests and agent operations', 'line': 'Speakers discuss triage.'},
        {'kind': 'background', 'title': 'Twilio event announcements', 'line': 'Event audio mentions the challenge.'},
        # No word is proof alone: an audio guide or museum audio needs a playback word too.
        {'kind': 'background', 'title': 'Whitney museum audio', 'line': 'Narration about colour theory.'},
        {'kind': 'background', 'title': 'Audio guide pricing', 'line': 'They compare audio tour vendors.'},
        # Announcements are a topic too: without a cue that one is being heard, the talk stays background.
        {'kind': 'background', 'title': 'Discussing the train announcements', 'line': ''},
        {'kind': 'background', 'title': 'Next stop', 'line': 'A train announcement names the next station.'},
        {'kind': 'background', 'title': 'Video call about the launch', 'line': 'Others talk on a video call.'},
        {'kind': 'conversation', 'title': 'Launch video plan', 'line': 'You planned the launch video.'},
        # A real talk the outline mislabels background, about media: wearer uncertainty still lists it.
        {'kind': 'background', 'title': 'Launch video plan', 'line': 'They plan the product video.'},
        {'kind': 'background', 'title': 'Podcast launch plan', 'line': 'They plan the first podcast episode.'},
        {'kind': 'background', 'title': 'Commercial terms', 'line': 'Speakers discuss the movie budget.'},
        {'kind': 'background', 'title': 'Advertisement campaign brainstorm', 'line': 'They pitch slogans.'},
        {'kind': 'background', 'title': 'Narrator casting', 'line': 'They pick a voice-over artist.'},
        # "review", "clip", "segment" and "audio" name what a talk is about too; only a playback word is a cue.
        {'kind': 'background', 'title': 'Podcast review meeting', 'line': 'They review the podcast business.'},
        {'kind': 'background', 'title': 'Video segment planning', 'line': 'They plan a clip for the launch.'},
        {'kind': 'background', 'title': 'Review video plan', 'line': 'They plan the review video.'},
        # A title alone is not playback evidence, even one that names a recorded genre.
        {'kind': 'background', 'title': 'Foldable iPhone Review Video', 'line': ''},
        {'kind': 'background', 'title': 'Podcast audio editing', 'line': 'They fix the podcast audio levels.'},
        # Pipeline Lab 2026-12-14 (12-08 replay): a real talk the outline titled this way became media at 7c915b73.
        {'kind': 'background', 'title': 'iPhone Duo audio', 'line': ''},
        {'kind': 'background', 'title': 'iPhone Duo audio', 'line': 'They compare device storage and Duo audio.'},
        {'kind': 'voice_work', 'title': 'Video script dictation', 'line': ''},
    ],
)
def test_other_chapters_keep_the_outline_kind(window):
    assert planner.media_kind(window) == window['kind']


def test_owner_speech_or_action_items_keep_a_played_recording_background():
    window = {'kind': 'background', 'title': 'Phone duo', 'line': 'A review video plays in the background.'}
    assert planner.media_kind(window, segments=[{'text': 'hm', 'is_user': False}]) == 'media'
    assert planner.media_kind(window, segments=[{'text': 'Look at this.', 'is_user': True}]) == 'background'
    owner = [{'text': 'Look at this.', 'speaker_identity_status': 'user'}]
    assert planner.media_kind(window, segments=owner) == 'background'
    tasks = {'structured': {'action_items': [{'description': 'Order the phone'}]}}
    assert planner.media_kind(window, tasks) == 'background'
    stored = {'kind': 'media', 'outline_kind': 'background', 'structured': {'title': 'Review video playing'}}
    assert planner.media_kind(window, stored, [{'text': 'Look at this.', 'is_user': True}]) == 'background'


def test_stored_media_stays_media_when_re_planned_under_another_title():
    stored = {
        'kind': 'media',
        'outline_kind': 'background',
        'structured': {'title': 'Foldable iPhone review video playing'},
    }
    assert planner.media_kind({'kind': 'background', 'title': 'Phone impressions', 'line': ''}, stored) == 'media'


def test_stored_media_the_tightened_words_no_longer_name_is_re_judged():
    # Made media by an earlier word list ("advertisement" alone): a rebuild lists it again under uncertainty.
    stored = {
        'kind': 'media',
        'outline_kind': 'background',
        'structured': {'title': 'Advertisement campaign brainstorm', 'overview': 'They pitch slogans.'},
    }
    window = {'kind': 'background', 'title': 'Advertisement campaign brainstorm', 'line': 'They pitch slogans.'}
    assert planner.media_kind(window, stored) == 'background'
    assert planner.media_kind(window, {'kind': 'media', 'outline_kind': 'background'}) == 'background'


def test_media_from_outline_words_off_keeps_background(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_MEDIA_FROM_OUTLINE_WORDS', 'off')
    assert planner.media_kind({'kind': 'background', 'title': 'Review video', 'line': ''}) == 'background'


def test_review_video_card_is_hidden_as_media_not_promoted():
    rec = recording(talk(range(0, 900, 3)))  # 300 lines: well over the uncertain-background word minimum
    window = plan(rec, T0 + timedelta(minutes=30))[0]
    window.update(kind='background', title='Phone duo hands-on review video', line='A review video plays.')
    row = planner.build('uid', window, {'rec': rec})
    assert (row['kind'], row['home_hidden'], row['home_hidden_reason']) == ('media', True, 'media')
    assert row['outline_kind'] == 'background'  # what the outline said is kept
    window.update(title='Phone duo impressions', line='')
    row = planner.build('uid', window, {'rec': rec})
    assert (row['kind'], row['home_hidden']) == ('conversation', False)  # wearer-uncertain background still shows


def test_review_video_card_with_owner_speech_is_not_media():
    segments = talk(range(0, 900, 3))
    segments[0]['is_user'] = True
    rec = recording(segments)
    window = plan(rec, T0 + timedelta(minutes=30))[0]
    window.update(kind='background', title='Phone duo hands-on review video', line='A review video plays.')
    row = planner.build('uid', window, {'rec': rec})
    assert row['kind'] == 'background' and row['home_hidden_reason'] == 'background_wearer_recognized'


# --- f. no follow-ups on dictation to an agent ----------------------------------------------------------------------


def notes_card(kind):
    return {'kind': kind, 'transcript_segments': [{'text': ' '.join(['word'] * 200)}]}


def test_dictation_gets_no_followups_but_keeps_its_task_rule():
    from utils.llm.conversation_notes_prompts import VOICE_WORK_ACTION_ITEM_RULE

    rules = followups_section.rules(notes_card('voice_work'))
    assert VOICE_WORK_ACTION_ITEM_RULE in rules
    assert followups_section.FOLLOWUPS_RULE not in rules


def test_conversation_keeps_its_followups():
    assert followups_section.FOLLOWUPS_RULE in followups_section.rules(notes_card('conversation'))


def test_followups_skip_dictation_off_restores_the_dictation_rule(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_FOLLOWUPS_SKIP_DICTATION', 'off')
    rules = followups_section.rules(notes_card('voice_work'))
    assert followups_section.FOLLOWUPS_RULE + followups_section.VOICE_WORK_FOLLOWUPS_RULE in rules
