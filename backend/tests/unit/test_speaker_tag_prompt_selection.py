from datetime import datetime, timedelta, timezone

from models.speaker_tag_prompts import SpeakerTagPromptKind, SpeakerTagPromptOrigin
from utils.speaker_tag_prompts import selection

NOW = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)


def _segment(sid, speaker, start, end, text='hello there how are you doing', **extra):
    return {'id': sid, 'speaker_id': speaker, 'start': start, 'end': end, 'text': text, **extra}


def _conversation(cid='c1', hours_ago=2, segments=None, **extra):
    return {
        'id': cid,
        'started_at': NOW - timedelta(hours=hours_ago),
        'status': 'completed',
        'audio_files': [{'chunk_timestamps': [(NOW - timedelta(hours=hours_ago)).timestamp()], 'duration': 300.0}],
        'structured': {'title': 'Coffee chat'},
        'transcript_segments': segments or [],
        **extra,
    }


def _select(
    conversations, *, owner_has_voice=True, named_allowed=True, answered=None, people=None, limit=4, owner_evidence=None
):
    return selection.select_prompts(
        conversations,
        now=NOW,
        owner_has_voice=owner_has_voice,
        named_allowed=named_allowed,
        answered=answered or set(),
        people=people or {},
        limit=limit,
        owner_evidence=owner_evidence,
    )


def test_evidenced_unnamed_voice_can_ask_owner_question():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 6),
            _segment('b', 1, 6, 9),
            _segment('c', 0, 9, 14),
        ]
    )
    prompts = _select([conversation], owner_evidence=lambda c, runs: (runs[0], 0.50) if runs else None)
    assert prompts[0].kind == SpeakerTagPromptKind.owner_check
    assert prompts[0].origin == SpeakerTagPromptOrigin.unnamed
    assert prompts[0].speaker_id == 0
    assert prompts[0].conversation_title == 'Coffee chat'


def test_named_prompts_hidden_without_entitlement_but_owner_check_stays_free():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 8, is_user=True),
            _segment('b', 1, 8, 16),
            _segment('c', 2, 16, 24, person_id='p1'),
        ]
    )
    prompts = _select(
        [conversation],
        owner_evidence=lambda c, runs: (runs[0], 0.50) if runs else None,
        named_allowed=False,
        people={'p1': 'Sam'},
    )
    assert {p.kind for p in prompts} == {SpeakerTagPromptKind.owner_check}
    assert prompts[0].origin == SpeakerTagPromptOrigin.auto_user


def test_auto_person_match_becomes_confirm_prompt_with_name():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 3, is_user=True),
            _segment('b', 1, 3, 11, person_id='p1'),
        ]
    )
    prompts = _select([conversation], people={'p1': 'Sam'})
    confirm = [p for p in prompts if p.kind == SpeakerTagPromptKind.confirm_person]
    assert confirm and confirm[0].suggested_person_id == 'p1' and confirm[0].suggested_person_name == 'Sam'
    assert prompts[0].kind == SpeakerTagPromptKind.confirm_person


def test_short_mixed_and_manually_decided_voices_are_not_asked():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 3, is_user=True),
            _segment('b', 1, 3, 6),  # too short
            _segment('c', 2, 6, 20),  # decided by the user below
        ],
        manual_speaker_assignments={'speakers': {'2': {'generation': 1, 'person_id': None, 'is_user': False}}},
    )
    assert _select([conversation]) == []


def test_other_voice_between_segments_splits_the_clip():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 3, is_user=True),
            _segment('b', 1, 3, 6),
            _segment('x', 0, 6, 7, is_user=True),
            _segment('c', 1, 7, 10),
        ]
    )
    assert _select([conversation]) == []


def test_unplaced_text_breaks_speaker_clip_run():
    segments = [
        _segment('a', 0, 0, 3),
        _segment('unknown', 0, 3, 3, audio_alignment='unplaced'),
        _segment('b', 0, 3, 6),
    ]
    runs = selection._runs(segments, set())
    assert [run.segment_ids for run in runs] == [('a',), ('b',)]


def test_vad_capture_run_boundary_splits_speaker_clip_run():
    segments = [
        _segment('a', 0, 0, 3, audio_capture_run=0),
        _segment('b', 0, 4, 7, audio_capture_run=5 * 16000),
    ]
    assert [run.segment_ids for run in selection._runs(segments, set())] == [('a',), ('b',)]


def test_clip_overlapping_another_diarized_voice_is_not_asked():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 8),
            _segment('b', 1, 3, 4),
        ]
    )
    assert _select([conversation]) == []


def test_capped_clip_overlapping_another_voice_is_not_asked():
    overlapping = _conversation(
        segments=[
            _segment('a', 0, 0, 30),
            _segment('b', 1, 14, 16),
        ]
    )
    assert _select([overlapping]) == []
    clear = _conversation(
        segments=[
            _segment('a', 0, 0, 30),
            _segment('b', 1, 2, 4),
        ]
    )
    prompt = _select([clear])[0]
    assert (prompt.clip_start, prompt.clip_end) == (10.0, 20.0)


def test_a_clean_run_wins_over_a_longer_overlapping_run_for_the_same_voice():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 20),
            _segment('x', 1, 10, 11),
            _segment('b', 0, 30, 37),
        ]
    )
    prompts = _select([conversation])
    assert len(prompts) == 1
    assert prompts[0].speaker_id == 0
    assert prompts[0].segment_ids == ['b']
    assert (prompts[0].clip_start, prompts[0].clip_end) == (30.0, 37.0)


def test_touching_clip_boundary_is_not_an_overlap():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 8),
            _segment('b', 1, 8, 9),
        ]
    )
    prompts = _select([conversation])
    assert prompts and (prompts[0].clip_start, prompts[0].clip_end) == (0.0, 8.0)


def test_overlapping_same_speaker_segments_keep_the_full_span():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 8),
            _segment('b', 0, 3, 5),
        ]
    )
    prompt = _select([conversation])[0]
    assert (prompt.clip_start, prompt.clip_end) == (0.0, 8.0)


def test_conversations_outside_48h_or_without_audio_are_skipped():
    old = _conversation('old', hours_ago=49, segments=[_segment('a', 0, 0, 9)])
    silent = _conversation('silent', segments=[_segment('a', 0, 0, 9)], audio_files=[])
    locked = _conversation('locked', segments=[_segment('a', 0, 0, 9)], is_locked=True)
    assert _select([old, silent, locked]) == []


def test_answered_prompts_are_not_repeated():
    conversation = _conversation(segments=[_segment('a', 0, 0, 9)])
    first = _select([conversation])
    assert first
    assert _select([conversation], answered={first[0].id}) == []


def test_clip_is_capped_and_centered():
    conversation = _conversation(segments=[_segment('a', 0, 0, 30)])
    prompt = _select([conversation])[0]
    assert prompt.clip_end - prompt.clip_start == selection.MAX_CLIP_SECONDS
    assert prompt.clip_start == 10.0


def test_excerpt_only_covers_segments_inside_the_clip():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 7, 'before the clip'),
            _segment('b', 0, 7, 13, 'inside the clip'),
            _segment('c', 0, 13, 20, 'after the clip'),
        ]
    )
    prompt = _select([conversation])[0]
    assert (prompt.clip_start, prompt.clip_end) == (5.0, 15.0)
    assert prompt.excerpt == 'inside the clip'


def test_a_long_single_segment_can_leave_an_empty_excerpt():
    conversation = _conversation(segments=[_segment('a', 0, 0, 20, 'one long utterance')])
    prompt = _select([conversation])[0]
    assert prompt.excerpt == ''


def test_limits_per_conversation_and_owner_checks():
    conversations = []
    for index in range(4):
        conversations.append(
            _conversation(
                f'c{index}',
                hours_ago=index + 1,
                segments=[_segment(f's{index}{s}', s, s * 10, s * 10 + 9) for s in range(4)],
            )
        )
    prompts = _select(conversations, limit=5)
    assert len(prompts) == 5
    assert sum(p.kind == SpeakerTagPromptKind.owner_check for p in prompts) <= selection.MAX_OWNER_CHECKS
    per_conversation = {}
    for prompt in prompts:
        per_conversation[prompt.conversation_id] = per_conversation.get(prompt.conversation_id, 0) + 1
    assert max(per_conversation.values()) <= selection.MAX_PER_CONVERSATION


def test_identify_suggests_recent_people_not_already_in_that_conversation():
    other = _conversation('c0', hours_ago=5, segments=[_segment('z', 0, 0, 2, person_id='p2')])
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 2, is_user=True),
            _segment('b', 1, 2, 4, person_id='p1'),
            _segment('c', 2, 4, 12),
        ]
    )
    prompts = _select([conversation, other], people={'p1': 'Sam', 'p2': 'Ana'})
    identify = [p for p in prompts if p.kind == SpeakerTagPromptKind.identify]
    assert identify and identify[0].suggested_person_ids == ['p2']


def test_prompt_id_is_stable():
    assert selection.prompt_id('c', 1, SpeakerTagPromptKind.identify) == selection.prompt_id(
        'c', 1, SpeakerTagPromptKind.identify
    )
    assert selection.prompt_id('c', 1, SpeakerTagPromptKind.identify) != selection.prompt_id(
        'c', 1, SpeakerTagPromptKind.owner_check
    )


def test_drifted_legacy_window_before_first_chunk_is_not_offered():
    started = NOW - timedelta(hours=2)
    conversation = _conversation(
        segments=[_segment('speech', 0, 45.61, 55.61)],
        audio_files=[{'chunk_timestamps': [started.timestamp() + 2692], 'duration': 60.0}],
    )
    assert _select([conversation]) == []


def test_legacy_window_after_file_end_is_not_offered():
    started = NOW - timedelta(hours=2)
    conversation = _conversation(
        segments=[_segment('speech', 0, 95.0, 105.0)],
        audio_files=[{'chunk_timestamps': [started.timestamp()], 'duration': 92.3}],
    )
    assert _select([conversation]) == []


def test_v2_window_requires_validated_span_coverage():
    started = NOW - timedelta(hours=2)
    conversation = _conversation(
        segments=[_segment('speech', 0, 10, 20)],
        audio_timeline={'version': 2},
        audio_files=[
            {
                'chunk_timestamps': [started.timestamp()],
                'chunk_spans': [{'start': started.timestamp(), 'end': started.timestamp() + 8}],
                'duration': 30.0,
            }
        ],
    )
    assert _select([conversation]) == []
    conversation['audio_files'][0]['chunk_spans'][0]['end'] = started.timestamp() + 25
    assert len(_select([conversation])) == 1


def test_legacy_playback_span_and_missing_duration_do_not_claim_coverage():
    started = NOW - timedelta(hours=2)
    conversation = _conversation(
        segments=[_segment('speech', 0, 10, 20)],
        audio_files=[{'chunk_timestamps': [started.timestamp()]}],
        conversation_audio={'spans': [{'wall_offset': 0, 'len': 149.4}]},
    )
    assert _select([conversation]) == []


def test_misaligned_merged_sync_candidate_requires_content_verification():
    started = NOW - timedelta(hours=2)
    conversation = _conversation(
        segments=[_segment('speech', 0, 10.28, 20.28)],
        audio_files=[{'chunk_timestamps': [started.timestamp(), started.timestamp() + 88.2], 'duration': 92.3}],
        conversation_audio={'spans': [{'wall_offset': 0, 'len': 149.4}]},
        sync_merged_from=['donor'],
        sync_live_target=True,
    )
    attempts = []
    prompts = selection.select_prompts(
        [conversation],
        now=NOW,
        owner_has_voice=False,
        named_allowed=True,
        answered=set(),
        people={},
        verify=lambda row, prompt, text: attempts.append((prompt.clip_start, prompt.clip_end, text)) or False,
    )
    assert prompts == []
    assert attempts and attempts[0][:2] == (10.28, 20.28)


def test_verification_attempts_are_bounded():
    conversations = [_conversation(f'c{i}', segments=[_segment('speech', 0, 10, 20)]) for i in range(8)]
    attempts = []
    prompts = selection.select_prompts(
        conversations,
        now=NOW,
        owner_has_voice=False,
        named_allowed=True,
        answered=set(),
        people={},
        verify=lambda row, prompt, text: attempts.append(row['id']) or False,
        max_verifications=4,
    )
    assert prompts == [] and len(attempts) == 4


def test_contended_owner_is_an_unnamed_free_owner_check_even_with_a_stale_projection():
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 8, is_user=True, speaker_identity_status='ambiguous'),
            _segment('b', 1, 8, 16, is_user=False, speaker_identity_status='ambiguous'),
        ]
    )
    prompts = _select(
        [conversation], owner_evidence=lambda c, runs: (runs[0], 0.50) if runs else None, named_allowed=False
    )
    assert len(prompts) == 1
    assert prompts[0].kind == SpeakerTagPromptKind.owner_check
    assert prompts[0].origin == SpeakerTagPromptOrigin.unnamed
    assert prompts[0].suggested_person_id is None


def _select_with(conversations, **extra):
    return selection.select_prompts(
        conversations,
        now=NOW,
        owner_has_voice=True,
        named_allowed=True,
        answered=set(),
        prior_enabled=extra.pop('prior_enabled', True),
        **extra,
    )


def test_ignored_voice_is_never_asked_again():
    conversation = _conversation(segments=[_segment('a', 0, 0, 3, is_user=True), _segment('b', 1, 3, 11)])
    assert _select_with([conversation], people={})
    assert _select_with([conversation], people={}, ignored={'c1:1'}) == []


def test_pinned_near_miss_on_unnamed_voice_asks_about_that_person():
    candidates = [{'person_id': 'p2', 'level': 2, 'suggest': True}, {'person_id': 'p1', 'level': 1}]
    conversation = _conversation(
        segments=[_segment('a', 0, 0, 3, is_user=True), _segment('b', 1, 3, 11, voice_candidates=candidates)]
    )
    prompts = _select_with([conversation], people={'p1': 'Sam', 'p2': 'Maya'}, pinned={'p2'})
    assert prompts[0].kind == SpeakerTagPromptKind.confirm_person
    assert prompts[0].origin == SpeakerTagPromptOrigin.unnamed
    assert prompts[0].suggested_person_id == 'p2' and prompts[0].suggested_person_name == 'Maya'
    # A suggestion for someone no longer pinned falls back to "Who is this?".
    fallback = _select_with([conversation], people={'p1': 'Sam', 'p2': 'Maya'}, pinned=set())
    assert fallback[0].kind == SpeakerTagPromptKind.identify


def test_identify_candidates_rank_by_voice_match_pinned_first_then_recency():
    recent = _conversation('c0', hours_ago=5, segments=[_segment('z', 0, 0, 2, person_id='p4')])
    voice = [{'person_id': 'p1', 'level': 2}, {'person_id': 'p2', 'level': 2}, {'person_id': 'p3', 'level': 3}]
    conversation = _conversation(
        segments=[_segment('a', 0, 0, 3, is_user=True), _segment('b', 1, 3, 11, voice_candidates=voice)]
    )
    people = {'p1': 'Sam', 'p2': 'Jordan', 'p3': 'Alex', 'p4': 'Priya'}
    prompts = _select_with([conversation, recent], people=people, pinned={'p2'})
    identify = next(p for p in prompts if p.kind == SpeakerTagPromptKind.identify)
    assert [c.person_id for c in identify.candidates] == ['p3', 'p2', 'p1', 'p4']
    assert [c.match_level for c in identify.candidates] == [3, 2, 2, None]
    assert [c.pinned for c in identify.candidates] == [False, True, False, False]
    assert identify.suggested_person_ids == ['p3', 'p2', 'p1', 'p4']


def test_malformed_voice_candidates_are_ignored():
    merged = selection.run_voice_candidates(
        [
            {'id': 'a', 'voice_candidates': [{'person_id': 'p1', 'level': 1}, 'junk', {'person_id': 'p2', 'level': 9}]},
            {'id': 'b', 'voice_candidates': [{'person_id': 'p1', 'level': 2, 'suggest': True}, {'level': 2}]},
            {'id': 'c', 'voice_candidates': 'nope'},
            {'id': 'x', 'voice_candidates': [{'person_id': 'p9', 'level': 3}]},
        ],
        ['a', 'b', 'c'],
    )
    assert merged == {'p1': {'level': 2, 'suggest': True}}


def test_flag_off_ignores_persisted_pinned_candidates(monkeypatch):
    monkeypatch.setenv('PINNED_SPEAKER_PRIOR_ENABLED', 'false')
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 3, is_user=True),
            _segment('b', 1, 3, 11, voice_candidates=[{'person_id': 'p2', 'level': 2, 'suggest': True}]),
        ]
    )
    prompt = _select_with([conversation], people={'p2': 'Maya'}, pinned={'p2'}, prior_enabled=False)[0]
    assert prompt.kind == SpeakerTagPromptKind.identify
    assert prompt.suggested_person_id is None


def test_recurring_uses_identify_and_only_trusted_mentions_or_voice_near_misses(monkeypatch):
    from utils.speaker_tag_prompts import recurring

    monkeypatch.setattr(recurring, 'recurring_enabled_for', lambda *_: True)
    conversation = _conversation(
        segments=[
            _segment(
                'a',
                0,
                0,
                10,
                text='Alice met Roberta today',
                recurring_voice_id='v',
                voice_candidates=[{'person_id': 'near', 'level': 1, 'suggest': True}],
            )
        ]
    )
    prompts = selection.select_prompts(
        [conversation],
        now=NOW,
        owner_has_voice=False,
        named_allowed=True,
        answered=set(),
        people={'alice': 'Alice', 'bob': 'Bob', 'near': 'Sam', 'inferred': 'Roberta'},
        recurring_uid='u',
        stored_people=[
            {'id': 'alice', 'name': 'Alice', 'is_user_created': True},
            {'id': 'bob', 'name': 'Bob', 'is_user_created': True},
            {'id': 'inferred', 'name': 'Roberta'},
        ],
        pinned={'near'},
        prior_enabled=True,
    )
    assert len(prompts) == 1 and prompts[0].kind == SpeakerTagPromptKind.identify
    assert set(prompts[0].suggested_person_ids) == {'near', 'alice'}
    # The released wire origin stays unchanged; recurring is server metric attribution.
    assert prompts[0].origin == SpeakerTagPromptOrigin.unnamed
    assert recurring.metric_origin('u', conversation, ['a'], 'unnamed') == 'recurring'
    monkeypatch.setattr(recurring, 'recurring_enabled_for', lambda *_: False)
    assert recurring.metric_origin('u', conversation, ['a'], 'unnamed') == 'unnamed'


def test_recurring_mentions_are_bounded_whole_names():
    from utils.speakers.name_evidence import named_people

    conversation = {'transcript_segments': [{'text': 'Joanne talked about Alice.'}]}
    people = [
        {'id': 'ann', 'name': 'Ann', 'is_user_created': True},
        {'id': 'alice', 'name': 'Alice', 'is_user_created': True},
        {'id': 'inferred_alice', 'name': 'Alice'},
    ]
    assert named_people(conversation, people, extended=False) == ['alice']
    assert named_people(conversation, people) == ['alice']


TRUSTED = [
    {'id': 'p1', 'name': 'Sam Rivers', 'is_user_created': True},
    {'id': 'nik', 'name': 'Nik Shevchenko', 'is_user_created': True},
    {'id': 'aryan', 'name': 'Aryan Gupta', 'label_evidence': {'manual_labels': 1}},
    {'id': 'leo', 'name': 'Leonard Rafferty', 'is_user_created': True},
    {'id': 'leo2', 'name': 'Leonard Cho', 'is_user_created': True},
    {'id': 'p4', 'name': 'Priya', 'is_user_created': True},
]
PEOPLE = {person['id']: person['name'] for person in TRUSTED}


def _named_conversation(text, **extra):
    return _conversation(
        segments=[_segment('a', 0, 0, 3, is_user=True, text=text), _segment('b', 1, 3, 11)],
        **extra,
    )


def test_spoken_names_and_calendar_attendees_lead_the_offer_but_assign_nothing():
    recent = _conversation('c0', hours_ago=5, segments=[_segment('z', 0, 0, 2, person_id='p4')])
    conversation = _named_conversation(
        'Thanks Nik, and Aryan Gupta will join. Leonard said hi.',
        calendar_event={'attendees': ['Aryan Gupta'], 'attendee_emails': []},
    )
    prompts = _select_with(
        [conversation, recent], people=PEOPLE, stored_people=TRUSTED, name_evidence=True, prior_enabled=False
    )
    identify = next(p for p in prompts if p.kind == SpeakerTagPromptKind.identify)
    # Invited and spoken first, then a unique spoken first name, then recency. "Leonard" is
    # ambiguous between two people, so it suggests neither.
    assert identify.suggested_person_ids == ['aryan', 'nik', 'p4']
    assert all(c.match_level is None for c in identify.candidates)
    assert identify.suggested_person_id is None
    assert all(not s.get('person_id') for s in conversation['transcript_segments'])
    off = _select_with(
        [conversation, recent], people=PEOPLE, stored_people=TRUSTED, name_evidence=False, prior_enabled=False
    )
    assert next(p for p in off if p.kind == SpeakerTagPromptKind.identify).suggested_person_ids == ['p4']


def test_voice_matches_stay_ahead_of_name_evidence_and_labeled_people_are_excluded():
    voice = [{'person_id': 'p1', 'level': 2}]
    conversation = _conversation(
        segments=[
            _segment('a', 0, 0, 3, is_user=True, text='Nik and Priya, meet Sam Rivers.'),
            _segment('b', 1, 3, 11, voice_candidates=voice),
            _segment('c', 2, 11, 12, person_id='p4'),
        ],
        calendar_meeting_context={'participants': [{'name': 'Nik Shevchenko', 'email': None}]},
    )
    prompts = _select_with([conversation], people=PEOPLE, stored_people=TRUSTED, name_evidence=True)
    identify = next(p for p in prompts if p.kind == SpeakerTagPromptKind.identify)
    assert identify.suggested_person_ids == ['p1', 'nik']


def test_manually_decided_speakers_are_never_offered_name_suggestions():
    conversation = _named_conversation('Thanks Nik.', manual_speaker_assignments={'speakers': {'1': 'p4'}})
    prompts = _select_with([conversation], people=PEOPLE, stored_people=TRUSTED, name_evidence=True)
    assert not [p for p in prompts if p.kind == SpeakerTagPromptKind.identify and p.speaker_id == 1]


def test_named_people_needs_trusted_names_and_whole_words():
    from utils.speakers.name_evidence import calendar_names, named_people

    people = [*TRUSTED, {'id': 'auto', 'name': 'Tony'}]
    conversation = {
        'transcript_segments': [{'text': 'Tony mentioned Nikolai and the priyanka doc.'}],
        'calendar_event': {'attendees': ['  Sam   Rivers '], 'attendee_emails': ['x@example.invalid']},
    }
    assert calendar_names(conversation) == {'sam rivers'}
    assert named_people(conversation, people) == ['p1']


def test_only_calendar_invitees_count_as_attendees():
    from utils.speakers.name_evidence import calendar_names

    stored = {
        'participants': [{'name': 'Sam Rivers'}, {'name': 'Screen Person'}],
        'participant_sources': {
            'expected_calendar': [{'name': 'Sam Rivers', 'email': None}],
            'observed_screen_listing': [{'name': 'Screen Person', 'email': None}],
        },
    }
    assert calendar_names({'external_data': {'calendar_meeting_context': stored}}) == {'sam rivers'}
    screen = {'participants': [{'name': 'Screen Person'}], 'calendar_source': 'screen_activity'}
    assert calendar_names({'calendar_meeting_context': screen}) == set()
    legacy = {'participants': [{'name': 'Aryan Gupta'}], 'calendar_source': 'google'}
    assert calendar_names({'calendar_meeting_context': legacy}) == {'aryan gupta'}
