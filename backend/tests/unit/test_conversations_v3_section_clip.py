"""A card keeps only the outline sections that start on its own lines (``v3/section_clip``). Synthetic."""

from datetime import datetime, timedelta, timezone

from utils.conversations.v3 import outline, planner, section_clip

NOW = datetime(2026, 12, 6, 2, 30, tzinfo=timezone.utc)


def stretch(turns=30):
    row = {
        'id': 'r',
        'started_at': NOW,
        'source': 'omi',
        'recording': True,
        'transcript_segments': [
            {'id': f't{i}', 'text': f'turn {i}', 'start': i * 30, 'end': i * 30 + 20, 'is_user': True}
            for i in range(turns)
        ],
    }
    return outline.stretches([row], NOW + timedelta(hours=4))


def entry(first_line=1, **extra):
    return {
        'first_line': first_line,
        'title': 'Event',
        'line': 'An event.',
        'kind': 'conversation',
        'emoji': '💬',
        'people': [],
        'sections': [],
        **extra,
    }


def titles(window):
    return [s['title'] for s in section_clip.own(window.get('sections'), window['lines'])]


def test_a_fragment_kept_apart_from_a_published_card_shows_none_of_its_sections():
    # One event of 30 turns with a section every third line; a published card holds 300..600 s. The speech before
    # and after it becomes cards of its own, and none of them may show the whole event's ten sections.
    sections = [{'first_line': i, 'title': f's{i}'} for i in range(1, 31, 3)]
    [window] = planner.windows(stretch(), [[entry(sections=sections)]])
    assert len(titles(window)) == 10
    card = {
        'id': 'p',
        'status': 'completed',
        'v3_derived': True,
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=300),
        'finished_at': NOW + timedelta(seconds=600),
        'transcript_segments': [],
        'structured': {'title': 'Published'},
    }
    recordings = {'r': {'claims': [{'conversation_id': 'p', 'start': card['started_at'], 'end': card['finished_at']}]}}
    kept = planner.preserve_finished_windows([window], {'p': card}, recordings)
    by_start = {int((w['lines'][0]['start'] - NOW).total_seconds()): w for w in kept}
    # Before the card: turns 0..9 (lines 1..10) carry sections s1, s4, s7, s10.
    assert titles(by_start[0]) == ['s1', 's4', 's7', 's10']
    assert titles(by_start[300]) == ['s13', 's16', 's19']
    for window in kept:
        assert len(titles(window)) <= len(window['lines'])


def test_two_hour_cap_parts_keep_their_own_sections():
    # 200 turns one minute apart: the cap cuts the stretch in two cards, each with its own sections only.
    row = {
        'id': 'r',
        'started_at': NOW,
        'source': 'omi',
        'recording': True,
        'transcript_segments': [
            {'id': f't{i}', 'text': f'turn {i}', 'start': i * 60, 'end': i * 60 + 20, 'is_user': True}
            for i in range(200)
        ],
    }
    groups = outline.stretches([row], NOW + timedelta(hours=8), silence_gap=timedelta(minutes=30))
    sections = [{'first_line': 1, 'title': 'early'}, {'first_line': 150, 'title': 'late'}]
    windows = planner.windows(groups, [[entry(sections=sections)]])
    assert len(windows) == 2
    assert [titles(w) for w in windows] == [['early'], ['late']]


def test_merged_resumed_topic_anchors_its_title_on_its_first_line():
    lines = [{'conversation_id': 'r', 'start': i, 'end': i + 1} for i in range(4)]
    merged = section_clip.anchor_rest(section_clip.anchored([{'first_line': 1, 'title': 'a'}], lines), lines[2])
    merged = section_clip.anchor_rest([*merged, {'first_line': 3, 'title': 'b'}], lines[2])
    assert [s['title'] for s in section_clip.own(merged, lines[2:])] == ['b']
    assert [s['title'] for s in section_clip.own(merged, lines)] == ['a', 'b']


def test_unanchored_sections_and_out_of_range_lines():
    lines = [{'conversation_id': 'r', 'start': 0, 'end': 1}]
    assert section_clip.anchored([{'first_line': 2, 'title': 'x'}, {'title': 'y'}], lines) == []
    assert section_clip.own([{'first_line': 9, 'title': 'z'}], lines) == [{'first_line': 9, 'title': 'z'}]
