"""A finished card with a line its owner corrected gains speech from before that line, through the real planner."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import random

import pytest

from utils.agent_capabilities import transcripts
from utils.conversations.final_pass_split import split_segment_id
from utils.conversations.v3 import outline, planner

NOW = datetime(2026, 11, 29, 12, 0, 0, 123457, tzinfo=timezone.utc)
OUTLINE = {
    'first_line': 1,
    'title': 'One talk',
    'line': 'You talked.',
    'kind': 'conversation',
    'emoji': 'x',
    'people': [],
    'sections': [],
}


def recording(lines, **fields):
    return {
        'id': 'r',
        'started_at': NOW,
        'source': 'omi',
        'recording': True,
        'transcript_segments': deepcopy(lines),
        **fields,
    }


def windows(row):
    groups = outline.stretches([row], NOW + timedelta(hours=4))
    return planner.windows(groups, [[dict(OUTLINE)] for _ in groups])


def speak(rnd, at, name, texts):
    lines = []
    for index, text in enumerate(texts):
        start = round(at + rnd.uniform(0.1, 3), 2)
        at = round(start + rnd.uniform(1, 4), 2)
        lines.append({'id': f'{name}{index}', 'text': text, 'start': start, 'end': at, 'is_user': True})
    return lines, at


def grown(rnd, before, after):
    """The lines stored after the late speech landed, and the owner's correction of the second line."""
    late, at = speak(rnd, 0.0, 'late', ['opening words here', 'and a few more of them'])
    own, _ = speak(rnd, at, 'own', ['something else was said', before, 'then the talk went on'])
    [window] = windows(recording(own))
    card = {**planner.build('u', window, {'r': recording(own)}), 'status': 'completed', 'v3_unlocked': False}
    line = card['transcript_segments'][1]
    correction = {
        'undone': False,
        'segment_index': 1,
        'segment_id': 'own1',
        'start': line['start'],
        'before': before,
        'after': after,
        'kind': 'transcript',
        'conversation_id': card['id'],
        'change_id': 'c',
    }
    # The builder loads the card as its owner sees it.
    seen = {**card, 'transcript_segments': transcripts.apply_entries(card['transcript_segments'], [correction])}
    claims = [{'conversation_id': card['id'], 'start': card['started_at'], 'end': card['finished_at']}]
    rows = {'r': recording(late + own, claims=claims)}
    [window] = planner.preserve_finished_windows(
        windows(rows['r']), {card['id']: seen}, rows, absorb_late=True, now=NOW + timedelta(hours=1)
    )
    assert window['existing_id'] == card['id'] and window['_absorbed_late']
    return transcripts.originals(planner.build('u', window, rows, seen)['transcript_segments']), correction


@pytest.mark.parametrize(
    'before, after',
    [
        ('We met Qorby.', 'We met with Doctor Anna Corby.'),
        ('We went to see Qorby about the new garden plan.', 'We went to see Corby about the new garden plan.'),
    ],
    ids=['rewritten', 'one-name'],
)
def test_a_corrected_line_is_stored_once_and_keeps_its_correction(before, after):
    for seed in range(25):  # The times decide whether moving the card's start leaves rounding noise.
        stored, correction = grown(random.Random(seed), before, after)
        assert [line['id'] for line in stored] == ['late0', 'late1', 'own0', 'own1', 'own2']
        assert [line['text'] for line in transcripts.apply_entries(stored, [correction])][3] == after


def test_the_moved_times_of_a_line_find_it():
    stored = [{'id': 'a', 'text': 'one', 'start': 0.1 + 0.2, 'end': 1.1 + 2.2, 'original_text': 'one'}]
    present = planner.present_in(stored)
    assert present({'id': 'a', 'text': 'one', 'start': 0.3, 'end': 3.3}, compare_text=False)
    assert not present({'id': 'a', 'text': 'one', 'start': 0.4, 'end': 3.3}, compare_text=False)
    assert not planner.present_in([{'id': 'a', 'text': 'one', 'start': None}])(
        {'id': 'a', 'start': 0.0}, compare_text=False
    )


def test_a_split_line_is_found_by_its_moved_times():
    stored = [
        {'id': 'a', 'text': 'one', 'start': 0.1 + 0.2, 'end': 1.0},
        {'id': split_segment_id('a', 1), 'text': 'two', 'start': 1.0, 'end': 1.1 + 2.2},
    ]
    assert planner.present_in(stored)({'id': 'a', 'text': 'one two', 'start': 0.3, 'end': 3.3}, compare_text=False)


@pytest.mark.parametrize('words', ['We met Qorby.', 'We met Doctor Corby.'], ids=['as-heard', 'as-corrected'])
def test_a_corrected_line_recognised_again_under_another_id_is_stored_once(words):
    """The new text can repeat the mishearing, or get right what the owner had to correct."""
    own, _ = speak(random.Random(3), 0.0, 'own', ['something else was said', 'We met Qorby.', 'then the talk went on'])
    [window] = windows(recording(own))
    card = {**planner.build('u', window, {'r': recording(own)}), 'status': 'completed', 'v3_unlocked': False}
    lines = card['transcript_segments']
    shown = [{**lines[1], 'text': 'We met Doctor Corby.', 'original_text': 'We met Qorby.'}]
    seen = {**card, 'transcript_segments': [lines[0], *shown, lines[2]]}
    claims = [{'conversation_id': card['id'], 'start': card['started_at'], 'end': card['finished_at']}]
    rows = {'r': recording([own[0], {**own[1], 'id': 'again', 'text': words}, own[2]], claims=claims)}
    [window] = planner.preserve_finished_windows(
        windows(rows['r']), {card['id']: seen}, rows, absorb_late=True, now=NOW + timedelta(hours=1)
    )
    stored = transcripts.originals(planner.build('u', window, rows, seen)['transcript_segments'])
    assert [(line['id'], line['text']) for line in stored] == [(line['id'], line['text']) for line in own]


def test_the_corrected_words_of_a_split_line_are_found_whole():
    stored = [
        {'id': 'a', 'text': 'We met Doctor', 'start': 0.0, 'end': 1.0},
        {'id': split_segment_id('a', 1), 'text': 'Corby.', 'original_text': 'Qorby.', 'start': 1.0, 'end': 2.0},
    ]
    present = planner.present_in(stored)
    for words, found in (('Corby', True), ('Qorby', True), ('Colby', False)):
        assert present({'id': 'b', 'text': f'We met Doctor {words}.', 'start': 0.0, 'end': 2.0}) is found
    # Said again later, it is new speech.
    assert not present({'id': 'b', 'text': 'We met Doctor Corby.', 'start': 9.0, 'end': 11.0})


def test_a_corrected_new_line_is_found_by_the_words_it_was_heard_with():
    present = planner.present_in([{'id': 'a', 'text': 'We met Qorby.', 'start': 0.0, 'end': 2.0}])
    line = {'id': 'b', 'text': 'We saw Doctor Corby.', 'original_text': 'We met Qorby.', 'start': 0.0, 'end': 2.0}
    assert present(line)
    assert not present({**line, 'original_text': 'He left early.'})
