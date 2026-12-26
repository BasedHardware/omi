"""A titled card that has been on Home for more than a day stays there when its window is rebuilt (visibility.keep_settled).

Each junk rule is checked twice: a settled card stays, a fresh one is hidden as before. The last tests run the real
``service.reconcile`` and commit against the strict Firestore fixture. Synthetic speech only; no model calls.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

import pytest

from utils.conversations.v3 import planner, visibility
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, put_recording, reconcile_at

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
SETTLED, FRESH = timedelta(days=9), timedelta(hours=23, minutes=59)
TALK = 'we moved the review to Thursday because the printer parts arrive late'  # 12 words
BELOW = 'below_word_minimum'


@pytest.fixture(autouse=True)
def rules_on(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')


def card(cid, at, text, *, seconds=30, end=None, **extra) -> Any:
    """A stored card on Home, as the builder wrote it before the junk rules."""
    end = end or at + timedelta(seconds=seconds)
    return {
        'id': cid,
        'v3_derived': True,
        'status': 'completed',
        'started_at': at,
        'finished_at': end,
        'home_hidden': False,
        'home_hidden_reason': 'conversation',
        'kind': 'conversation',
        'structured': {'title': 'Printer parts and the review'},
        'transcript_segments': [
            {'id': f'{cid}-0', 'text': text, 'start': 0.0, 'end': float(seconds), 'is_user': False}
        ],
        **extra,
    }


def words(count, stem='word'):
    return ' '.join(f'{stem}{i}' for i in range(count))


def rebuild(stored, now=NOW, beside=(), **changes):
    """One pass over ``stored``: it is judged short again, beside the cards ``beside`` the same pass plans."""
    row = {**deepcopy(stored), 'home_hidden_reason': BELOW, **changes}
    rows = [row, *map(deepcopy, beside)]
    visibility.keep_settled(
        visibility.with_short_beside_hidden(rows, {stored['id']: stored}), {stored['id']: stored}, now
    )
    return row


def ended(age):
    return NOW - age - timedelta(seconds=30)


def beside(name, at):
    minute = timedelta(minutes=1)
    if name == 'short_beside_full':
        return 40, [card('full', at + minute, words(200, 'other'), seconds=120)]
    if name == 'under_twenty_words':
        return 12, []
    if name == 'title_of_a_media_card':
        return 40, [
            card('m', at + minute, words(300, 'show'), kind='media', home_hidden=True, home_hidden_reason='media')
        ]
    return 40, [
        card('longer', at + minute, words(90, 'other'), home_hidden_reason=BELOW, structured={'title': 'Other'})
    ]


@pytest.mark.parametrize(
    'rule', ['short_beside_full', 'under_twenty_words', 'title_of_a_media_card', 'shorter_of_a_chain']
)
def test_a_short_card_rule_hides_only_a_fresh_card(rule, monkeypatch, caplog):
    for age, hidden in ((SETTLED, False), (FRESH, True)):
        at = ended(age)
        count, others = beside(rule, at)
        stored = card('old', at, words(count))
        with caplog.at_level(logging.INFO, logger=visibility.logger.name):
            caplog.clear()
            row = rebuild(stored, beside=others)
        assert row['home_hidden'] is hidden
        lines = [r.getMessage() for r in caplog.records if 'v3_settled_card_kept' in r.getMessage()]
        assert lines == ([] if hidden else ['event=v3_settled_card_kept path=rebuild rows=1'])
        if not hidden:
            assert row == stored  # title, transcript and reason exactly as stored
            # A second pass over what the first one wrote gives the same card.
            assert rebuild(row, beside=others) == row
    monkeypatch.setenv(visibility.KEEP_SETTLED_ENV, 'off')
    count, others = beside(rule, ended(SETTLED))
    assert rebuild(card('old', ended(SETTLED), words(count)), beside=others)['home_hidden'] is True


SPARSE = [
    {'id': 'a', 'text': 'うん、そう', 'start': 0.0, 'end': 6.0, 'is_user': False},
    {'id': 'b', 'text': 'ちょっと待って', 'start': 40.0, 'end': 48.0, 'is_user': False},
    {'id': 'c', 'text': 'ありがとう', 'start': 120.0, 'end': 126.0, 'is_user': False},
]
HOLLOW = [
    {'id': 'a', 'text': words(20), 'start': 0.0, 'end': 10.0, 'is_user': True},
    {'id': 'b', 'text': words(20, 'late'), 'start': 900.0, 'end': 910.0, 'is_user': True},
]


def build(stored, segments, **window):
    recording = {'id': 'r', 'started_at': stored['started_at'], 'source': 'omi', 'recording': True}
    recording['transcript_segments'] = segments
    at = stored['started_at']
    lines = [
        {
            'conversation_id': 'r',
            'start': at + timedelta(seconds=s['start']),
            'end': at + timedelta(seconds=s['end']),
            'text': s['text'],
            'segment': s,
        }
        for s in segments
    ]
    title = stored['structured']['title']
    planned = {'lines': lines, 'finished': True, 'manual_end': False, 'title': title, 'line': '', **window}
    return planner.build('u', planned, {'r': recording}, stored)


@pytest.mark.parametrize(
    'segments,kind,reason',
    [
        (SPARSE, 'conversation', 'fragment_title'),
        (HOLLOW, 'conversation', 'hollow_envelope'),
        ([{**HOLLOW[0], 'text': TALK, 'is_user': False}], 'background', 'uncertain_background_below_word_minimum'),
    ],
)
def test_a_planner_hide_takes_only_a_fresh_card(segments, kind, reason):
    for age, hidden in ((SETTLED, False), (FRESH, True)):
        end = NOW - age
        at = end - timedelta(seconds=segments[-1]['end'])
        stored = card('old', at, '', end=end, transcript_segments=deepcopy(segments), outline_kind=kind)
        row = build(stored, segments, kind=kind)
        assert (row['home_hidden'], row['home_hidden_reason']) == (True, reason)  # the rule itself is unchanged
        visibility.keep_settled([row], {'old': stored}, NOW)
        assert row['home_hidden'] is hidden
        assert row['home_hidden_reason'] == (reason if hidden else 'conversation')
        assert row['transcript_segments'] == stored['transcript_segments']
        assert row['structured']['title'] == stored['structured']['title']


@pytest.mark.parametrize(
    'extra',
    [
        {'deleted': True},
        {'discarded': True},
        {'deleted': True, 'discarded': True, 'sync_merged_into': 'other'},
        {'sync_merged_into': 'other'},
        {'dream_duplicate_of': 'other'},
        {'relevance_decision': {'verdict': 'discard', 'decided_by': 'model'}},
        {'data_protection_level': 'private'},
        {'data_protection_level': 'e2ee'},
        {'status': 'failed'},
        {'status': 'in_progress'},
        {'v3_unlocked': True},
        {'manual_end': True},
        {'home_hidden': True},
        {'home_hidden': None},
        {'structured': {'title': 'Unclear speech fragments'}},
        {'structured': {'title': ' '}},
        {'structured': None},
        {'user_title': 'Unclear speech'},
        {'finished_at': None},
        {'finished_at': '2026-12-01T00:00:00Z'},
        {'finished_at': datetime(2026, 12, 1)},
        {'finished_at': NOW + timedelta(days=400)},
        {'started_at': NOW},
    ],
)
def test_any_other_card_is_judged_as_before(extra):
    stored = card('old', ended(SETTLED), words(12), **extra)
    row = {**deepcopy(stored), 'home_hidden': True, 'home_hidden_reason': BELOW}
    planned = deepcopy(row)
    assert visibility.keep_settled([row], {'old': stored}, NOW) == [planned]


@pytest.mark.parametrize(
    'patch',
    [
        {'home_hidden_reason': 'source_unavailable'},
        {'deleted': True},
        {'discarded': True},
        {'sync_merged_into': 'other'},
        {'data_protection_level': 'private'},
        {'data_protection_level': 'e2ee'},
    ],
)
def test_a_rebuilt_row_with_terminal_or_privacy_flags_stays_hidden(patch):
    stored = card('old', ended(SETTLED), words(12))
    row = {**deepcopy(stored), 'home_hidden': True, 'home_hidden_reason': BELOW, **patch}
    planned = deepcopy(row)
    assert visibility.keep_settled([row], {'old': stored}, NOW) == [planned]


def test_a_card_whose_source_is_gone_still_leaves_home():
    stored = card('old', ended(SETTLED), words(12), v3_unlocked=True, v3_recording_ids=['r'])
    row = planner.unavailable_preview(stored, {})
    visibility.keep_settled([row], {'old': stored}, NOW)
    assert row['home_hidden'] is True and row['home_hidden_reason'] == 'source_unavailable'


def test_naive_neighbor_or_bad_segment_times_never_crash():
    at = ended(SETTLED)
    stored = card('old', at, words(12))
    naive_other = full(at, started_at=datetime(2026, 12, 1, 0, 0), finished_at=datetime(2026, 12, 1, 0, 5))
    row = {**deepcopy(stored), 'home_hidden': True, 'home_hidden_reason': BELOW}
    visibility.keep_settled([row, naive_other], {'old': stored}, NOW)
    assert row['home_hidden'] is False
    bad_seg = [
        {'id': 'a', 'text': words(12), 'start': 'bad', 'end': 5.0},
        {'id': 'b', 'text': words(12), 'start': 0.0, 'end': 5.0},
    ]
    assert (
        rebuild(stored, transcript_segments=bad_seg, beside=[full(at, text=words(200, 'other'))])['home_hidden']
        is False
    )


def test_a_shrunk_rebuild_whose_remaining_words_are_elsewhere_stays_hidden():
    at = ended(SETTLED)
    stored = card('old', at, f'{TALK} {words(40, "mine")}', seconds=20)
    shrunk = [{'id': 'old-0', 'text': TALK, 'start': 0.0, 'end': 6.0, 'is_user': False}]
    assert rebuild(stored, transcript_segments=shrunk, beside=[full(at)])['home_hidden'] is True


def test_the_age_is_the_conversations_own_end_not_its_last_write():
    stored = card('old', ended(FRESH), words(12), updated_at=NOW - SETTLED, notes_written_at=NOW - SETTLED)
    assert rebuild(stored)['home_hidden'] is True


FULL = f'good morning everyone {TALK} and then we talked about {words(160, "other")}'


def full(at, text=FULL, start=-4.0, seconds=90.0, **extra):
    return card('full', at + timedelta(seconds=start), text, seconds=seconds, **extra)


def test_a_card_whose_speech_another_listed_card_shows_is_not_shown_twice():
    at = ended(SETTLED)
    stored = card('old', at, TALK, seconds=6)
    # The same words inside a longer line of a card over the same minutes.
    assert rebuild(stored, beside=[full(at)])['home_hidden'] is True
    # The same line, moved to the other card.
    moved = full(at, transcript_segments=[{'id': 'old-0', 'text': TALK, 'start': 4.0, 'end': 10.0}])
    assert rebuild(stored, beside=[moved])['home_hidden'] is True
    # Japanese has no spaces, so only the whole line can match.
    japanese = card('old', at, '来週の火曜日に部品が届くので会議は木曜日にします', seconds=6)
    copy = full(at, transcript_segments=[{**japanese['transcript_segments'][0], 'id': 'x', 'start': 4.0, 'end': 10.0}])
    assert rebuild(japanese, beside=[copy])['home_hidden'] is True


def test_a_copy_home_does_not_list_or_other_words_keep_the_card():
    at = ended(SETTLED)
    stored = card('old', at, TALK, seconds=6)
    for other in (
        full(at, home_hidden=True),
        full(at, deleted=True),
        full(at, text=words(200, 'other')),  # the same minutes, other words
        full(at, start=120.0),  # the same words, said again two minutes later
    ):
        assert rebuild(stored, beside=[other])['home_hidden'] is False


def test_most_of_the_stored_words_decide():
    at = ended(SETTLED)
    own = words(40, 'mine')
    stored = card('old', at, f'{TALK} {own}', seconds=20)
    assert rebuild(stored, beside=[full(at)])['home_hidden'] is False  # 12 of 52 words are elsewhere
    stored = card('old', at, f'{TALK} {words(6, "mine")}', seconds=9)
    assert rebuild(stored, beside=[full(at)])['home_hidden'] is True  # 12 of 18


def test_a_card_left_without_words_does_not_stay_as_an_empty_card():
    stored = card('old', ended(SETTLED), words(12))
    assert rebuild(stored, transcript_segments=[])['home_hidden'] is True
    assert (
        rebuild(stored, transcript_segments=[{'id': 'a', 'text': ' ', 'start': 0.0, 'end': 1.0}])['home_hidden'] is True
    )


def test_of_two_settled_copies_one_stays():
    at = ended(SETTLED)
    stored = {'a': card('a', at, TALK, seconds=6), 'b': card('b', at, f'{TALK} {words(3)}', seconds=7)}
    for _ in range(2):  # and the second pass agrees with the first
        rows = [{**deepcopy(row), 'home_hidden_reason': BELOW} for row in stored.values()]
        visibility.keep_settled(visibility.with_short_beside_hidden(rows, stored), stored, NOW)
        assert {row['id']: row['home_hidden'] for row in rows} == {'a': True, 'b': False}
        stored = {row['id']: row for row in rows}


def test_a_continuation_shows_as_its_kept_owner_does():
    stored = card('old', ended(SETTLED), words(12))
    owner = {**deepcopy(stored), 'home_hidden': True, 'home_hidden_reason': BELOW}
    part = card('part', NOW - SETTLED, words(30), structured={'title': ''}, home_hidden=True, home_hidden_reason=BELOW)
    part[planner.HOME_OWNER_FIELD] = 'old'
    guarded_specs = [
        ('gone', {'deleted': True}),
        ('disc', {'discarded': True}),
        ('merged', {'sync_merged_into': 'other'}),
        ('priv', {'data_protection_level': 'private'}),
        ('e2ee', {'data_protection_level': 'e2ee'}),
        ('unavail', {'home_hidden_reason': 'source_unavailable'}),
    ]
    guarded = []
    for cid, extra in guarded_specs:
        row = card(
            cid,
            NOW - SETTLED,
            words(30),
            structured={'title': ''},
            home_hidden=True,
            home_hidden_reason=extra.get('home_hidden_reason', BELOW),
            **{k: v for k, v in extra.items() if k != 'home_hidden_reason'},
        )
        row[planner.HOME_OWNER_FIELD] = 'old'
        guarded.append(row)
    visibility.keep_settled([owner, part, *guarded], {'old': stored}, NOW)
    assert [owner['home_hidden'], part['home_hidden']] == [False, False]
    assert [(row['id'], row['home_hidden'], row['home_hidden_reason']) for row in guarded] == [
        ('gone', True, BELOW),
        ('disc', True, BELOW),
        ('merged', True, BELOW),
        ('priv', True, BELOW),
        ('e2ee', True, BELOW),
        ('unavail', True, 'source_unavailable'),
    ]


@pytest.mark.parametrize(
    'extra',
    [
        {'status': 'processing', 'v3_process_pending': True},
        {'status': 'processing'},
        {'v3_process_pending': True},
        {'v3_backfill_process_pending': True},
        {'summary_completed_at': (NOW - timedelta(minutes=1)).timestamp()},
        {'summary_completed_at': (NOW - timedelta(hours=24)).timestamp()},
        {'v3_first_title_at': NOW - timedelta(minutes=1)},
        {'terminal_family_at': NOW - timedelta(minutes=1)},
        {'v3_first_title_at': NOW - timedelta(hours=25), 'terminal_family_at': NOW - timedelta(minutes=1)},
        {'backfilled': True},
        {'backfilled': True, 'terminal_family_at': NOW - timedelta(minutes=1)},
        {'summary_completed_at': True},
        {'summary_completed_at': float('nan')},
        {'summary_completed_at': 'bad'},
        {'v3_first_title_at': datetime(2026, 12, 10, 12, 0)},  # naive datetime fails closed
        {'terminal_family_at': datetime(2026, 12, 10, 12, 0)},  # naive datetime fails closed
    ],
)
def test_sync_backlog_card_from_old_audio_written_minutes_ago_is_still_judged_fresh(extra):
    """3-day-old offline or backfilled audio that just landed or still owes notes must not skip fragment cleanup."""
    at = ended(timedelta(days=3))
    stored = card('backlog', at, words(40), home_hidden_reason=BELOW, **extra)
    late = full(at, text=words(200, 'other'), start=60.0)
    assert rebuild(stored, beside=[late])['home_hidden'] is True
    # neighbour_patches only considers status == 'completed' unplanned shorts.
    assert list(neighbour(stored, late)) == (['backlog'] if stored['status'] == 'completed' else [])


@pytest.mark.parametrize(
    'extra',
    [
        {'summary_completed_at': (NOW - timedelta(hours=25)).timestamp()},
        {'v3_first_title_at': NOW - timedelta(hours=25)},
        {'terminal_family_at': NOW - timedelta(hours=25)},
        {'backfilled': True, 'terminal_family_at': NOW - timedelta(hours=25)},
    ],
)
def test_sync_backlog_card_settled_for_more_than_a_day_by_wall_clock_stays(extra):
    at = ended(timedelta(days=3))
    stored = card('backlog', at, words(40), home_hidden_reason=BELOW, **extra)
    late = full(at, text=words(200, 'other'), start=60.0)
    assert rebuild(stored, beside=[late])['home_hidden'] is False
    assert list(neighbour(stored, late)) == []


def neighbour(stored, late, now=NOW):
    return visibility.neighbour_patches([late], {stored['id']: stored}, now)


def test_a_late_full_card_hides_only_a_fresh_unplanned_short(monkeypatch, caplog):
    for age, hidden in ((SETTLED, False), (FRESH, True)):
        at = ended(age)
        stored = card('old', at, words(40), home_hidden_reason=BELOW)
        with caplog.at_level(logging.INFO, logger=visibility.logger.name):
            caplog.clear()
            patches = neighbour(stored, full(at, text=words(200, 'other'), start=60.0))
        assert list(patches) == (['old'] if hidden else [])
        assert ('event=v3_settled_card_kept path=neighbour rows=1' in caplog.messages) is not hidden
    copied = card('old', at := ended(SETTLED), TALK, seconds=6, home_hidden_reason=BELOW)
    assert list(neighbour(copied, full(at))) == ['old']  # the full card shows its words
    monkeypatch.setenv(visibility.KEEP_SETTLED_ENV, 'off')
    late = full(at, text=words(200, 'other'), start=60.0)
    assert list(neighbour(card('old', at, words(40), home_hidden_reason=BELOW), late)) == ['old']


async def published_before_the_rules(strict, monkeypatch):
    """A 12-word card on Home, written while the junk rules were off, with its notes done and delivered."""
    segments = [{'id': 's0', 'text': TALK, 'start': 0.0, 'end': 6.0, 'is_user': True}]
    put_recording(strict, segments, status='completed', landed=T0 + timedelta(seconds=10))
    monkeypatch.setenv(visibility.HOME_FRAGMENT_FILTER_ENV, 'off')
    await reconcile_at(strict, monkeypatch, T0 + timedelta(hours=1))
    monkeypatch.delenv(visibility.HOME_FRAGMENT_FILTER_ENV)
    [row] = derived(strict)
    assert row['home_hidden'] is False and row['structured']['title'] == 'Talk'
    strict.rows[path(row['id'])].update(
        status='completed',
        tile_state='done',
        v3_process_pending=False,
        v3_notes_written=True,
        summary_covers_through=row['finished_at'],
    )
    return deepcopy(strict.rows[path(row['id'])]), segments


@pytest.mark.parametrize('hours,switch,hidden', [(30, 'on', False), (5, 'on', True), (30, 'off', True)])
@pytest.mark.asyncio
async def test_a_released_source_rebuilds_the_window(strict, monkeypatch, hours, switch, hidden):  # noqa: F811
    stored, segments = await published_before_the_rules(strict, monkeypatch)
    monkeypatch.setenv(visibility.KEEP_SETTLED_ENV, switch)
    for again in range(2):
        now = T0 + timedelta(hours=hours + again)
        put_recording(strict, segments, status='completed', landed=now)
        await reconcile_at(strict, monkeypatch, now)
        [row] = derived(strict)
        assert row['id'] == stored['id'] and row['home_hidden'] is hidden
        # No new notes pass and no second "conversation ready": both are owed through these two markers.
        assert not row.get('v3_process_pending') and not row.get('v3_created_pending')
        for field in ('structured', 'transcript_segments', 'status', 'tile_state', 'sync_content_revision'):
            assert row[field] == stored[field]
        if not hidden:
            assert (row['home_hidden_reason'], row['kind']) == (stored['home_hidden_reason'], stored['kind'])
