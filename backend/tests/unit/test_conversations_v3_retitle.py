"""A published card still named by a placeholder or fragment title takes its notes title once late speech grows it
(``v3/retitle``). All examples are synthetic."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config import conversations_v3 as v3_config
from utils.conversations import quality_levers
from utils.conversations.v3 import late_absorb, retitle, service
from database import conversations_v3 as store
from tests.unit.test_conversations_v3_review import builder, source, AT  # noqa: F401 -- builder is a fixture

END = datetime(2026, 12, 6, 3, tzinfo=timezone.utc)
NOW = END + timedelta(hours=1)


@pytest.fixture(autouse=True)
def default_switches(monkeypatch):
    monkeypatch.delenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, raising=False)


def card(title='Unclear speech', **extra):
    return {'finished_at': END, 'title_locked': True, 'v3_derived': True, 'structured': {'title': title}, **extra}


def rebuilt(**extra):
    return {'title_locked': True, 'home_hidden': False, 'structured': {'title': 'Unclear speech'}, **extra}


def unlock(prior, row, before=60, words=200, now=NOW):
    return retitle.unlock_stale(prior, row, before, words, now)


@pytest.mark.parametrize(
    'title,stale',
    [
        ('', True),
        ('   ', True),
        (None, True),
        ('Untitled', True),
        ('Recording · 9:41', True),
        ('Unclear speech', True),
        ('Background chatter', True),  # fragment_title only
        ('Nearby room conversation', True),  # fragment_title only
        ('Swedish phrases', True),  # placeholder_title only
        ('Release plan', False),
        ('Background check for the new hire', False),
    ],
)
def test_stale_title_joins_placeholder_and_fragment_predicates(title, stale):
    assert bool(retitle.stale_title(title)) is stale


@pytest.mark.parametrize('title', ['', 'Unclear speech', 'Background chatter', 'Recording · 9:41'])
def test_grown_stale_card_unlocks_its_title(title):
    row = rebuilt()
    assert unlock(card(title), row, before=60, words=180)
    assert row['title_locked'] is False


@pytest.mark.parametrize(
    'before,words',
    [
        (60, 179),  # under 3x
        (40, 149),  # 3x but under MIN_HOME_WORDS
        (100, 299),
    ],
)
def test_growth_below_both_floors_keeps_the_lock(before, words):
    row = rebuilt()
    assert not unlock(card(), row, before=before, words=words)
    assert row['title_locked'] is True


def test_real_title_is_never_unlocked():
    row = rebuilt()
    assert not unlock(card('Release plan'), row, before=10, words=2000)
    assert row['title_locked'] is True


@pytest.mark.parametrize(
    'prior_extra,row_extra',
    [
        ({'user_title': 'Mine'}, {}),
        ({}, {'user_title': 'Mine'}),
        ({'starred': True}, {}),
        ({}, {'starred': True}),
    ],
    ids=['prior-user-title', 'row-user-title', 'prior-curated', 'row-curated'],
)
def test_user_title_and_curated_cards_are_protected(prior_extra, row_extra):
    row = rebuilt(**row_extra)
    assert not unlock(card(**prior_extra), row)
    assert row['title_locked'] is True


def test_spent_rewrite_cap_is_never_exceeded():
    row = rebuilt()
    assert not unlock(card(v3_rewrites=late_absorb.MAX_REWRITES), row, before=10, words=5000)
    assert row['title_locked'] is True
    second = rebuilt()
    assert unlock(card(v3_rewrites=1), second)
    late_absorb.count_rewrite(second, card(v3_rewrites=1), counted=True, words=200)
    assert second['v3_rewrites'] == late_absorb.MAX_REWRITES
    # The settled card re-locks; a later stale title never earns a third rewrite.
    third = rebuilt()
    assert not unlock({**card(), **second, 'title_locked': True}, third, before=200, words=5000)


@pytest.mark.parametrize(
    'prior,row,now',
    [
        (None, rebuilt(), NOW),
        (card(deleted=True), rebuilt(), NOW),
        (card(title_locked=False), rebuilt(), NOW),
        (card(), rebuilt(title_locked=False), NOW),
        (card(), rebuilt(home_hidden=True), NOW),
        (card(), rebuilt(), END + late_absorb.FRESH + timedelta(seconds=1)),
        (card(), rebuilt(), END - timedelta(seconds=1)),
    ],
    ids=['new', 'deleted', 'prior-unlocked', 'row-unlocked', 'hidden', 'stale', 'clock-skew'],
)
def test_ineligible_cards_keep_the_lock(prior, row, now):
    before = dict(row)
    assert not unlock(prior, row, now=now)
    assert row == before


def test_synthesized_title_replaces_fragment_titles_once_unlocked():
    row = rebuilt()
    assert unlock(card('Background chatter'), row)
    notes_row = {**row, 'v3_derived': True}
    assert quality_levers.synthesized_title(notes_row, 'Background chatter', 'Garden plan') == 'Garden plan'
    # A stale notes proposal never replaces the stale title with another stale one.
    assert quality_levers.synthesized_title(notes_row, 'Background chatter', 'Unclear speech') == 'Background chatter'
    assert quality_levers.synthesized_title(notes_row, 'Background chatter', 'Nearby room talk') == 'Background chatter'
    # Locked, user-titled, real-titled and legacy rows keep their title.
    locked = {**notes_row, 'title_locked': True}
    assert quality_levers.synthesized_title(locked, 'Background chatter', 'Garden plan') == 'Background chatter'
    titled = SimpleNamespace(v3_derived=True, user_title='Mine', title_locked=False)
    assert quality_levers.synthesized_title(titled, 'Background chatter', 'Garden plan') == 'Background chatter'
    assert quality_levers.synthesized_title(notes_row, 'Release plan', 'Garden plan') == 'Release plan'
    legacy = {'v3_derived': False}
    assert quality_levers.synthesized_title(legacy, 'Background chatter', 'Garden plan') == 'Background chatter'


async def _published(builder, monkeypatch, *, title, original, **extra):
    committed, calls = builder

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
        status='completed',
        tile_state='done',
        v3_process_pending=False,
        v3_notes_written=True,
        summary_covers_through=row['finished_at'],
        title_locked=True,
        structured={**row['structured'], 'title': title},
        **extra,
    )
    existing[row['id']] = row
    cache[:] = committed[-1][5]
    return committed, calls, recording, cache


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'title,extra,retitled,rewrites',
    [
        ('Unclear speech', {}, True, 1),
        ('Background chatter', {'v3_rewrites': 1}, True, 2),
        ('Release plan', {}, False, 1),
        ('Unclear speech', {'user_title': 'Mine'}, False, 1),
        ('Unclear speech', {'v3_rewrites': 2}, False, 2),
    ],
    ids=['placeholder', 'fragment-second-rewrite', 'real-title', 'user-title', 'cap-spent'],
)
async def test_rebuild_unlocks_only_a_grown_stale_title(builder, monkeypatch, title, extra, retitled, rewrites):
    committed, _calls, recording, _cache = await _published(
        builder, monkeypatch, title=title, original='garden plan ' * 40, **extra
    )
    recording['transcript_segments'].append({'text': 'late garden detail ' * 80, 'start': 4, 'end': 8})
    await service.reconcile('u')
    row = committed[-1][4][0]
    assert row['title_locked'] is (not retitled)
    assert row['structured']['title'] == title  # the notes pass, not the rebuild, replaces it
    assert row.get('v3_rewrites', 0) == rewrites
    if retitled:
        assert row['v3_process_pending'] is True and row['summary_covers_through'] is None


@pytest.mark.asyncio
async def test_retitle_leaves_outline_calls_and_cache_keys_byte_identical(builder, monkeypatch):
    # Settled reuse (OMI_V3_OUTLINE_COMPACT_REUSE) rebuilds a settled stretch's outline from its card titles by design.
    monkeypatch.setenv('OMI_V3_OUTLINE_COMPACT_REUSE', 'off')
    seen = []
    for title in ('Release plan', 'Unclear speech'):
        committed, calls, recording, _cache = await _published(
            builder, monkeypatch, title=title, original='garden plan ' * 40
        )
        before = len(calls)
        recording['transcript_segments'].append({'text': 'late garden detail ' * 80, 'start': 4, 'end': 8})
        await service.reconcile('u')
        seen.append((len(calls) - before, repr(committed[-1][5]), committed[-1][4][0]['title_locked']))
    (control_calls, control_cache, control_lock), (calls_made, cache, lock) = seen
    assert (calls_made, cache) == (control_calls, control_cache)
    assert control_lock is True and lock is False


@pytest.mark.parametrize(
    'title,compound',
    [
        ('Grocery Plans and Car Repair Quote', True),
        ('Dinner with Sam & Budget Review', True),
        ('Garden Layout / Tax Filing Deadline', True),
        ('Weekend Hike, Quarterly Sales Numbers', True),
        ('Budget and Timeline Review', False),
        ('Pros and Cons of Remote Work', False),
        ('Paris, Rome, and Berlin Trip', False),
        ('Q&A Session Prep', False),
        ('24/7 Support Plan', False),
        ('Release plan', False),
        ('', False),
    ],
)
def test_compound_title_flags_only_two_multiword_subjects(title, compound):
    assert retitle.compound_title(title) is compound


def settling(**extra):
    return {'v3_derived': True, 'title_locked': True, 'tile_state': 'writing', **extra}


@pytest.mark.parametrize(
    'current,proposed,expected',
    [
        ('Grocery Plans and Car Repair Quote', 'Car repair quote', 'Car repair quote'),
        ('Unclear speech', 'Garden plan', 'Garden plan'),
        ('Recording · 9:41', 'Garden plan', 'Garden plan'),
        # A compound outline title takes only a single-subject notes title; a stale one takes either.
        (
            'Grocery Plans and Car Repair Quote',
            'Grocery Lists and Car Repair Notes',
            'Grocery Plans and Car Repair Quote',
        ),
        ('Unclear speech', 'Grocery Lists and Car Repair Notes', 'Grocery Lists and Car Repair Notes'),
        ('Grocery Plans and Car Repair Quote', 'Unclear speech', 'Grocery Plans and Car Repair Quote'),
        ('Grocery Plans and Car Repair Quote', '', 'Grocery Plans and Car Repair Quote'),
        # A single-subject outline title never changes, so Home never flickers.
        ('Release plan', 'Garden plan', 'Release plan'),
        ('Budget and Timeline Review', 'Garden plan', 'Budget and Timeline Review'),
    ],
)
def test_first_settling_notes_polish_a_locked_stale_or_compound_title(current, proposed, expected):
    assert quality_levers.synthesized_title(settling(), current, proposed) == expected


@pytest.mark.parametrize(
    'extra',
    [
        {'tile_state': 'done'},
        {'tile_state': 'live'},
        {'tile_state': None},
        {'v3_rewrites': 1},
        {'user_title': 'Grocery Plans and Car Repair Quote'},
        {'starred': True},
        {'v3_derived': None},
    ],
)
def test_locked_title_polish_needs_a_first_settling_pass_with_no_user_authority(extra):
    current = 'Grocery Plans and Car Repair Quote'
    assert quality_levers.synthesized_title(settling(**extra), current, 'Car repair quote') == current


@pytest.mark.parametrize('current', ['Brief Japanese exchange', 'かなかな', 'Airport shuttle'])
def test_first_notes_use_the_already_generated_grounded_title(monkeypatch, current):
    data = settling(transcript_segments=[{'text': 'The garden needs watering. ' * 40}])

    def choose(**extra):
        return quality_levers.synthesized_title(
            {**data, **extra}, current, 'Garden irrigation', overview='The garden needs watering.'
        )

    assert choose() == 'Garden irrigation'
    for fields in (
        dict(starred=True),
        dict(tile_state='done'),
        dict(user_title='Mine'),
        dict(v3_rewrites=1),
        dict(transcript_segments=[]),
    ):
        assert choose(**fields) == current
    monkeypatch.setenv('CONVERSATIONS_V3_NOTES_RETITLE', 'off')
    assert choose() == current


def test_notes_retitle_counts_unspaced_script_words_like_the_home_floor():
    # 200 unspaced characters in one segment: one whitespace word, but 200 Home-floor units.
    data = settling(transcript_segments=[{'text': '庭' * 200}])
    chosen = quality_levers.synthesized_title(
        data, 'Airport shuttle', 'Garden irrigation', overview='Garden irrigation plan.'
    )
    assert chosen == 'Garden irrigation'


def test_notes_retitle_spares_supported_titles_and_rejects_unrelated_proposals():
    data = settling(transcript_segments=[{'text': 'The garden needs watering. ' * 40}])
    for current, candidate in [('Garden supplies', 'Garden irrigation'), ('Airport shuttle', 'Lunch menus')]:
        assert (
            quality_levers.synthesized_title(data, current, candidate, overview='The garden needs watering.') == current
        )


def test_title_polish_follows_the_owner_perspective_kill_switch(monkeypatch):
    monkeypatch.setenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, 'off')
    assert quality_levers.synthesized_title(settling(), 'Unclear speech', 'Garden plan') == 'Unclear speech'


def test_title_polish_reads_a_conversation_model_too():
    model = SimpleNamespace(v3_derived=True, title_locked=True, tile_state='writing', v3_rewrites=0, user_title=None)
    assert quality_levers.synthesized_title(model, 'Unclear speech', 'Garden plan') == 'Garden plan'


BOARD = 'The board approved spending above the limit. An investor asked for a board seat.'


def japanese(**extra):
    speech = [{'text': 'The board approved spending. ' * 50}]
    return settling(**{'language': 'en', 'transcript_segments': speech, **extra})


@pytest.mark.parametrize('extra', [{}, {'v3_rewrites': 1, 'v3_notes_written': True}, {'v3_rewrites': 2}])
def test_notes_replace_a_title_naming_another_language(monkeypatch, extra):
    def choose(current='Brief Japanese exchange', proposed='Board seat request', **fields):
        return quality_levers.synthesized_title(japanese(**{**extra, **fields}), current, proposed, overview=BOARD)

    assert choose() == 'Board seat request'
    assert choose(proposed='Lunch menus') == 'Brief Japanese exchange'  # the notes do not support it
    for fields in ({'user_title': 'Mine'}, {'starred': True}, {'tile_state': 'done'}):
        assert choose(**fields) == 'Brief Japanese exchange'
    if extra:  # a late rewrite: only the language rule applies
        assert choose(current='Airport shuttle') == 'Airport shuttle'
        for language in ('ja', 'multi', None):
            assert choose(language=language) == 'Brief Japanese exchange'
        monkeypatch.setenv('CONVERSATIONS_V3_RETITLE_LANG_MISMATCH', 'off')
        assert choose() == 'Brief Japanese exchange'


def test_language_mismatch_spares_a_talk_about_the_language():
    overview = 'They compared Japanese lesson prices.'
    assert not retitle.language_mismatch({'language': 'en'}, 'Japanese lessons', overview)
    assert not retitle.language_mismatch({'language': 'en'}, 'Japanese board seat', BOARD)
    assert not retitle.language_mismatch({'language': 'en'}, 'Brief Japanese exchange', '')
    assert retitle.language_mismatch({'language': 'en-US'}, 'Brief Japanese exchange', BOARD)


def test_new_speech_on_a_mismatched_card_owes_one_bounded_rewrite_and_keeps_the_lock(monkeypatch):
    prior = card('Brief Japanese exchange', language='en')
    prior['structured']['overview'] = BOARD
    row = rebuilt()
    assert unlock(prior, row, before=1000, words=1010)
    assert row['title_locked'] is True
    assert not unlock(prior, rebuilt(), before=1000, words=1000)  # nothing new was said
    assert not unlock({**prior, 'v3_rewrites': late_absorb.MAX_REWRITES}, rebuilt(), before=1000, words=1010)
    assert not unlock({**prior, 'user_title': 'Mine'}, rebuilt(), before=1000, words=1010)
    for switch in ('CONVERSATIONS_V3_RETITLE_LANG_MISMATCH', 'CONVERSATIONS_V3_NOTES_RETITLE'):
        with monkeypatch.context() as patch:
            patch.setenv(switch, 'off')
            assert not unlock(prior, rebuilt(), before=1000, words=1010)


def titled(cid, minutes, title='Ski Rentals and Lift Passes', **extra):
    start = END + timedelta(minutes=minutes)
    return {
        **settling(id=cid, language='en', status='processing', v3_process_pending=True, home_hidden=False),
        'started_at': start,
        'finished_at': start + timedelta(minutes=10),
        'structured': {'title': title},
        'transcript_segments': [{'text': 'You taught a beginner to turn on the slope. ' * 30}],
        **extra,
    }


SETTLED = {'tile_state': 'done', 'status': 'completed', 'v3_process_pending': False, 'v3_notes_written': True}


def test_later_neighbour_with_the_same_title_takes_its_notes_title():
    first, second = titled('a', 0), titled('b', 14)
    retitle.mark_repeats([second, first], {})
    assert not first.get(retitle.REPEATS_FIELD) and second[retitle.REPEATS_FIELD] is True
    overview = 'You taught a beginner to turn on the slope and leave the lift.'

    def choose(row, proposed):
        return quality_levers.synthesized_title(row, row['structured']['title'], proposed, overview=overview)

    assert choose(second, 'Teaching a beginner to turn') == 'Teaching a beginner to turn'
    assert choose(second, 'Ski rentals and lift passes.') == 'Ski Rentals and Lift Passes'
    assert choose({**second, 'user_title': 'Mine'}, 'Teaching a beginner to turn') == 'Ski Rentals and Lift Passes'


@pytest.mark.parametrize(
    'neighbour,marked',
    [
        (titled('a', -14, **SETTLED), True),
        (titled('a', 14, **SETTLED), True),  # already settled: this card is the one still being named
        (titled('a', -31, **SETTLED), False),
        (titled('a', -14, title='Lunch at the lodge', **SETTLED), False),
        (titled('a', -14, **{**SETTLED, 'home_hidden': True}), False),
        (titled('a', -14, **{**SETTLED, 'deleted': True}), False),
    ],
    ids=['before', 'after', 'over-20-minutes', 'other-title', 'hidden', 'deleted'],
)
def test_stored_neighbours_decide_a_repeat(monkeypatch, neighbour, marked):
    row = titled('b', 0)
    retitle.mark_repeats([row], {'a': neighbour})
    assert bool(row.get(retitle.REPEATS_FIELD)) is marked
    monkeypatch.setenv('CONVERSATIONS_V3_RETITLE_LANG_MISMATCH', 'off')
    retitle.mark_repeats([row], {'a': neighbour})
    assert not row.get(retitle.REPEATS_FIELD)


def test_settled_and_placeholder_cards_are_never_marked():
    settled = titled('b', 0, **SETTLED)
    retitle.mark_repeats([settled], {'a': titled('a', -14, **SETTLED)})
    vague = titled('d', 0, title='Unclear speech')
    retitle.mark_repeats([vague], {'c': titled('c', -14, title='Unclear speech', **SETTLED)})
    assert retitle.REPEATS_FIELD not in settled and retitle.REPEATS_FIELD not in vague


@pytest.mark.asyncio
async def test_builder_pass_commits_the_mark_on_the_later_of_two_same_titled_cards(builder, monkeypatch):
    committed, _calls = builder

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return AT + timedelta(hours=1)

    monkeypatch.setattr(service, 'datetime', Clock)
    speech = [{'text': 'garden plan ' * 100, 'start': 0, 'end': 10}]
    later = AT + timedelta(minutes=20)
    recordings = {
        'r': source(transcript_segments=speech),
        's': source('s', started_at=later, finished_at=later + timedelta(seconds=10), transcript_segments=speech),
    }
    monkeypatch.setattr(store, 'load', lambda *a, **kw: (recordings, {}, []))
    await service.reconcile('u')
    first, second = sorted(committed[-1][4], key=lambda row: row['started_at'])
    assert first['structured']['title'] == second['structured']['title'] == 'A plan'
    assert not first.get(retitle.REPEATS_FIELD) and second[retitle.REPEATS_FIELD] is True
