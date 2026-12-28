"""Hermetic source-boundary tests: compact reads, migration and privacy fences."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from database import conversations, home_feed, home_visibility_index, pipeline_ledger_census
from services import home_health_review
from tests.unit.test_fsr_wq4_cursor import CountingQuery
from utils.conversations import home_step
from utils.home_feed.projection import stamp, reveal_display
from utils.encryption import encrypt

AT = datetime(2026, 11, 15, tzinfo=timezone.utc)


class Snapshot:
    def __init__(self, store, path, fields=None):
        self.reference = Ref(store, path)
        self.id = path.rsplit('/', 1)[-1]
        self.exists = path in store.docs
        self.data = deepcopy(store.docs.get(path, {}))
        if fields is not None:
            # Real Firestore reconstructs nested selected fields. Tests exercise
            # the boundary but retain nested maps for readability.
            roots = {field.split('.')[0] for field in fields}
            self.data = {k: v for k, v in self.data.items() if k in roots}
        self.update_time = store.versions.get(path, AT) if self.exists else None
        self.create_time = AT if self.exists else None

    def to_dict(self):
        return deepcopy(self.data)


class Ref:
    def __init__(self, store, path):
        self.store, self.path = store, path
        self.id = path.rsplit('/', 1)[-1]

    def collection(self, name):
        return Query(self.store, self.path + '/' + name)

    def get(self, field_paths=None, transaction=None):
        if transaction:
            assert not transaction.writes, 'Firestore forbids reads after writes'
        self.store.reads.append((self.path, field_paths))
        return Snapshot(self.store, self.path, field_paths)


class Query:
    def __init__(self, store, path):
        self.store, self.path, self.filters, self.orders = store, path, [], []
        self.cap, self.after, self.fields = 10000, None, None

    def document(self, key):
        return Ref(self.store, self.path + '/' + key)

    def where(self, *, filter):
        self.filters.append((filter.field_path, filter.value))
        return self

    def order_by(self, field, direction=None):
        self.orders.append((field, direction))
        return self

    def limit(self, value):
        self.cap = value
        return self

    def start_after(self, value):
        self.after = value
        return self

    def select(self, fields):
        self.fields = fields
        return self

    def stream(self, transaction=None, *, retry=None, timeout=None):
        if transaction:
            assert not transaction.writes
        rows = []
        for path, row in self.store.docs.items():
            if not path.startswith(self.path + '/') or path.count('/') != self.path.count('/') + 1:
                continue
            if not all(row.get(field) == value for field, value in self.filters):
                continue
            if any(field != '__name__' and field not in row for field, _ in self.orders):
                continue
            rows.append(Snapshot(self.store, path, self.fields))

        def key(doc):
            raw = self.store.docs[doc.reference.path]
            return tuple(doc.id if field == '__name__' else raw[field] for field, _ in self.orders)

        reverse = bool(self.orders and self.orders[0][1] == 'DESCENDING')
        rows.sort(key=key, reverse=reverse)
        if self.after:
            after = tuple(
                self.after[field].id if field == '__name__' else self.after[field] for field, _ in self.orders
            )
            rows = [doc for doc in rows if key(doc) < after] if reverse else [doc for doc in rows if key(doc) > after]
        for doc in rows[: self.cap]:
            self.store.reads.append((doc.reference.path, self.fields))
            yield doc


class Tx:
    def __init__(self, store):
        self.store, self.writes = store, []

    def update(self, ref, data):
        assert ref.path in self.store.docs, 'update requires existing source'
        self.writes.append((ref.path, data, True))

    def set(self, ref, data, merge=False):
        self.writes.append((ref.path, data, merge))

    def commit(self):
        for path, data, merge in self.writes:
            self.store.docs[path] = {**(self.store.docs.get(path, {}) if merge else {}), **deepcopy(data)}
            self.store.versions[path] = self.store.versions.get(path, AT) + timedelta(microseconds=1)


class Store:
    def __init__(self):
        self.docs, self.versions, self.reads = {}, {}, []

    def collection(self, name):
        return Query(self, name)

    def get_all(self, refs, *, field_paths, retry, timeout):
        return [ref.get(field_paths=field_paths) for ref in refs]

    def put(self, path, data):
        self.docs[path] = data
        self.versions[path] = AT


@pytest.fixture
def store(monkeypatch):
    db = Store()

    def transaction(client, body):
        tx = Tx(client)
        # Match the production runner contract: it receives a Firestore
        # transactional callable, which begins/commits the real SDK transaction.
        assert hasattr(body, 'to_wrap')
        result = body.to_wrap(tx)
        client.last_writes = len(tx.writes)
        tx.commit()
        return result

    monkeypatch.setattr(home_feed, 'run_transactional', transaction)
    return db


def conversation(title='A useful conversation', **extra):
    return dict(
        started_at=AT,
        created_at=AT,
        finished_at=AT + timedelta(minutes=1),
        status='completed',
        record_projection_revision='done',
        structured={'title': title, 'overview': 'Useful notes'},
        **extra,
    )


def drain(store):
    for _ in range(200):
        result = home_feed.prepare('u', firestore_client=store)
        if result['ready']:
            return
    pytest.fail('bounded preparation failed to finish')


def test_home_read_masks_keep_the_processing_clocks(store, monkeypatch):
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=4)
    prefix = 'users/u/conversations/'
    for cid, clock in [('late', 'arrival_at'), ('retry', 'v3_process_started_at')]:
        row = {**conversation(id=cid), 'created_at': old, 'started_at': old, 'finished_at': old, 'status': 'processing'}
        row.update(structured={}, arrival_at=old)
        row[clock] = now
        store.put(prefix + cid, row)
    drain(store)
    for cid in ('late', 'retry'):
        row = store.docs[prefix + cid]
        assert row['home_step'] == home_step.TRANSCRIBING
        assert row['home_visible'] is True

    # The legacy list builds its mask at query time.
    masks = []
    select = CountingQuery.select

    def capture(query, fields):
        masks.append(fields)
        return select(query, fields)

    monkeypatch.setattr(conversations, 'db', CountingQuery([]))
    monkeypatch.setattr(conversations, 'indexed_list_reads_enabled', lambda: True)
    monkeypatch.setattr(conversations.list_transcript, 'owner_certified', lambda uid: True)
    monkeypatch.setattr(CountingQuery, 'select', capture)
    conversations.get_conversations_without_photos('u', list_fields_only=True)
    assert masks
    for fields in (
        home_feed.CONVERSATION_FIELDS,
        pipeline_ledger_census.CONVERSATION_FIELDS,
        home_health_review.METADATA_FIELDS,
        *masks,
    ):
        assert set(home_step.WAIT_FIELDS) <= set(fields)
    # A read that leaves the transcript out must know that the card can hold a deleted line.
    assert all('v3_beside_unmarked' in fields for fields in (home_feed.FEED_FIELDS, *masks))


def test_compact_projection_and_indexed_home_list_keep_independent_visibility(store, monkeypatch):
    prefix = 'users/u/conversations/'
    cases = {
        'visible': {},
        'list-only': {'sync_merged_into': 'visible'},
        'discarded': {'discarded': True, 'home_hidden': True},
        'hidden': {'home_hidden': True},
        'recording': {'recording': True},
        'duplicate': {'dream_duplicate_of': 'visible'},
        'in-progress': {'status': 'in_progress'},
    }
    for cid, fields in cases.items():
        row = {**conversation(id=cid, discarded=False, has_photos=False), **fields}
        store.put(prefix + cid, home_visibility_index.stamp(row))
    drain(store)

    assert store.docs[prefix + 'list-only']['home_visible'] is False
    assert store.docs[prefix + 'list-only']['home_list_visible'] is True
    assert store.docs[prefix + 'discarded']['home_visible'] is False
    assert store.docs[prefix + 'discarded']['home_list_visible'] is False

    # Recompute the list bit when a writer clears one of the source flags.
    ref = store.collection('users').document('u').collection('conversations').document('discarded')
    tx = Tx(store)
    tx.update(ref, home_visibility_index.stamp({'home_hidden': False}, store.docs[ref.path]))
    tx.commit()
    assert store.docs[ref.path]['home_visible'] is False
    assert store.docs[ref.path]['home_list_visible'] is True

    data = [store.docs[prefix + cid] for cid in cases]
    statuses = ['processing', 'completed']
    expected = [
        row['id']
        for row in sorted(data, key=lambda row: (row['created_at'], row['id']), reverse=True)
        if row['status'] in statuses
        and row['discarded'] is False
        and conversations.is_visible_conversation(row, hide_home=True)
    ]
    assert expected == ['visible', 'list-only']
    monkeypatch.setattr(conversations, 'db', CountingQuery(data))
    page = {}
    first = conversations.get_conversations_without_photos(
        'u', limit=1, statuses=statuses, hide_home=True, indexed_home=True, cursor_page=page
    )
    second = conversations.get_conversations_without_photos(
        'u', limit=1, statuses=statuses, hide_home=True, indexed_home=True, cursor=page['next_cursor']
    )
    assert [row['id'] for row in first + second] == expected
    compact = home_feed.feed('u', firestore_client=store)
    compact_ids = {item['detail_id'] for item in compact['items']}
    assert 'visible' in compact_ids
    assert not {'discarded', 'list-only'} & compact_ids


def test_prepare_preserves_legacy_missing_started_at_and_late_import_order(store):
    old = conversation('Old imported recording')
    old['started_at'] = AT - timedelta(days=30)
    old['created_at'] = AT + timedelta(days=1)
    store.put('users/u/conversations/old', old)
    missing = conversation('Legacy history')
    missing.pop('started_at')
    store.put('users/u/conversations/legacy', missing)
    with pytest.raises(home_feed.PreparationRequired):
        home_feed.feed('u', firestore_client=store)
    drain(store)
    result = home_feed.feed('u', firestore_client=store)
    assert [item['detail_id'] for item in result['items']] == ['legacy', 'old']
    assert result['has_more'] is False
    assert result['items'][0]['started_at'] is None
    assert result['items'][0]['sort_at'] == AT
    assert result['items'][1]['started_at'] == old['started_at']
    assert 'recorded_start' not in store.docs['users/u/conversations/legacy']


@pytest.mark.parametrize(
    ('receipt', 'locked', 'preview', 'title'),
    [
        ('done', False, '', 'Recording'),
        (None, False, '', ''),
        ('done', True, '', ''),
        ('done', False, 'Useful notes', 'Discussion notes'),
    ],
)
def test_prepared_feed_labels_only_unlocked_receipt_bearing_ready_recordings(store, receipt, locked, preview, title):
    row = conversation(is_locked=locked)
    row['record_projection_revision'] = receipt
    row['structured'] = {'title': 'Discussion notes', 'overview': preview}
    store.put('users/u/conversations/c', row)
    drain(store)
    cards = home_feed.feed('u', firestore_client=store)['items']
    assert [card['home_step'] for card in cards] == [home_feed.home_step.READY]
    assert [card['title'] for card in cards] == [title]
    assert [card['preview'] for card in cards] == [preview]


@pytest.mark.parametrize(
    'mark, shown', [([{'ids': ['gone']}], False), ([{'ids': []}], True), ('x', True), (None, True)]
)
def test_prepared_feed_shows_no_words_of_a_card_that_names_a_deleted_line(store, mark, shown):
    """The feed reads no transcript, so it cannot tell which words came from the line. A mark that names none hides none."""
    store.put('users/u/conversations/c', conversation(v3_beside_unmarked=mark))
    drain(store)
    (card,) = home_feed.feed('u', firestore_client=store)['items']
    assert (card['title'], card['preview'], card['summary_available']) == (
        ('A useful conversation', 'Useful notes', True) if shown else ('', '', False)
    )
    assert card['id'] == 'conversation:c' and card['status'] == 'completed'


@pytest.mark.parametrize('title', ['Discussion notes', 'Discussion 7'])
def test_prepared_feed_preserves_an_explicit_fallback_shaped_user_title(store, title):
    row = conversation(user_title=title)
    row['structured'] = {'title': 'Generated headline'}
    store.put('users/u/conversations/c', row)
    drain(store)
    cards = home_feed.feed('u', firestore_client=store)['items']
    assert [card['home_step'] for card in cards] == [home_feed.home_step.READY]
    assert [card['title'] for card in cards] == [title]
    assert [card['preview'] for card in cards] == ['']


@pytest.mark.parametrize(
    'notes',
    [
        {'sections': [{'body_markdown': 'Section body'}]},
        {'action_items': [{'description': 'A follow-up'}]},
        {'events': [{'title': 'A follow-up'}]},
    ],
)
def test_prepared_feed_preserves_the_headline_when_notes_have_no_preview(store, notes):
    row = conversation()
    row['structured'] = {'title': 'Discussion notes', **notes}
    store.put('users/u/conversations/c', row)
    drain(store)
    [card] = home_feed.feed('u', firestore_client=store)['items']
    assert card['home_step'] == home_feed.home_step.READY
    assert card['title'] == 'Discussion notes'
    assert card['preview'] == ''


def test_prepared_feed_preserves_a_prior_encrypted_headline_when_note_evidence_is_unknown(store):
    row = conversation()
    row['structured'] = {'title': 'Discussion notes'}
    path = 'users/u/conversations/c'
    store.put(path, row)
    drain(store)
    display = reveal_display('u', store.docs[path]['home_display'])
    display.pop('notes_pending')
    store.docs[path]['home_display'] = encrypt(json.dumps(display), 'u')
    [card] = home_feed.feed('u', firestore_client=store)['items']
    assert card['title'] == 'Discussion notes'


def test_rollback_home_read_preserves_feed_item_without_retired_episode_id(store):
    path = 'users/u/conversations/c'
    store.put(path, conversation(episode_id='retired-episode'))
    drain(store)
    legacy_items = home_feed.feed('u', firestore_client=store)['items']
    assert [item['id'] for item in legacy_items] == ['conversation:c']

    # Write the Go-shaped handback row with the same prepared Home receipt.
    handback = dict(store.docs[path])
    assert handback.pop('episode_id') == 'retired-episode'
    store.put(path, handback)
    assert home_feed.feed('u', firestore_client=store)['items'] == legacy_items


def test_projected_get_never_reads_members_transcripts_or_calls_generation(store, monkeypatch):
    store.put('users/u/conversations/c', conversation())
    drain(store)
    store.reads.clear()
    monkeypatch.setattr(
        home_feed, '_conversation_projection', lambda *args: pytest.fail('GET must not build projections')
    )
    result = home_feed.feed('u', firestore_client=store)
    assert result['items'][0]['title'] == 'A useful conversation'
    source_reads = [(path, fields) for path, fields in store.reads if '/conversations/' in path]
    assert len(source_reads) == 1 and source_reads[0][1] == home_feed.FEED_FIELDS
    assert not any('transcript' in field for field in home_feed.FEED_FIELDS)


def test_dirty_deleted_member_cannot_leak_old_episode_text(store):
    store.put('users/u/conversations/c', conversation())
    store.put(
        'users/u/episodes/e', {'started_at': AT, 'composed_at': AT, 'status': 'closed', 'conversation_ids': ['c']}
    )
    store.put('users/u/episode_links/c', {'episode_id': 'e'})
    drain(store)
    store.docs.pop('users/u/conversations/c')
    store.docs['users/u/episode_links/c']['home_dirty'] = True
    store.docs['users/u/episode_links/home_feed_control']['ready'] = False
    drain(store)
    assert home_feed.feed('u', firestore_client=store)['items'] == []


def test_account_deletion_blocks_prepare_and_get_without_any_writes(store):
    store.put('account_deletions/u', {'wipe_status': 'wiping'})
    before = deepcopy(store.docs)
    with pytest.raises(home_feed.AccountUnavailable, match='account_unavailable'):
        home_feed.prepare('u', firestore_client=store)
    with pytest.raises(home_feed.AccountUnavailable, match='account_unavailable'):
        home_feed.feed('u', firestore_client=store)
    assert store.docs == before


def test_projection_content_is_encrypted_and_invalid_ciphertext_never_returns_text():
    row = stamp('u', conversation(), 'conversation')
    assert 'A useful conversation' not in row['home_display']
    assert reveal_display('u', row['home_display'])['title'] == 'A useful conversation'
    assert reveal_display('other', row['home_display']) is None
    assert reveal_display('u', 'not-ciphertext') is None


def test_prepared_member_migration_skips_rehydrating_its_episode(store, monkeypatch):
    monkeypatch.setattr(home_feed, 'PREPARE_LIMIT', 1)
    for cid in ['a', 'b']:
        store.put(f'users/u/conversations/{cid}', conversation(cid, episode_id='e'))
        store.put(f'users/u/episode_links/{cid}', {'episode_id': 'e'})
    store.put(
        'users/u/episodes/e', {'started_at': AT, 'composed_at': AT, 'status': 'closed', 'conversation_ids': ['a', 'b']}
    )
    home_feed.prepare('u', firestore_client=store)
    store.reads.clear()
    home_feed.prepare('u', firestore_client=store)
    assert not any(path == 'users/u/episodes/e' for path, _ in store.reads)


def test_deleted_old_cursor_anchor_and_mutation_generation_do_not_invalidate_scope(store):
    for cid in ['a', 'b', 'c']:
        store.put(f'users/u/conversations/{cid}', conversation(cid))
    drain(store)
    page = home_feed.feed('u', limit=1, firestore_client=store)
    assert page['has_more']
    store.docs.pop(f'users/u/conversations/{page["items"][0]["detail_id"]}')
    store.docs['users/u/episode_links/home_feed_control']['generation'] = 'new-generation'
    rest = home_feed.feed('u', limit=10, cursor=page['next_cursor'], firestore_client=store)
    assert len(rest['items']) == 2
    assert rest['generation'] == 'new-generation'


def test_episode_hard_delete_recovers_member_conversations(store):
    store.put('users/u/conversations/c', conversation(episode_id='e'))
    store.put('users/u/episode_links/c', {'episode_id': 'e'})
    store.put(
        'users/u/episodes/e', {'started_at': AT, 'composed_at': AT, 'status': 'closed', 'conversation_ids': ['c']}
    )
    drain(store)
    store.docs.pop('users/u/episodes/e')
    store.docs['users/u/episode_links/home_feed_control'].update(ready=False, policy_dirty=True, policy_epoch='delete')
    drain(store)
    assert [item['id'] for item in home_feed.feed('u', firestore_client=store)['items']] == ['conversation:c']


def test_authoritative_visibility_parity_for_failed_short_bridge_and_curated():
    failed = conversation()
    failed['status'] = 'failed'
    assert home_feed._visible(failed) is False
    hidden = conversation(sync_bridge_pending={'expires_at': 9999999999})
    assert not home_feed._visible(hidden)
    hidden['starred'] = True
    assert home_feed._visible(hidden)
    floor = conversation(relevance_decision={'reason': 'content_below_floor'})
    assert not home_feed._visible(floor)
    floor['user_title'] = 'User kept title'
    assert home_feed._visible(floor)


def test_prepare_reserves_query_limit_before_early_stream_cancel(store, monkeypatch):
    monkeypatch.setattr(home_feed, 'MAX_PREPARE_BYTES', 16000)
    for index in range(50):
        store.put(f'users/u/conversations/c{index:03d}', {**conversation(), 'structured': {'overview': 'x' * 10000}})
    counter = home_feed.WORK.labels(kind='requested_read_upper_bound')
    before = counter._value.get()
    result = home_feed.prepare('u', firestore_client=store)
    requested = counter._value.get() - before
    assert not result['ready']
    assert result['processed'] < 50
    assert 53 <= requested <= home_feed.MAX_PREPARE_READS
    # Only consumed snapshots count as processed; the reservation also includes
    # source snapshots the SDK may have prefetched before iterator cancellation.
    assert requested > len(store.reads)


@pytest.mark.parametrize('hidden_field', ['recording', 'home_hidden'])
def test_prepare_excludes_recordings_and_home_hidden_rows(store, hidden_field):
    store.put('users/u/conversations/visible', conversation())
    store.put('users/u/conversations/hidden', conversation(**{hidden_field: True}))
    drain(store)
    result = home_feed.feed('u', firestore_client=store)
    assert [item['detail_id'] for item in result['items']] == ['visible']


def test_v3_failure_and_manual_intent_are_not_hidden_by_legacy_home_step(monkeypatch):
    from database import home_feed as feed

    assert 'v3_derived' in feed.CONVERSATION_FIELDS
    row = {
        'id': 'v3',
        'v3_derived': True,
        'home_hidden': False,
        'status': 'completed',
        'summary_retryable': True,
        'tile_state': 'failed',
        'structured': {'title': 'A plan'},
    }
    assert feed._visible(row)
    assert not feed._visible(dict(row, home_hidden=True))
    assert not feed._visible(dict(row, v3_derived=False))


# --- SCA-5535 PR2: Home is conversation-only; mixed revisions converge ---------------------------

CONTROL_PATH = f'users/u/episode_links/{home_feed.CONTROL}'


def _episode_reads(store):
    return [path for path, _ in store.reads if path.startswith('users/u/episodes')]


def test_older_revision_episodes_phase_continuation_passes_through_without_episode_reads(store):
    store.put('users/u/conversations/c', conversation())
    drain(store)
    # An older revision left its schema-1 scan in the episodes phase with a cursor, and
    # its writer stamped a dirty receipt naming an episode during the rollout.
    store.docs[CONTROL_PATH] = dict(store.docs[CONTROL_PATH], phase='episodes', cursor='e-17', ready=False)
    store.put('users/u/episodes/e-17', {'started_at': AT, 'status': 'closed', 'conversation_ids': ['c']})
    store.put('users/u/episode_links/c', {'home_dirty': True, 'episode_id': 'e-17'})
    store.reads.clear()
    drain(store)
    control = store.docs[CONTROL_PATH]
    assert control['schema'] == home_feed.SCHEMA and control['phase'] == 'dirty' and control['cursor'] is None
    assert store.docs['users/u/episode_links/c']['home_dirty'] is False
    assert _episode_reads(store) == []
    assert 'home_prepare_state' not in store.docs['users/u/episodes/e-17']
    assert [item['detail_id'] for item in home_feed.feed('u', firestore_client=store)['items']] == ['c']


def test_new_revision_persists_only_schema_one_phases_an_older_revision_resumes(store):
    for n in range(home_feed.PREPARE_LIMIT + 3):
        store.put(f'users/u/conversations/c{n:03}', conversation())
    phases = []
    for _ in range(200):
        result = home_feed.prepare('u', firestore_client=store)
        control = store.docs[CONTROL_PATH]
        assert control['schema'] == home_feed.SCHEMA
        phases.append(control['phase'])
        if result['ready']:
            break
    assert set(phases) <= {'conversations', 'dirty'} and phases[-1] == 'dirty'
    assert _episode_reads(store) == []
    items = home_feed.feed('u', firestore_client=store, limit=100)['items']
    assert len(items) == home_feed.PREPARE_LIMIT + 3


def test_feed_never_reads_episodes_even_when_old_episode_cards_exist(store):
    store.put('users/u/conversations/c', conversation())
    store.put(
        'users/u/episodes/e',
        {'home_visible': True, 'home_sort_at': AT, 'home_projection_schema': home_feed.SCHEMA, 'status': 'closed'},
    )
    drain(store)
    store.reads.clear()
    result = home_feed.feed('u', firestore_client=store)
    assert [item['kind'] for item in result['items']] == ['conversation']
    assert _episode_reads(store) == []


@pytest.mark.parametrize('segments', [[], [{'text': '   '}], b'corrupt'])
def test_legacy_end_notes_stay_withheld_without_another_builder_pass(segments):
    row = conversation(
        v3_end_record=True,
        v3_notes_written=True,
        manual_end=True,
        summary_output_present=True,
        transcript_segments=segments,
        transcript_segments_compressed=isinstance(segments, bytes),
    )
    for defer in (True, False):
        result = conversations.prepare_conversation_for_read(deepcopy(row), 'u', defer_home_title=defer)
        assert result['status'] == 'processing'
        assert result['tile_state'] == 'transcribing'
        assert not result['structured']['overview'] and not result['structured']['title']
        assert not result['summary_output_present'] and not result['v3_notes_written']


def test_legacy_end_compact_card_withholds_already_published_display(store):
    store.put('users/u/conversations/c', conversation(v3_end_record=True, manual_end=True))
    drain(store)
    expired = home_step.PROCESSING_AGE_TOTAL.labels(reason=home_step.HomeProcessingAgeReason.EXPIRED)
    before = expired._value.get()
    (card,) = home_feed.feed('u', firestore_client=store)['items']
    assert expired._value.get() == before
    assert card['status'] == 'processing'
    assert card['home_step'] == home_step.FAILED  # Already beyond the normal processing deadline.
    assert not card['title'] and not card['preview'] and not card['summary_available']


@pytest.mark.parametrize('status', ['processing', 'merging'])
def test_genuine_expired_processing_counts_once_per_classification(status):
    expired = home_step.PROCESSING_AGE_TOTAL.labels(reason=home_step.HomeProcessingAgeReason.EXPIRED)
    before = expired._value.get()
    assert home_step.classify({'status': status, 'finished_at': AT}) == home_step.FAILED
    assert expired._value.get() == before + 1


def test_readable_end_with_stale_marker_keeps_its_notes():
    row = conversation(v3_end_record=True, manual_end=True, transcript_segments=[{'text': 'Stored words'}])
    result = conversations.prepare_conversation_for_read(row, 'u')
    assert result['status'] == 'completed'
    assert result['structured']['overview'] == 'Useful notes'
