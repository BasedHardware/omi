"""A summary written while its owner waits uses and returns no line of a piece they deleted."""

from functools import partial
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import Aborted

from database import conversations_v3_leases as leases, conversations_v3_processing as writers
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database.firestore_transaction_retry import FirestoreContentionExhausted
from routers import conversations as routes
from tests.support.summary_open import NOTES, done, nothing_deleted_in, opened, recaps  # noqa: F401
from tests.unit.test_conversations_v3_transactions import strict  # noqa: F401
from tests.unit.test_cut_card_rebuild import LINES, _claim, _delete, _set_lines, _undelete, card  # noqa: F401
from tests.unit.test_recording_reader_visibility import AT, UID, store  # noqa: F401
from utils.conversations.v3 import policy, service, summary


@pytest.mark.asyncio
async def test_a_card_without_a_deleted_piece_is_summarized_and_saved(store, card, opened):  # noqa: F811
    _undelete(store)
    frames = await opened.open()
    assert opened.read == [[line['text'] for line in LINES]]
    assert done(frames)['structured'] == NOTES and opened.saved == [NOTES]


@pytest.mark.asyncio
@pytest.mark.parametrize('stored', ['missing', 'stale', 'fresh'])
async def test_a_cut_card_answers_with_what_its_owner_sees_and_starts_no_model(card, opened, stored):  # noqa: F811
    if stored != 'missing':
        card['summary_covers_through'] = card['finished_at'] if stored == 'fresh' else AT.replace(year=AT.year - 1)
    frames = await opened.open()
    assert done(frames)['structured'] == {'title': '', 'overview': ''}
    nothing_deleted_in(frames)
    assert opened.read == opened.saved == opened.failed == []
    assert opened.released


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['between its lines', 'without notes'])
async def test_any_other_cut_card_starts_no_model_either(card, opened, case):  # noqa: F811
    if case == 'without notes':
        card['structured'] = {'title': '', 'overview': ''}  # As blank as what its owner sees.
    else:
        _set_lines(card, [LINES[0], LINES[2]])
    frames = await opened.open()
    assert frames[-1].startswith('done: ')
    nothing_deleted_in(frames)
    assert opened.read == opened.saved == opened.failed == [] and opened.released


@pytest.mark.asyncio
async def test_a_card_with_no_line_left_is_not_found(store, card, opened):  # noqa: F811
    row = routes._get_valid_conversation_by_id(UID, 'visible')
    store._rows['source'].update(claims=[], deleted_spans=[_claim('gone', 0, 10)])
    frames = [frame async for frame in summary.stream(UID, row, token='token')]
    assert frames == ['error: {"detail":"Conversation not found"}\n\n']
    assert opened.read == opened.saved == opened.failed == [] and opened.released


@pytest.mark.asyncio
@pytest.mark.parametrize('when', ['before', 'during'])
@pytest.mark.parametrize('what', ['deleted', 'unreadable'])
async def test_a_deletion_after_the_open_saves_nothing_and_marks_no_failure(
    store, card, opened, when, what  # noqa: F811
):
    _undelete(store)
    row = routes._get_valid_conversation_by_id(UID, 'visible')

    def change():
        if what == 'deleted':
            _delete(store)
        else:
            store.unreadable = True

    if when == 'before':
        change()
    else:
        opened.during = change
    frames = [frame async for frame in summary.stream(UID, row, token='token')]
    assert len(opened.read) == (when == 'during')
    assert opened.saved == opened.failed == [] and opened.released
    nothing_deleted_in(frames)
    if (when, what) == ('before', 'deleted'):
        assert done(frames)['structured'] == {'title': '', 'overview': ''}
    else:
        assert 'Summary unavailable' in frames[-1] and 'new notes' not in ''.join(frames)


@pytest.mark.asyncio
@pytest.mark.parametrize('when', ['before', 'during'])
async def test_a_live_recap_uses_no_deleted_line(store, card, opened, recaps, when):  # noqa: F811
    _undelete(store)
    row = routes._get_valid_conversation_by_id(UID, 'visible')
    if when == 'before':
        _delete(store)
    else:
        opened.during = lambda: _delete(store)
    frames = [frame async for frame in summary.stream(UID, row, token='token', live=True)]
    assert len(opened.read) == (when == 'during') and opened.saved == []
    nothing_deleted_in(frames)
    if when == 'before':
        assert done(frames)['structured'] == {}
    else:
        assert 'Summary unavailable' in frames[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize('cut', [False, True])
async def test_a_saved_live_recap_of_a_deleted_line_is_not_sent(store, card, opened, recaps, cut):  # noqa: F811
    recap = {'structured': {'overview': 'withdrawn words'}, 'summary_covers_through': AT}
    recaps.saved = [recap]
    if not cut:
        _undelete(store)
    frames = await opened.open(live=True)
    assert done(frames)['structured'] == ({} if cut else recap['structured'])
    assert opened.read == [] and opened.released


@pytest.mark.asyncio
async def test_a_recap_saved_since_the_open_is_not_sent_either(store, card, opened, recaps):  # noqa: F811
    recaps.saved = [None, {'structured': {'overview': 'withdrawn words'}, 'summary_covers_through': AT}]
    frames = await opened.open(live=True)
    assert done(frames)['structured'] == {} and recaps.reads == 2
    assert opened.read == [] and [args[-1] for args in opened.released] == ['token']


@pytest.mark.asyncio
@pytest.mark.parametrize('leased', [False, True])
async def test_a_recap_is_not_sent_once_the_account_lost_it(
    store, card, opened, recaps, monkeypatch, leased  # noqa: F811
):
    _undelete(store)
    recaps.saved = [None] * leased + [{'structured': {'overview': 'recap'}, 'summary_covers_through': AT}]
    read = summary.media_disclosure.read_card

    def switched_off(*args, **kwargs):
        recaps.allowed = False
        return read(*args, **kwargs)

    monkeypatch.setattr(summary.media_disclosure, 'read_card', switched_off)
    observed = []
    row = routes._get_valid_conversation_by_id(UID, 'visible')
    stream = summary.stream(UID, row, token='token', live=True, observation=SimpleNamespace(record=observed.append))
    assert [frame async for frame in stream] == ['error: {"detail":"live_recap_unavailable"}\n\n']
    assert observed == ['cohort_revoked'] and len(opened.released) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['whole', 'cut', 'unreadable'])
async def test_a_recap_counts_as_sent_only_if_it_was(store, card, opened, recaps, case):  # noqa: F811
    if case == 'whole':
        _undelete(store)
    recaps.saved = [{'structured': {'overview': 'recap'}, 'summary_covers_through': AT}]
    row, observed = routes._get_valid_conversation_by_id(UID, 'visible'), []
    store.unreadable = case == 'unreadable'
    stream = summary.stream(UID, row, token='token', live=True, observation=SimpleNamespace(record=observed.append))
    assert len([frame async for frame in stream]) == 1
    assert observed == [{'whole': 'cache_hit', 'cut': 'no_eligible_input', 'unreadable': 'stream_failed'}[case]]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['poll', 'refused', 'unreadable'])
async def test_every_answer_from_the_store_leaves_the_deleted_piece_out(
    store, card, opened, monkeypatch, case
):  # noqa: F811
    row = routes._get_valid_conversation_by_id(UID, 'visible')

    async def refused(*args, **kwargs):
        return None

    monkeypatch.setattr(summary, 'prepare', refused)
    store.unreadable = case == 'unreadable'
    frames = [frame async for frame in summary.stream(UID, row, allow_generation=case != 'poll')]
    assert opened.read == [] and len(frames) == 1
    nothing_deleted_in(frames)
    if case == 'unreadable':
        assert 'Summary unavailable' in frames[0]
    else:
        assert done(frames)['structured'] == {'title': '', 'overview': ''}


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['notes', 'live recap'])
async def test_a_piece_deleted_before_the_model_starts_is_not_given_to_it(
    store, card, opened, monkeypatch, request, kind  # noqa: F811
):
    _undelete(store)
    if kind == 'live recap':
        request.getfixturevalue('recaps')
    kept = service.renew_until_done

    def started(*args):  # The writer is queued, and has not run yet.
        _delete(store)
        return kept(*args)

    monkeypatch.setattr(service, 'renew_until_done', started)
    frames = await opened.open(live=kind == 'live recap')
    assert 'Summary unavailable' in frames[-1]
    assert opened.read == opened.saved == opened.failed == [] and opened.released


SECTION = '## H\n\nnew notes'


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['nothing', 'deleted', 'unreadable'])
async def test_text_the_model_wrote_before_a_deletion_is_not_sent_after_it(store, card, opened, change):  # noqa: F811
    _undelete(store)

    def during():
        opened.emit_title('early title')
        if change == 'deleted':
            _delete(store)
        store.unreadable = change == 'unreadable'
        opened.emit(SECTION)

    def saving():
        store.unreadable = False

    opened.during, opened.saving = during, saving
    frames = await opened.open()
    text = [frame for frame in frames if frame.startswith(('title: ', 'data: '))]
    section = summary.section_frame(SECTION)
    if change == 'deleted':
        assert text == [] and 'Summary unavailable' in frames[-1] and opened.saved == []
        return
    # What could not be checked in time is sent once, after the save that checked it.
    assert text == [*(['title: early title\n\n'] if change == 'nothing' else []), section]
    assert (frames.index(section) > frames.index('stage: finalizing\n\n')) == (change == 'unreadable')
    assert done(frames)['structured'] == NOTES and opened.saved == [NOTES]


@pytest.mark.asyncio
async def test_after_a_failed_check_the_rest_comes_once_and_in_order(store, card, opened, monkeypatch):  # noqa: F811
    _undelete(store)
    names = ['A', 'B', 'B', 'C']
    monkeypatch.setitem(NOTES, 'sections', [{'heading': name, 'body_markdown': 'text'} for name in names])
    frame = {name: summary.section_frame(f'## {name}\n\ntext') for name in names}
    read, checks = summary.media_disclosure.read_card, []

    def second_fails(*args, **kwargs):
        checks.append(None)
        if opened.read and len(checks) == first + 2:
            raise summary.media_disclosure.CardUnreadable
        return read(*args, **kwargs)

    def during():
        nonlocal first
        first = len(checks)
        for name in dict.fromkeys(names):
            opened.emit(f'## {name}\n\ntext')

    first, opened.during = 0, during
    monkeypatch.setattr(summary.media_disclosure, 'read_card', second_fails)
    frames = await opened.open()
    text = [one for one in frames if one.startswith(('data: ', 'stage: finalizing'))]
    assert text == [frame['A'], 'stage: finalizing\n\n', frame['B'], frame['C']]


@pytest.mark.asyncio
async def test_a_save_that_lost_every_attempt_is_not_a_failed_summary(store, card, opened):  # noqa: F811
    _undelete(store)

    def saving():
        raise FirestoreContentionExhausted('synthetic')

    opened.saving = saving
    frames = await opened.open()
    assert 'Summary unavailable' in frames[-1] and opened.saved == opened.failed == [] and opened.released


@pytest.mark.asyncio
@pytest.mark.parametrize('live', [False, True])
@pytest.mark.parametrize('lines', [LINES, [LINES[0], LINES[2]]], ids=['on a line', 'between lines'])
async def test_the_save_itself_checks_again(store, card, opened, request, live, lines):  # noqa: F811
    _undelete(store)
    _set_lines(card, lines)
    if live:
        request.getfixturevalue('recaps')
    opened.saving = lambda: _delete(store)
    frames = await opened.open(live=live)
    assert len(opened.read) == 1 and opened.saved == opened.failed == []
    assert 'Summary unavailable' in frames[-1] and 'new notes' not in ''.join(frames)


@pytest.mark.asyncio
@pytest.mark.parametrize('live', [False, True])
async def test_a_line_the_page_leaves_out_is_not_summarized(store, card, opened, request, live):  # noqa: F811
    store._rows['source'].update(claims=[_claim('visible', 0.5, 10)], deleted_spans=[])
    page = routes.media_disclosure.read_card(UID, 'visible', dict(card, transcript_segments=LINES), owner=True)
    assert not page.cut and [line['id'] for line in page.view['transcript_segments']] == ['b', 'c']
    if live:
        request.getfixturevalue('recaps')
    frames = await opened.open(live=live)
    assert done(frames)['structured'] == ({} if live else {'title': '', 'overview': ''})
    assert opened.read == opened.saved == opened.failed == [] and opened.released


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['a word shared with another card', 'an old card without claims'])
async def test_a_card_its_page_shows_in_full_is_summarized(store, card, opened, case):  # noqa: F811
    _undelete(store)
    if case.startswith('a word'):
        store._rows['neighbour'] = dict(store._rows['visible'], id='neighbour')
        store._rows['source'].update(claims=[_claim('visible', 0, 4), _claim('neighbour', 4, 10)])
    else:
        store._rows['source'].update(claims=[])
    frames = await opened.open()
    assert opened.read == [[line['text'] for line in LINES]] and opened.saved == [NOTES]
    assert done(frames)['structured'] == NOTES
    card['summary_covers_through'] = card['finished_at']
    stored = done(await opened.open())
    assert stored['structured'] == card['structured'] and stored['summary_covers_through'] == str(card['finished_at'])


@pytest.mark.asyncio
@pytest.mark.parametrize('cut', ['', 'deleted', 'a line of another card'])
@pytest.mark.parametrize('gated', [False, True])
async def test_the_open_outlines_only_a_card_shown_in_full(store, card, opened, monkeypatch, cut, gated):  # noqa: F811
    card.update(v3_unlocked=True, v3_unopened=gated)
    if cut != 'deleted':
        _undelete(store)
    if cut == 'a line of another card':
        store._rows['source'].update(claims=[_claim('visible', 0.5, 10)], deleted_spans=[])
    outlined, promoted, leased = [], [], []

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def reconcile(uid, conversation_id, **kwargs):
        outlined.append(conversation_id)
        return 'done'

    async def prepare(uid, row, **kwargs):
        leased.append(row['id'])
        return 'token'

    monkeypatch.setattr(routes, 'run_blocking', blocking)
    monkeypatch.setattr(routes, 'require_generated_compute', lambda *args: None)
    monkeypatch.setattr(routes, '_reconcile_detail_open', reconcile)
    monkeypatch.setattr(routes.v3_unopened, 'promote', lambda uid, row: promoted.append(row['id']) or True)
    monkeypatch.setattr(summary, 'prepare', prepare)
    request = SimpleNamespace(headers={'X-Omi-Recording-Detail': '1'}, query_params={})
    response = await routes.conversation_summary_stream('visible', UID, request=request)
    assert outlined == leased == ([] if cut else ['visible'])
    # The task this queues looks at the card again and settles one that holds a deleted piece.
    assert promoted == ['visible'] * gated
    frames = [frame async for frame in response.body_iterator]
    assert opened.read == ([] if cut else [[line['text'] for line in LINES]])
    if cut:
        assert done(frames)['structured'] == {'title': '', 'overview': ''}
        nothing_deleted_in(frames)


@pytest.mark.parametrize('live', [False, True])
def test_a_refused_check_leaves_the_stored_card_as_it_was(strict, monkeypatch, live):  # noqa: F811
    path = ('users', 'u', 'conversations', 'c')
    row = dict(id='c', status='completed', started_at=AT, finished_at=AT, transcript_segments=[{'text': 'words'}])
    strict.rows[path] = dict(row)
    token, checked = leases.acquire('u', 'summary-c', firestore_client=strict), []
    monkeypatch.setattr(policy, 'live_summary_target', lambda row: True)

    def verify(client, transaction, refused=True):
        checked.append((client, transaction is not None, strict.rows[path] == row))
        if refused:
            raise ProcessingPersistenceFenced('synthetic')

    extra = dict(live_input=row) if live else {}
    save = partial(writers.store_summary, 'u', 'c', token, 1, NOTES, AT, firestore_client=strict, **extra)
    with pytest.raises(ProcessingPersistenceFenced):
        save(verify=verify)
    assert strict.rows[path] == row
    save(verify=partial(verify, refused=False))
    assert strict.rows[path] != row and checked == [(strict, True, True)] * 2


def test_every_attempt_of_the_save_checks_again(strict):  # noqa: F811
    path = ('users', 'u', 'conversations', 'c')
    row = dict(id='c', status='completed', started_at=AT, finished_at=AT, transcript_segments=[{'text': 'words'}])
    strict.rows[path] = dict(row)
    token = leases.acquire('u', 'summary-c', firestore_client=strict)
    answers = [Aborted('synthetic'), ProcessingPersistenceFenced('synthetic')]

    def verify(client, transaction):
        raise answers.pop(0)

    with pytest.raises(ProcessingPersistenceFenced):
        writers.store_summary('u', 'c', token, 1, NOTES, AT, firestore_client=strict, verify=verify)
    assert answers == [] and strict.rows[path] == row


def test_the_check_reads_inside_the_transaction_it_is_given(store, card, monkeypatch):  # noqa: F811
    _undelete(store)
    store._rows['neighbour'] = dict(store._rows['visible'], id='neighbour')
    store._rows['source'].update(claims=[_claim('visible', 0, 4), _claim('neighbour', 4, 10)])
    row, used, read = dict(card, transcript_segments=LINES), [], store.get_all

    def get_all(references, field_paths=None, **kwargs):
        used.append(kwargs)
        return read(references, field_paths)

    monkeypatch.setattr(store, 'get_all', get_all)
    routes.media_disclosure.refuse_reduced_card(UID, row, client=store, transaction='tx')
    routes.media_disclosure.refuse_reduced_card(UID, row, client=store)
    assert used == [{'transaction': 'tx'}] * 2 + [{}] * 2  # The recordings, then the marks of the cards beside it.
