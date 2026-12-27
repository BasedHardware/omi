"""Speech after a published card never takes that card's outline (``CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD``).

On 2026-12-22 a card published at 4:18 PM was followed 138 s later by unrelated speech in the same stretch. The paid
outline was stretched over the new lines, the new card copied its title and line, and the copied overview then stayed
after the title was corrected. Synthetic rows only.
"""

from datetime import timedelta

import pytest

from utils.conversations.v3 import outline_reuse, planner
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, reconcile_at, speech
from tests.unit.test_conversations_v3_outline_compact_reuse import ENTRIES, Owners, P, group, paid_row
from tests.unit.test_conversations_v3_section_clip import NOW, entry, stretch
from tests.unit.test_conversations_v3_successor_hold import land, real_loader, recording_row, seal

SWITCH = 'CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD'
AT = group(1)['lines'][0]['start']


@pytest.fixture(autouse=True)
def default_switch(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')


def card(cid, first, last, status='completed'):
    """A card holding lines ``first``..``last`` (0-based) of ``group``."""
    return {
        'id': cid,
        'status': status,
        'started_at': AT + timedelta(seconds=60 * first),
        'finished_at': AT + timedelta(seconds=60 * last + 30),
    }


# ---- growth reuse


@pytest.mark.parametrize(
    'cards,reused',
    [
        ([card('p', 0, 9)], False),  # a new card would start right after the published one
        ([card('p', 0, 9), card('q', 10, 11, 'in_progress')], False),  # it already has an unnamed open card
        ([card('p', 0, 9, 'in_progress')], True),  # the open card simply grows
        ([card('p', 0, 5), card('q', 6, 9, 'in_progress')], True),  # an open tail, already outlined, grows
        ([card('p', 0, 11)], True),  # the published card already owns every new line
        ([], True),
    ],
)
def test_growth_is_reused_unless_it_starts_a_card_after_a_published_one(cards, reused):
    assert (outline_reuse.growth_reuse(group(12), paid_row(10), P, Owners(cards)) is not None) is reused


def test_growth_guard_off_restores_the_shared_outline(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    reused = outline_reuse.growth_reuse(group(12), paid_row(10), P, Owners([card('p', 0, 9)]))
    assert [e['title'] for e in reused] == [e['title'] for e in ENTRIES]


def test_finished_stretch_that_grew_buys_a_final_outline_with_guard_on(monkeypatch):
    finished = {**group(12), 'finished': True}
    assert outline_reuse.growth_reuse(finished, paid_row(10), P, Owners([card('p', 0, 9, 'in_progress')])) is None
    # Unchanged line count on finish still reuses its paid outline.
    assert outline_reuse.growth_reuse({**group(10), 'finished': True}, paid_row(10), P, Owners([])) is not None
    monkeypatch.setenv(SWITCH, 'off')
    assert outline_reuse.growth_reuse(finished, paid_row(10), P, Owners([card('p', 0, 9, 'in_progress')])) is not None


# ---- fragments around a published card


def fragments(*entries):
    """30 turns around a card published over 300..600 s (turns 11 to 20): each window's name, in order."""
    outlined = entries or [entry(people=['Ann'])]
    windows = planner.windows(stretch(), [list(outlined)], cohesion=True)
    published = {
        'id': 'p',
        'status': 'completed',
        'v3_derived': True,
        'v3_recording_ids': ['r'],
        'started_at': NOW + timedelta(seconds=300),
        'finished_at': NOW + timedelta(seconds=600),
        'transcript_segments': [],
        'structured': {'title': 'Published'},
    }
    claims = [{'conversation_id': 'p', 'start': published['started_at'], 'end': published['finished_at']}]
    kept = planner.preserve_finished_windows(windows, {'p': published}, {'r': {'claims': claims}})
    return [(w['title'], w['line'], w['people']) for w in kept]


def test_only_the_fragment_the_topic_starts_on_keeps_its_name():
    before, published, after = fragments()
    assert before == ('Event', 'An event.', ['Ann'])
    assert published[0] == 'Published'
    assert after == ('', '', [])


@pytest.mark.parametrize('turns', [3, 25])  # the joined window is named after its longest topic, either one
def test_a_fragment_takes_the_name_of_its_own_topic(turns):
    # One sit-down joins both topics into one window; the published card cuts it in two again.
    first = entry(title='Kitchen', line='A recipe.')
    second = entry(max(21, 30 - turns), title='Radio', line='A broadcast.')
    before, _, after = fragments(first, second)
    assert before[:2] == ('Kitchen', 'A recipe.')
    assert after[:2] == ('Radio', 'A broadcast.')


def test_fragment_guard_off_restores_the_copied_name(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    assert fragments()[2] == ('Event', 'An event.', ['Ann'])


# ---- the overview goes with its title


def rebuilt(line='A new line.', title='New topic', **prior):
    recording = {
        'id': 'r',
        'recording': True,
        'started_at': NOW,
        'transcript_segments': [{'id': 't', 'text': 'synthetic turn', 'start': 0, 'end': 20, 'is_user': True}],
    }
    line_row = {'conversation_id': 'r', 'start': NOW, 'end': NOW + timedelta(seconds=20), 'text': 'synthetic turn'}
    window = {
        **entry(title=title, line=line),
        'lines': [{**line_row, 'segment': recording['transcript_segments'][0]}],
        'finished': True,
    }
    existing = {
        'id': 'c',
        'status': 'in_progress',
        'started_at': NOW,
        'finished_at': NOW + timedelta(seconds=20),
        'structured': {'title': 'Old topic', 'overview': 'The old line.'},
        **prior,
    }
    structured = planner.build('u', window, {'r': recording}, existing)['structured']
    return structured['title'], structured['overview']


def test_a_replaced_title_replaces_its_outline_only_overview(monkeypatch):
    assert rebuilt() == ('New topic', 'A new line.')
    monkeypatch.setenv(SWITCH, 'off')
    assert rebuilt() == ('New topic', 'The old line.')


@pytest.mark.parametrize(
    'fields',
    [
        {'v3_notes_written': True},
        {'summary_covers_through': NOW + timedelta(seconds=20)},
        {'title_locked': True},
        {'starred': True},
    ],
)
def test_written_notes_and_kept_titles_keep_their_overview(fields):
    assert rebuilt(**fields)[1] == 'The old line.'


def test_the_same_title_keeps_its_overview():
    assert rebuilt(title='Old topic') == ('Old topic', 'The old line.')


# ---- the incident, through the real loader, builder and commit


@pytest.mark.asyncio
@pytest.mark.parametrize('switch,title,overview', [('on', 'Radio', 'A broadcast.'), ('off', 'Kitchen', 'A recipe.')])
async def test_unrelated_speech_after_a_published_card_gets_its_own_outline(
    strict, monkeypatch, switch, title, overview
):
    monkeypatch.setenv(SWITCH, switch)
    loader = real_loader(strict, monkeypatch)

    async def capture(cid, start, turns, landed, entries):
        segments = [{**s, 'id': cid + s['id']} for s in speech(turns)]
        end = start + timedelta(seconds=segments[-1]['end'])
        strict.rows[path(cid)] = recording_row(cid, start, finished_at=end)
        seal(strict, cid, end + timedelta(seconds=120))
        land(strict, cid, segments, landed)
        for wait in (1, 302):
            now = landed + timedelta(seconds=wait)
            await reconcile_at(strict, monkeypatch, now, outline_entries=entries, loader=loader)
        return end

    kitchen = entry(title='Kitchen', line='A recipe.')
    end = await capture('a', T0, 6, T0 + timedelta(seconds=330), [kitchen])
    (first,) = derived(strict)
    assert not planner.is_unlocked(first) and first['structured']['title'] == 'Kitchen'

    radio = entry(7, title='Radio', line='A broadcast.')
    await capture('b', end + timedelta(seconds=138), 4, T0 + timedelta(seconds=700), [kitchen, radio])
    first, second = derived(strict)
    assert first['structured']['title'] == 'Kitchen' and second['v3_recording_ids'] == ['b']
    assert (second['structured']['title'], second['structured']['overview']) == (title, overview)


def test_matching_topic_titles_do_not_share_overviews_or_people():
    first = entry(title='Planning', line='First agenda.', people=['A'])
    last = entry(21, title='Planning', line='Second agenda.', people=['A', 'B'])
    before, _, after = fragments(first, last)
    assert after == ('Planning', 'Second agenda.', ['A', 'B'])
    assert before == ('Planning', 'First agenda.', ['A'])
