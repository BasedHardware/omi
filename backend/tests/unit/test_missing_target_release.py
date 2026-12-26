"""The missing-target release command: one account's held pieces in time order, its report, undo and redo.

The projector, assignment transaction, receipts and release are the real ones on the strict Firestore fake; the
command's ``wait`` is where the projection service runs.
"""

from copy import deepcopy

import pytest

from database import missing_target_placement_reads as reads
from database.owner_edit_fields import OWNER_EDIT_FIELDS
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from scripts import missing_target_release as command
from tests.unit import test_batch_missing_target_placement as T
from tests.unit.fixtures import strict_firestore_transaction as strict
from utils.batch_pipeline import missing_target_placement_guard as guard
from utils.conversations import summary_delivery
from utils.sync.assignment_policy import gate_placed_home

JOBS, RESULTS = T.NAMESPACE + '_jobs', T.NAMESPACE + '_results'
OUTBOX = 'sync_reprocess_outbox'
FIRST = ('first', T.CAPTURE_AT, 10.0, 100)
SECOND = ('second', T.CAPTURE_AT + 20, 10.0, 100)


def account(monkeypatch, units=T.SCRAPS, *, stored=False):
    """Held pieces as production holds them: released by nothing yet and, unless ``stored``, with no hold reason."""
    lane = T.build_lane(monkeypatch, units)
    names = [unit[0] for unit in units]
    for name in names:
        for field in ('projection_redriven_at', 'projection_release_attempts'):
            lane.row(name).pop(field)
    for name in names:
        lane.assign(name)
        if not stored:
            T.as_stored_before_reasons(lane, name)
    real = strict.StrictFirestoreCollection.where
    fields = {T.RUN_FIELD, 'owner_key', 'recovery_state', 'projection_state'}

    def where(collection, *args, filter=None):
        if filter is not None and filter.field_path in fields:
            return T.QueryFake(lane.client.rows, collection._path).where(filter=filter)
        return real(collection, *args, filter=filter)

    monkeypatch.setattr(strict.StrictFirestoreCollection, 'where', where)
    T.admit(monkeypatch)
    lane.names = names
    lane.monkeypatch = monkeypatch
    lane.titles = T.title_replies(monkeypatch, [TITLE] * 99)
    return lane


TITLE = '{"title": "Launch plan", "overview": "They set dates."}'


def pending(lane):
    return [name for name in lane.names if lane.row(name)['projection_state'] == 'pending']


def serve(lane, _seconds=0):
    """The projection service, then the enrichment consumer: each open obligation runs the card's automatic
    processing (its idle title claim and call) and settles."""
    for name in pending(lane):
        lane.assign(name)
    for key, row in list(lane.client.rows.items()):
        if key[0] == OUTBOX and row and not row.get('dormant'):
            cid = row['conversation_id']
            T.process_automatically(lane, lane.monkeypatch, cid)
            card = lane.client.rows[('users', T.OWNER, 'conversations', cid)]
            # The summary receipt the processing write's codec and transaction stamp (summary_delivery).
            write = {key: card.get(key) for key in ('structured', 'processing_tier', 'terminal_no_derived_effects')}
            write['status'] = 'completed'
            summary_delivery.prepare(write, T.OWNER)
            summary_delivery.merge_result(card, write, T.OWNER)
            card.update(write)
            row['dormant'] = True


def run(lane, action='apply', **options):
    if action == 'apply':
        options = {'wait': lambda seconds: serve(lane), 'clock': lambda: lane.clock['now'], **options}
    else:
        options['clock'] = lambda: lane.clock['now']
    return command.execute(lane.projector.store, T.OWNER, action, **options)


def home(lane):
    """What the account shows: each live card's words, title and whether Home lists it."""
    return {
        cid: (
            T.words_of(row) if row.get('transcript_segments') else 0,
            (row.get('structured') or {}).get('title'),
            T.listed_on_home(row),
        )
        for cid, row in lane.conversations_of_owner().items()
        if not row.get('deleted')
    }


@pytest.mark.parametrize('window', [1, command.WINDOW, 20])
def test_one_account_lands_in_time_order_and_drains(monkeypatch, window):
    lane = account(monkeypatch)
    before = deepcopy(lane.client.rows)
    report = run(lane, 'dry_run')
    assert lane.client.rows == before
    assert (report['held'], report['releasable'], report['cards'], report['drained']) == (12, 12, 0, False)
    report = run(lane, window=window)
    assert (report['held'], report['waiting'], report['drained'], report['stop']) == (0, 0, True, None)
    assert (report['cards'], report['short_cards'], report['landed']) == (1, 0, 12)
    assert T.words_of(T.assert_one_conversation(lane, lane.names)) == 156
    assert T.OWNER not in str(report)


def test_at_most_the_window_is_in_flight_oldest_first(monkeypatch):
    lane = account(monkeypatch)
    seen = []
    run(lane, window=3, wait=lambda seconds: (seen.append(pending(lane)), serve(lane)))
    assert seen[0] == lane.names[:3] and max(map(len, seen)) == 3


@pytest.mark.parametrize('dead_before', [None, T.CAPTURE_AT + 90 * 86400])
def test_nothing_but_the_command_releases_or_places_a_piece(monkeypatch, dead_before):
    """The every-minute scan and the nightly redrive refuse an admitted owner's piece as they do today, and a piece
    projection reaches without a release is held again."""
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0)])
    ordinary = ProjectionReleaseStore(lane.projector.store)
    assert not ordinary.release('a', lane.clock['now'], dead_before=dead_before)
    assert lane.row('a')['projection_state'] == 'quarantine_held'
    fresh = T.build_lane(monkeypatch, [('b', T.CAPTURE_AT, 10.0)])
    fresh.row('b').pop('projection_redriven_at')
    T.admit(monkeypatch)
    fresh.assign('b')
    T.assert_held(fresh, 'live_target_not_persisted')


def test_an_expired_hold_is_released_only_past_every_other_fence(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED', 'true')
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0)], stored=True)
    expired = {'held_expired_reason': 'held_expired', 'held_expired_at': lane.clock['now']}
    lane.row('a').update(expired)
    for change in ({'recovery_state': 'redriving'}, {'recovery_state': 'held', 'owner_id': 'someone-else'}):
        job = deepcopy(lane.client.rows[(JOBS, 'a')])
        lane.client.rows[(JOBS, 'a')].update(change)
        before = deepcopy(lane.client.rows)
        # Past the command's own reasons, release's fences still refuse, without an expiry or a ghost settle.
        assert not ProjectionReleaseStore(lane.projector.store).release(
            'a', lane.clock['now'], placeable=lambda *args: True
        )
        assert lane.client.rows == before
        lane.client.rows[(JOBS, 'a')] = job
    monkeypatch.setenv(T.OWNERS, 'someone-else')
    assert lane.why('a') == 'not_admitted' and not lane.release(unit='a')
    T.admit(monkeypatch)
    assert run(lane)['cards'] == 1
    assert lane.row('a')['held_expired_reason'] is None
    # A settled receipt keeps no hold reason.
    assert not {'hold_reason', 'hold_conflict_subtype'} & set(lane.row('a')['projection'])


def test_the_command_never_settles_a_ghost(monkeypatch):
    """A finished piece whose hint still says held, which the ordinary scan may settle."""
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_ENABLED', 'true')
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0)])
    lane.row('a').update(projection={'state': 'ready'}, projection_parts=None)
    lane.client.rows[(JOBS, 'a')].pop('recovery_state')
    T.existing(lane, 'target', T.CAPTURE_AT, T.CAPTURE_AT + 10, status='completed')
    before = deepcopy(lane.client.rows)
    store = ProjectionReleaseStore(lane.projector.store)
    assert not store.release('a', T.CAPTURE_AT + 90 * 86400, placeable=lambda *args: True)
    assert lane.client.rows == before and not store.ghost_settled
    store.release('a', T.CAPTURE_AT + 90 * 86400)
    assert store.ghost_settled


# Replays whole runs per stop point; the [9-1] case sits just over the 1.0 s
# fast-unit CPU guard on CI runners and blocked the merge queue.
@pytest.mark.slow
@pytest.mark.parametrize('window', [1, 8])
@pytest.mark.parametrize('stop_after', range(0, 13, 3))
def test_a_stopped_run_resumes_to_the_same_cards(monkeypatch, window, stop_after):
    whole = account(monkeypatch)
    run(whole, window=window)
    lane = account(monkeypatch)
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) > stop_after:
            raise KeyboardInterrupt  # pieces released a moment ago, or title calls, are still in flight
        serve(lane)

    try:
        run(lane, window=window, wait=wait)
    except KeyboardInterrupt:
        assert run(lane, 'dry_run')['waiting'] == len(pending(lane))
    report = run(lane, window=window)
    assert report['drained'] and not report['short_cards']
    assert sorted(words for words, _, _ in home(lane).values()) == sorted(words for words, _, _ in home(whole).values())


def titled(lane, monkeypatch):
    T.title_replies(monkeypatch, ['{"title": "Launch plan", "overview": "They set dates."}'] * 9)
    for cid, row in lane.conversations_of_owner().items():
        if row.get(T.RUN_FIELD) and not row.get('deleted') and not row.get('home_hidden'):
            T.process_automatically(lane, monkeypatch, cid)


def test_undo_hides_the_cards_and_redo_shows_the_same_cards_and_words(monkeypatch):
    far = T.CAPTURE_AT + 7200
    lane = account(monkeypatch, [*T.SCRAPS, ('lone', far, 10.0), ('scrap', far + 3600, 10.0, 9)])
    T.existing(lane, 'ordinary', T.CAPTURE_AT + 86400, T.CAPTURE_AT + 86410, home_list_visible=True)
    run(lane)
    titled(lane, monkeypatch)
    shown, rows = home(lane), deepcopy(lane.client.rows)
    assert len(shown) == 3 and all(listed for _, _, listed in shown.values())
    undone = run(lane, 'undo')
    assert undone['changed'] == {'hidden': 2} and undone['cards_by_state'] == {'undone': 2}
    hidden = home(lane)
    assert {cid: (*card[:2], cid == 'ordinary') for cid, card in shown.items()} == hidden
    # Nothing is deleted and no piece moved: only the two cards' Home fields differ.
    changed = {key for key in {*rows, *lane.client.rows} if rows.get(key) != lane.client.rows.get(key)}
    assert changed == {('users', T.OWNER, 'conversations', cid) for cid in shown if cid != 'ordinary'}
    assert run(lane, 'undo')['changed'] == {'already_hidden': 2}
    with pytest.raises(command.Refused, match='cards_are_undone'):
        run(lane)
    assert run(lane, 'redo')['changed'] == {'listed': 2}
    assert home(lane) == shown
    flags = ('home_hidden', 'home_hidden_reason')
    bare = lambda every: {key: {f: v for f, v in row.items() if f not in flags} for key, row in every.items()}
    assert bare(lane.client.rows) == bare(rows)


def test_undo_leaves_short_and_edited_cards_and_waits_for_pieces_in_flight(monkeypatch):
    far = T.CAPTURE_AT + 7200
    lane = account(monkeypatch, [FIRST, ('lone', far, 10.0), ('edited', far + 3600, 10.0)])
    run(lane)
    ids = {name: lane.row(name)['projection'].get('conversation_id') for name in lane.names}
    row = lane.client.rows[('users', T.OWNER, 'conversations', ids['edited'])]
    row['starred'] = True
    lane.client.rows[('users', T.OWNER, 'conversations', 'short')] = {
        **deepcopy(row),
        'id': 'short',
        'starred': False,
        'home_hidden': True,
        'home_hidden_reason': 'below_word_minimum',
    }
    report = run(lane, 'undo')
    assert report['changed'] == {'already_hidden': 1, 'hidden': 1, 'user_edited': 1}
    assert report['short_cards'] == 1 and report['look_at']['short'] == ['short']
    assert run(lane, 'redo')['changed'] == {'listed': 1, 'skipped': 2}
    lane.row('first').update(projection_state='pending')
    with pytest.raises(command.Refused, match='pieces_in_flight'):
        run(lane, 'undo')


@pytest.mark.parametrize('other', ['pilot-0', 'pilot-2'])
def test_a_second_run_id_is_refused_while_cards_of_another_exist(monkeypatch, other):
    lane = account(monkeypatch, [FIRST, SECOND])
    run(lane)
    monkeypatch.setenv(T.RUN_ID, other)
    for action in ('dry_run', 'apply', 'undo', 'redo'):
        with pytest.raises(command.Refused, match='cards_of_another_run_id'):
            run(lane, action)


@pytest.mark.parametrize('change', [{'owners': 'someone-else'}, {'owners': '*'}, {'run': None}, {'enabled': 'false'}])
def test_an_account_not_on_the_list_is_refused(monkeypatch, change):
    lane = account(monkeypatch, [FIRST, SECOND])
    T.admit(monkeypatch, **change)
    before = deepcopy(lane.client.rows)
    for action in ('dry_run', 'apply', 'undo', 'redo'):
        with pytest.raises(command.Refused, match='not_admitted'):
            run(lane, action)
    assert lane.client.rows == before


def erase(lane, *names):
    """The results' stored transcripts are gone, as retention erases them."""
    load = lane.projector.load_result.side_effect
    gone = {lane.client.rows[(JOBS, name)]['result']['result_uri'] for name in names}

    def read(work, uri):
        if uri in gone:
            raise FileNotFoundError
        return load(work, uri)

    lane.projector.load_result.side_effect = read
    return lambda: setattr(lane.projector.load_result, 'side_effect', load)


def test_an_unreadable_landed_neighbour_stops_the_account_with_its_reason(monkeypatch):
    """Its words are in the card but cannot be counted, so the next piece is no scrap. The account stops there, later
    pieces spend no attempt, and once the transcript reads again the run finishes."""
    units = [('a', T.CAPTURE_AT, 10.0), *((f's{n}', T.CAPTURE_AT + 20 * n, 10.0, 20) for n in range(1, 6))]
    lane = account(monkeypatch, units)
    assert lane.release(unit='a')
    lane.assign('a')
    restore = erase(lane, 'a')
    report = run(lane, window=1)
    assert report['stop'] == 'unreadable' and not report['drained'] and report['released'] == 1
    T.assert_held(lane, 'placement_unreadable', unit='s1')
    assert all(not lane.row(f's{n}').get('projection_release_attempts') for n in range(2, 6))
    assert report['releasable'] == 5 and not report['refused']
    restore()
    report = run(lane)
    assert report['drained'] and (report['cards'], report['short_cards']) == (1, 0)


def test_a_pending_neighbour_nothing_released_counts_nothing_and_is_not_waited_for(monkeypatch):
    """Projection holds it at the live-target fence when it gets there, so its words would leave FIRST short."""
    lane = account(monkeypatch, [FIRST, SECOND], stored=True)
    lane.row('second')['projection_state'] = 'pending'
    lane.client.rows[(JOBS, 'second')].pop('recovery_state')
    assert run(lane, 'dry_run')['waiting'] == 0
    assert lane.release(unit='first')
    lane.assign('first')
    T.assert_held(lane, 'placement_scrap', unit='first')


def test_a_chain_is_finished_before_a_later_one_starts(monkeypatch):
    """Its first pieces are scraps until a later one lands. They go back at once, not at the end of the account, so
    a deletion or a stop in between finds no half-built card."""
    chains = [('a', T.CAPTURE_AT), ('b', T.CAPTURE_AT + 3 * 86400)]
    lane = account(monkeypatch, [(f'{name}{n}', at + 20 * n, 10.0, 60) for name, at in chains for n in range(3)])
    seen = []
    report = run(lane, window=1, wait=lambda seconds: (seen.extend(pending(lane)), serve(lane)))
    assert seen == ['a0', 'a1', 'a2', 'a0', 'a1', 'b0', 'b1', 'b2', 'b0', 'b1']
    assert (report['cards'], report['short_cards'], report['drained']) == (2, 0, True)
    # The first chain is over 72 hours old. Only the second owes an automatic overview.
    assert report['cards_by_state'] == {'historical': 1, 'titled': 1}


def test_an_unreadable_held_neighbour_counts_nothing_and_stops_nothing(monkeypatch):
    lane = account(monkeypatch, [FIRST, SECOND], stored=True)
    erase(lane, 'second')
    assert lane.release(unit='first')
    lane.assign('first')
    T.assert_held(lane, 'placement_scrap', unit='first')


@pytest.mark.parametrize('why', ['switched_off', 'stalled', 'other_run'])
def test_the_command_stops_when_the_service_does_not_place(monkeypatch, why):
    lane = account(monkeypatch)

    def wait(seconds):
        if why == 'stalled':
            lane.clock['now'] += 600
            return
        with monkeypatch.context() as service:
            service.setenv(*((T.ENABLED, 'false') if why == 'switched_off' else (T.RUN_ID, 'pilot-9')))
            serve(lane)

    report = run(lane, wait=wait, window=12)
    assert report['stop'] == ('not_placing' if why == 'switched_off' else why)
    assert not report['drained'] or why == 'other_run'


@pytest.mark.parametrize(
    'lost', ['conversation_id', 'capture_source_conversation_id', 'source_conversation_ids', 'ledger']
)
def test_a_neighbour_the_write_would_refuse_counts_nothing_so_the_chain_is_skipped_whole(monkeypatch, lost):
    """The write refuses an input whose own conversation was deleted or whose ledger is gone. The count asks the
    same fence, so FIRST stays a scrap instead of landing short, and the report names both."""
    lane = account(monkeypatch, [FIRST, SECOND], stored=True)
    if lost == 'ledger':
        path = T.sync_content_ledger_ref(lane.client, T.OWNER, lane.bindings['second'].content_id).path
        lane.client.rows[path]['batch_pipeline']['namespace'] = 'other'
    else:  # deleted long after, so only the input id names it
        T.tombstone(lane, 'input', T.CAPTURE_AT + 10 * 86400, T.CAPTURE_AT + 11 * 86400)
        lane.client.rows[(JOBS, 'second')][lost] = ['input'] if lost.endswith('ids') else 'input'
    report = run(lane)
    assert (report['cards'], report['drained'], report['refused']) == (0, True, {'blocked': 1, 'scrap': 1})


def test_the_report_names_every_reason_a_piece_stays(monkeypatch):
    hour = 3600
    names = ['expiring', 'privacy', 'spent', 'exists', 'deleted', 'other', 'scrap', 'near', 'lands']
    units = [(name, T.CAPTURE_AT + n * hour, 10.0, 9 if name == 'scrap' else 160) for n, name in enumerate(names)]
    lane = account(monkeypatch, units)
    jobs = {name: lane.client.rows[(JOBS, name)] for name in names}
    jobs['expiring'].update(state='dead', dead_letter_reason='input_expiring', input_expiring_leg='assignment')
    lane.row('privacy')['projection_privacy_refusal'] = {'reason': 'account'}
    lane.row('spent')['projection_release_attempts'] = 3
    for name in ('exists', 'deleted'):
        jobs[name]['projection_binding']['target_conversation_id'] = f't-{name}'
    T.existing(lane, 't-exists', T.CAPTURE_AT + 86400, T.CAPTURE_AT + 86410)
    T.tombstone(lane, 't-deleted', T.CAPTURE_AT + 5 * 86400, T.CAPTURE_AT + 5 * 86400)
    lane.row('other')['projection'].update(hold_reason='poison_head')
    T.existing(lane, 'phone', units[7][1] + 60, units[7][1] + 70, source='phone')
    report = run(lane)
    assert report['refused'] == {
        'input_expiring': 1,
        'near_existing': 1,
        'no_releases_left': 1,
        'privacy': 1,
        'scrap': 1,
        'target_deleted': 1,
        'target_exists': 1,
    }
    assert (report['held'], report['held_for_other_reasons'], report['cards'], report['drained']) == (7, 1, 1, True)


def test_a_deletion_mid_run_keeps_the_rest_held_and_the_report_names_a_short_card(monkeypatch):
    lane = account(monkeypatch, [FIRST, SECOND])

    def wait(seconds):
        serve(lane)
        if lane.conversations_of_owner():
            T.tombstone(lane, 'user-deleted', T.CAPTURE_AT - 60, lane.clock['now'])

    report = run(lane, wait=wait, window=1)
    assert report['drained'] and report['short_cards'] == 1 and report['refused'] == {'deleted_nearby': 1}
    ((_, _, listed),) = home(lane).values()
    assert not listed


def test_card_states(monkeypatch):
    base = {'structured': {'overview': 'x'}, 'finished_at': 5}
    assert command.card_state(base) == 'titled'
    assert command.card_state({**base, 'idle_backlog': {'title_claimed_through': 4}}) == 'titled_early'
    assert command.card_state({**base, 'idle_backlog': {'title_claimed_through': 5}}) == 'titled'
    assert command.card_state({'structured': {}}) == 'untitled'
    assert command.card_state({'structured': {'overview': 'x', 'title_provenance': 'server_minimum'}}) == 'untitled'
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0)])
    run(lane)
    (cid,) = lane.conversations_of_owner()
    assert run(lane, 'dry_run')['look_at'] == {}
    lane.client.rows[('users', T.OWNER, 'conversations', cid)]['deleted'] = True
    assert run(lane, 'dry_run')['cards'] == 0


@pytest.mark.parametrize('tier, action', [(None, []), ('ro-prod', ['--apply']), ('ro-prod', ['--undo']), ('dev', [])])
def test_the_command_needs_the_operator_identity_to_write(monkeypatch, capsys, tier, action):
    monkeypatch.setenv('GCP_AGENT_TIER', tier) if tier else monkeypatch.delenv('GCP_AGENT_TIER', raising=False)
    assert command.main(['--uid', 'synthetic', *action]) == 2
    assert 'wrong_identity' in capsys.readouterr().out


# What the survey, the write fence and the Home gate read


def test_the_home_gate_keeps_a_hide_another_rule_set():
    row = {T.RUN_FIELD: T.RUN, 'home_hidden': True, 'home_hidden_reason': 'noise', 'transcript_segments': []}
    gate_placed_home(row)
    assert row['home_hidden_reason'] == 'noise'
    row['transcript_segments'] = [{'text': 'word ' * 200}]
    gate_placed_home(row)
    assert (row['home_hidden'], row['home_hidden_reason']) == (True, 'noise')


@pytest.mark.parametrize(
    'edit',
    [{'visibility': 'public'}, {'smart_merge': {'role': 'canonical'}}, {'v3_derived': True}, {'folder_user_set': True}],
)
def test_a_card_someone_shared_merged_or_rebuilt_is_not_joined(monkeypatch, edit):
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0), ('b', T.CAPTURE_AT + 20, 10.0)])
    assert lane.release(unit='a')
    lane.assign('a')
    ((cid, _),) = lane.conversations_of_owner().items()
    lane.client.rows[('users', T.OWNER, 'conversations', cid)].update(edit)
    assert lane.why('b') == 'near_existing'


def test_the_write_fence_checks_the_cards_a_plan_would_absorb(monkeypatch):
    """BRIDGE would merge two cards. The one to be absorbed is edited after the survey, so the write refuses."""
    units = [
        ('one', T.CAPTURE_AT, 10.0, 170),
        ('bridge', T.CAPTURE_AT + 100, 10.0, 20),
        ('two', T.CAPTURE_AT + 200, 10.0, 160),
    ]
    lane = account(monkeypatch, units)
    for name in ('one', 'two'):
        assert lane.release(unit=name)
        lane.assign(name)
    assert lane.release(unit='bridge')
    ids = [lane.row(name)['projection']['conversation_id'] for name in ('one', 'two')]
    fence = guard.run_fence(None, lane.client, T.OWNER, T.RUN)
    for survivor, donor in (ids, ids[::-1]):
        row = lane.client.rows[('users', T.OWNER, 'conversations', donor)]
        fence(lane.client.transaction(), {'id': survivor, 'sync_merged_from': [donor]})
        row['title_locked'] = True
        with pytest.raises(T.SyncAssignmentConflict) as raised:
            fence(lane.client.transaction(), {'id': survivor, 'sync_merged_from': [donor]})
        assert raised.value.subtype == 'placement_would_change_existing'
        row.pop('title_locked')


def test_the_read_pages_hold_a_whole_backlog():
    """The largest pilot account put 135 units and 228 rows in one survey; a full page only ever holds a piece."""
    assert (reads.TOMBSTONE_PAGE, reads.ROW_PAGE, reads.CREATED_PAGE, reads.UNIT_PAGE) == (32, 256, 1024, 256)


def test_a_placed_card_is_marked_to_derive_nothing():
    row = {'transcript_segments': [], 'structured': {'title_provenance': 'server_minimum'}}
    guard.quiet(row, T.RUN, 0.0, T.OWNER)
    assert row['terminal_no_derived_effects'] is True and row['processing_tier'] == 'historical'


def test_a_scrap_beside_a_card_it_cannot_reach_the_minimum_with_ends_as_a_scrap(monkeypatch):
    """The last piece touches the card, but its own words within reach never make 150: tried, then final."""
    units = [(f'u{n}', T.CAPTURE_AT + n * 100, 10.0, 160 if n == 0 else 5) for n in range(9)]
    lane = account(monkeypatch, units)
    report = run(lane)
    assert report['drained'] and report['short_cards'] == 0 and report['refused'] == {'scrap': 2}
    again = deepcopy(lane.client.rows)
    assert run(lane)['released'] == 0 and lane.client.rows == again


def test_undo_blocks_title_claims_and_in_flight_writes_keep_card_hidden(monkeypatch):
    """Queued triggers claim no title on an undone card, and an in-flight title write cannot re-list it on Home."""
    from database import conversation_idle_policy, home_visibility_index

    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    run(lane)
    (cid,) = lane.conversations_of_owner()
    key = ('users', T.OWNER, 'conversations', cid)
    stale_write = {
        'structured': {'title': 'Late title', 'overview': 'Late overview.', 'title_provenance': None},
        'home_hidden': False,
        'home_hidden_reason': None,
        'recording': None,
    }
    assert run(lane, 'undo')['changed'] == {'hidden': 1}
    calls = T.title_replies(monkeypatch, ['{"title": "Should not run", "overview": "No."}'])
    assert not T.process_automatically(lane, monkeypatch, cid).claim_title
    assert calls == []
    existing = deepcopy(lane.client.rows[key])
    assert conversation_idle_policy.preserve_idle_processing_write(existing, stale_write)
    assert 'home_hidden' not in stale_write and 'home_hidden_reason' not in stale_write
    home_visibility_index.stamp(stale_write, existing)
    lane.client.rows[key].update(stale_write)
    assert not T.listed_on_home(lane.client.rows[key])
    assert lane.client.rows[key]['home_hidden'] is True
    assert lane.client.rows[key]['home_hidden_reason'] == command.UNDONE


def test_active_operator_intent_is_other_hold_and_report_is_drained(monkeypatch):
    """Dry run and apply agree when a held piece has an active operator intent: other_hold and drained."""
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0), ('b', T.CAPTURE_AT + 7200, 10.0)])
    lane.client.rows[(JOBS, 'b')][T.OPERATOR_INTENTS[0]] = {'state': 'pending'}
    assert lane.why('b') == 'other_hold'
    dry = run(lane, 'dry_run')
    assert (dry['held'], dry['releasable'], dry['held_for_other_reasons'], dry['drained']) == (1, 1, 1, False)
    applied = run(lane)
    assert (applied['held'], applied['releasable'], applied['held_for_other_reasons'], applied['drained']) == (
        0,
        0,
        1,
        True,
    )
    assert applied['cards'] == 1


# A card Home's apps show: a failed title call is retried


def home_step(row):
    from utils.conversations import home_step as step

    return step.classify({**row, 'structured': row['structured']})


def test_a_failed_title_call_is_retried_until_the_card_is_ready_on_home(monkeypatch):
    """The first title call fails (or comes back incomplete): the card is noise to the apps. The command calls again."""
    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    calls = T.title_replies(monkeypatch, ['not json', '{"title": "Plan", "overview": ""}', TITLE])
    report = run(lane)
    ((cid, row),) = lane.conversations_of_owner().items()
    assert len(calls) == 3 and report['title_retries'] == 3
    assert (report['cards_by_state'], report['drained'], command.exit_code(report)) == ({'titled': 1}, True, 0)
    assert home_step(row) == 'ready' and T.listed_on_home(row)


def test_a_title_that_keeps_failing_stops_at_the_bound_and_exits_1_until_a_rerun_titles_it(monkeypatch):
    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    calls = T.title_replies(monkeypatch, ['not json'] * 9)
    report = run(lane)
    ((cid, row),) = lane.conversations_of_owner().items()
    assert len(calls) == command.TITLE_RETRIES == report['title_retries']
    assert home_step(row) == 'noise' and report['look_at'] == {'untitled': [cid]}
    assert (report['drained'], report['stop'], command.exit_code(report)) == (False, None, 1)
    assert run(lane, 'dry_run')['drained'] is False
    # The same run id, later: the retries start again.
    T.title_replies(monkeypatch, [TITLE])
    report = run(lane)
    assert (report['cards_by_state'], report['drained'], command.exit_code(report)) == ({'titled': 1}, True, 0)
    assert home_step(lane.conversations_of_owner()[cid]) == 'ready'


def test_title_retries_wait_a_bounded_number_of_polls(monkeypatch):
    """No consumer ever runs: the wait ends ``stalled`` after STALL_SECONDS worth of polls, the clock standing still."""
    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    polls = []
    report = run(lane, wait=lambda seconds: (polls.append(seconds), [lane.assign(n) for n in pending(lane)]))
    assert report['stop'] == 'stalled' and command.exit_code(report) == 1
    assert len(polls) <= command.STALL_SECONDS / command.POLL_SECONDS + 2


# Undo: what it counts, and pieces that land meanwhile


def test_undo_counts_a_card_the_user_merged(monkeypatch):
    """The merge deletes the placed card and makes a new one that keeps the run id (merge_conversations)."""
    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    run(lane)
    ((cid, row),) = lane.conversations_of_owner().items()
    lane.client.rows.pop(('users', T.OWNER, 'conversations', cid))
    merged = {**deepcopy(row), 'id': 'merged', 'external_data': {'merge_metadata': {'source_conversation_ids': [cid]}}}
    lane.client.rows[('users', T.OWNER, 'conversations', 'merged')] = merged
    report = run(lane, 'undo')
    assert report['changed'] == {'user_merged': 1} and report['cards_by_state'] == {'user_merged': 1}
    assert T.listed_on_home(lane.client.rows[('users', T.OWNER, 'conversations', 'merged')])


def test_undo_refuses_when_a_piece_starts_flying_after_it_began(monkeypatch):
    far = T.CAPTURE_AT + 7200
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0), ('b', far, 10.0)])
    run(lane)
    checks = iter([{}, {}, {'b': far}])
    monkeypatch.setattr(command, 'waiting_pieces', lambda store, uid: next(checks, {'b': far}))
    with pytest.raises(command.Refused, match='pieces_in_flight'):
        run(lane, 'undo')


def test_undo_also_hides_a_card_another_operator_landed_meanwhile(monkeypatch):
    far = T.CAPTURE_AT + 7200
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0), ('b', far, 10.0)])
    real = command.cards
    run(lane)
    late = lane.row('b')['projection']['conversation_id']
    first = [True]

    def cards(client, uid, run_id):
        rows = real(client, uid, run_id)
        if first[0]:
            first[0] = False
            return [row for row in rows if row['id'] != late]
        return rows

    monkeypatch.setattr(command, 'cards', cards)
    assert run(lane, 'undo')['changed'] == {'hidden': 2}


# User edits: every owner edit field keeps a card out of placement joins and undo


def _edit(field):
    import zlib

    if field == 'user_corrections':
        return {field: zlib.compress(b'[{"old": "a", "new": "b"}]'), 'user_corrections_compressed': True}
    return {field: {'a': 1} if field.endswith(('assignments', 'overlay')) else 'x'}


@pytest.mark.parametrize('field', sorted(OWNER_EDIT_FIELDS))
def test_each_owner_edit_keeps_the_card_from_joins_and_undo(monkeypatch, field):
    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0), ('b', T.CAPTURE_AT + 20, 10.0)])
    assert lane.release(unit='a')
    lane.assign('a')
    ((cid, _),) = lane.conversations_of_owner().items()
    assert lane.why('b') is None  # the stored empty corrections are no edit
    lane.client.rows[('users', T.OWNER, 'conversations', cid)].update(_edit(field))
    assert lane.why('b') == 'near_existing'
    assert run(lane, 'undo')['changed'] == {'user_edited': 1}


@pytest.mark.parametrize(
    'queue, expected_queue',
    [
        ('sync-backfill', 'sync-backfill'),
        ('projects/based-hardware/locations/us-central1/queues/enrichment', 'enrichment'),
        ('invalid/queues/enrichment', None),
    ],
)
def test_retry_titles_preserves_server_dispatch_and_sends_wake(monkeypatch, queue, expected_queue):
    """Wake bare and canonical server queues immediately. Leave malformed paths for sweep repair."""
    from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION, key as outbox_key
    from database.outbox_firestore import FirestoreEnrichmentOutbox
    from utils.enrichment import outbox as enrichment_outbox

    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    assert lane.release(unit='lone')
    lane.assign('lone')
    ((cid, _),) = lane.conversations_of_owner().items()
    handler = f'https://backend-sync.run.app{enrichment_outbox.HANDLER_PATHS[0]}'
    server_dispatch = {
        'queue': queue,
        'handler': handler,
        'audience': handler,
        'invoker_sa': 'invoker@based-hardware.iam.gserviceaccount.com',
    }
    key = outbox_key(T.OWNER, cid)
    now = T.CAPTURE_AT + 1000.0
    lane.client.rows[(ENRICHMENT_OUTBOX_COLLECTION, key)] = {
        'uid': T.OWNER,
        'conversation_id': cid,
        'dormant': True,
        'dispatch': server_dispatch,
        'version': 1,
    }
    monkeypatch.setenv('SYNC_TASKS_ENRICHMENT_QUEUE', 'projects/wrong/locations/x/queues/bogus')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', 'https://wrong.example.com/enrich')
    woken = []
    monkeypatch.setattr(FirestoreEnrichmentOutbox, '_wake', lambda self, row: woken.append(dict(row)))

    assert command._retry_title_tx(lane.client, T.OWNER, cid, T.RUN, now) == 'enqueued'
    stored = lane.client.rows[(ENRICHMENT_OUTBOX_COLLECTION, key)]
    assert not stored.get('dormant')
    assert stored['dispatch'] == {**server_dispatch, 'queue': expected_queue or queue}
    if expected_queue:
        assert len(woken) == 1 and woken[0]['task_token'] == stored['task_token']
        assert woken[0]['dispatch'] == stored['dispatch']
    else:
        assert stored['task_token'] and not woken


@pytest.mark.parametrize(
    'deferral',
    [
        {'deferred_reason': 'privacy_backoff'},
        {'claim_attempts': 1},
    ],
)
def test_retry_titles_does_not_override_deliberate_deferral(monkeypatch, deferral):
    """An open obligation with a deliberate deferral or prior attempt keeps its future due_at."""
    from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION, key as outbox_key

    lane = account(monkeypatch, [('lone', T.CAPTURE_AT, 10.0)])
    assert lane.release(unit='lone')
    lane.assign('lone')
    ((cid, _),) = lane.conversations_of_owner().items()
    key = outbox_key(T.OWNER, cid)
    now = T.CAPTURE_AT + 1000.0
    future = now + 600.0
    lane.client.rows[(ENRICHMENT_OUTBOX_COLLECTION, key)] = {
        'uid': T.OWNER,
        'conversation_id': cid,
        'dormant': False,
        'due_at': future,
        'version': 1,
        **deferral,
    }
    assert command._expedite_title_tx(lane.client, T.OWNER, cid, T.RUN, now) is False
    assert lane.client.rows[(ENRICHMENT_OUTBOX_COLLECTION, key)]['due_at'] == future


def test_retry_titles_resets_stall_counter_when_obligations_settle(monkeypatch):
    """A slow sweep that settles cards across more than STALL_SECONDS total polls does not stall."""
    from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION, key as outbox_key

    lane = account(monkeypatch, [('a', T.CAPTURE_AT, 10.0), ('b', T.CAPTURE_AT + 7200, 10.0)])
    T.title_replies(monkeypatch, [TITLE, TITLE])
    for unit in ('a', 'b'):
        assert lane.release(unit=unit)
        lane.assign(unit)
    cids = sorted(lane.conversations_of_owner())
    now = T.CAPTURE_AT + 10000.0
    half = int(command.STALL_SECONDS / command.POLL_SECONDS * 0.7)
    poll = [0]

    def slow_wait(_seconds):
        poll[0] += 1
        if poll[0] == half:
            T.process_automatically(lane, monkeypatch, cids[0])
            lane.client.rows[(ENRICHMENT_OUTBOX_COLLECTION, outbox_key(T.OWNER, cids[0]))]['dormant'] = True
        elif poll[0] == 2 * half:
            T.process_automatically(lane, monkeypatch, cids[1])
            lane.client.rows[(ENRICHMENT_OUTBOX_COLLECTION, outbox_key(T.OWNER, cids[1]))]['dormant'] = True

    result = command.retry_titles(lane.projector.store, T.OWNER, T.RUN, clock=lambda: now, wait=slow_wait)
    assert result['stop'] is None and poll[0] == 2 * half


def test_hidden_untitled_card_is_not_counted_as_untitled():
    assert (
        command.card_state({'home_hidden': True, 'home_hidden_reason': 'relevance_discarded', 'structured': {}})
        == 'hidden'
    )
