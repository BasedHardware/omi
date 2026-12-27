"""Real journal apply/Undo/Redo for synthetic people, tasks and duplicate captures."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from database import memory_ledger, review_changes, review_people, review_store, task_intelligence_control
from database.legal_holds import DestructiveOperationInProgress
from models.agent_tools import HarnessEdit, Search, tool_schemas
from tests.support.dream_firestore import DreamFirestore
from utils.agent_capabilities import tools as dream_tools
from utils.agent_capabilities import cleanup_edits as dream_cleanup_edits

UID = 'synthetic-harness-cleanup-owner'
NOW = datetime.now(timezone.utc)
SPEECH = 'Today the invented project team discussed the workshop plan and agreed to draft a complete outline for the next synthetic meeting with sample materials.'


def conversation(key):
    return {
        'id': key,
        'status': 'completed',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW + timedelta(minutes=2),
        'language': 'xx',
        'structured': {'title': 'Synthetic workshop'},
        'transcript_segments': [{'id': 'segment-one', 'text': SPEECH, 'start': 0, 'end': 120, 'is_user': True}],
    }


def task(key):
    return {
        'id': key,
        'description': 'Draft the invented workshop outline.',
        'status': 'active',
        'completed': False,
        'created_at': NOW,
        'updated_at': NOW,
        'source': 'conversation',
        'conversation_id': 'one',
        'owner': 'user',
        'account_generation': 0,
    }


@pytest.fixture
def store(monkeypatch):
    db = DreamFirestore()
    from database import vector_db

    monkeypatch.setattr(vector_db, 'index', None)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_store, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(task_intelligence_control, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(memory_ledger, 'transactional', lambda fn: fn)
    db.rows[('users', UID)] = {}
    db.rows[('users', UID, 'task_intelligence_control', 'state')] = {'account_generation': 0}
    for key in ('one', 'two'):
        db.rows[('users', UID, 'conversations', key)] = conversation(key)
        db.rows[('users', UID, 'action_items', key)] = task(key)
    db.rows[('users', UID, 'people', 'junk')] = {'id': 'junk', 'name': 'Canadian', 'created_at': NOW, 'updated_at': NOW}
    return db


def records(db):
    return {
        '/'.join(path[2:]): deepcopy(row)
        for path, row in db.rows.items()
        if path[:2] == ('users', UID) and len(path) == 4 and path[2] in {'conversations', 'people', 'action_items'}
    }


def edit(kind, **kwargs):
    targets = {
        'dismiss_person': 'people/junk',
        'merge_tasks': 'action_items/one',
        'retire_task': 'action_items/one',
        'merge_conversations': 'conversations/one',
        'set_language': 'conversations/one',
    }
    return HarnessEdit(
        kind=kind, target=targets[kind], reason='Synthetic evidenced cleanup', evidence=['conversations/one'], **kwargs
    )


@pytest.mark.parametrize(
    'operation',
    [
        edit('dismiss_person'),
        edit('retire_task'),
        edit('merge_tasks', other='action_items/two'),
        edit('merge_conversations', other='conversations/two'),
        edit('set_language', before='xx', after='en'),
    ],
)
def test_each_cleanup_applies_and_exactly_restores_missing_fields_on_undo_and_redo(store, operation):
    generation = ('users', UID, 'people_meta', 'generation')
    is_people = operation.target.startswith('people/')
    original = deepcopy(store.rows[('users', UID, *operation.target.split('/'))])
    seen = records(store)
    fences = dream_tools.proposal_fences(UID, {'records': seen})
    assert dream_tools.apply_edit(UID, operation, seen, expected_records=fences) == 'applied'
    assert store.rows.get(generation) == ({'generation': 1} if is_people else None)
    path = ('users', UID, *operation.target.split('/'))
    after = deepcopy(store.rows[path])
    journal = next(
        review_store.decode_doc(UID, row) for key, row in store.rows.items() if key[2:3] == ('review_changes',)
    )
    change = journal['change']
    assert change['edit_kind'] == operation.kind and change['before']
    assert change['context']['segments'][0]['text'] == SPEECH
    review_changes.set_undone(UID, change['change_id'], True)
    assert store.rows.get(generation) == ({'generation': 2} if is_people else None)
    assert store.rows[path] == original
    assert not review_changes.agent_change_allowed(UID, dream_tools.edit_key(operation, seen))
    review_changes.set_undone(UID, change['change_id'], False)
    assert store.rows.get(generation) == ({'generation': 3} if is_people else None)
    assert store.rows[path] == after


@pytest.mark.parametrize('changed', ['row', 'generation', 'account_delete'])
def test_later_user_edit_generation_or_deletion_prevents_cleanup_reversal(store, changed):
    operation = edit('merge_tasks', other='action_items/two')
    seen = records(store)
    dream_tools.apply_edit(UID, operation, seen, expected_records=dream_tools.proposal_fences(UID, {'records': seen}))
    change = next(
        review_store.decode_doc(UID, row)['change']
        for key, row in store.rows.items()
        if key[2:3] == ('review_changes',)
    )
    if changed == 'row':
        store.rows[('users', UID, 'action_items', 'one')]['superseded_by'] = 'a-later-survivor'
    elif changed == 'generation':
        store.rows[('users', UID, 'task_intelligence_control', 'state')]['account_generation'] = 1
    else:
        store.rows[('account_deletions', UID)] = {'wipe_status': 'pending'}
    before = deepcopy(store.rows[('users', UID, 'action_items', 'one')])
    with pytest.raises((review_store.ReviewConflict, memory_ledger.LegacyCommitPrivacyFence)):
        review_changes.set_undone(UID, change['change_id'], True)
    assert store.rows[('users', UID, 'action_items', 'one')] == before


@pytest.mark.parametrize(
    'field,value',
    [
        ('source', 'manual'),
        ('updated_at', NOW + timedelta(seconds=1)),
        ('apple_reminder_id', 'synthetic-link'),
        ('recurrence_rule', 'FREQ=DAILY'),
    ],
)
def test_user_created_edited_linked_or_recurring_tasks_are_protected(store, field, value):
    seen = records(store)
    seen['action_items/one'][field] = value
    with pytest.raises(ValueError, match='agent_task_user_protected'):
        dream_tools.validate_edit(edit('retire_task'), seen)


@pytest.mark.parametrize(
    'field,value,reason',
    [
        ('started_at', NOW + timedelta(hours=1), 'capture_time_unavailable'),
        ('user_title', 'User kept this recording', 'conversation_user_protected'),
        ('transcript_segments', [{'text': 'Different speech ' * 30}], 'capture_speech_mismatch'),
    ],
)
def test_conversation_merge_requires_unprotected_overlapping_matching_speech(store, field, value, reason):
    seen = records(store)
    seen['conversations/two'][field] = value
    with pytest.raises(ValueError, match=reason):
        dream_tools.validate_edit(edit('merge_conversations', other='conversations/two'), seen)


def test_cleanup_retains_audio_and_survivor_and_never_hard_deletes(store):
    path = ('users', UID, 'conversations', 'one')
    store.rows[path]['audio_files'] = [{'id': 'synthetic-audio'}]
    seen = records(store)
    survivor = deepcopy(store.rows[('users', UID, 'conversations', 'two')])
    dream_tools.apply_edit(UID, edit('merge_conversations', other='conversations/two'), seen)
    assert store.rows[path]['audio_files'] == [{'id': 'synthetic-audio'}]
    assert store.rows[path]['dream_duplicate_of'] == 'two'
    assert 'discarded' not in store.rows[path] and store.rows[path]['status'] == 'completed'
    assert not dream_tools.conversations.is_visible_conversation(store.rows[path])
    assert dream_tools.conversations.is_visible_conversation(store.rows[path], include_discarded=True)
    assert store.rows[('users', UID, 'conversations', 'two')] == survivor


def person_merge_records(store):
    for key, name in [('left', 'Qorbi'), ('right', 'Qorby')]:
        store.rows[('users', UID, 'people', key)] = {
            'id': key,
            'name': name,
            'entity_id': 'person:' + key,
            'type': 'person',
        }
    return records(store)


def person_merge():
    return HarnessEdit(
        kind='merge_people',
        target='people/left',
        other='people/right',
        reason='Synthetic split identity',
        evidence=['conversations/one'],
    )


@pytest.mark.parametrize('authority', ['user', 'dream'])
def test_undo_blocks_verified_people_merge_after_rename_until_manual_merge(store, authority):
    import asyncio
    from utils.agent_capabilities.staging import stage

    seen = person_merge_records(store)
    edit = person_merge()
    assert dream_tools.apply_edit(UID, edit, seen, authority=authority) == 'applied'
    [entry] = [
        review_store.decode_doc(UID, row) for path, row in store.rows.items() if path[2:3] == ('review_changes',)
    ]
    assert entry['edit_key'].startswith('agent:user:' if authority == 'user' else 'agent:merge_people:')
    review_changes.set_undone(UID, entry['change']['change_id'], True)
    assert not review_changes.agent_change_allowed(UID, entry['edit_key'])

    store.rows[('users', UID, 'people', 'left')]['name'] = 'Different name'
    seen = records(store)
    reverse = edit.model_copy(update={'target': edit.other, 'other': edit.target})
    for operation in (edit, reverse):
        with pytest.raises(ValueError, match='agent_suppressed'):
            asyncio.run(stage(UID, operation, seen, authority='dream'))
        assert dream_tools.apply_edit(UID, operation, seen) == 'suppressed'
    left = store.rows[('users', UID, 'knowledge_nodes', 'person:left')]
    assert 'redirect_entity_id' not in left
    with review_store.user_request_authority('another-owner'), pytest.raises(review_store.ReviewConflict):
        dream_tools.apply_edit(UID, reverse, seen, authority='user')
    assert not review_changes.agent_change_allowed(UID, dream_tools.edit_key(edit), edit, seen)
    with review_store.user_request_authority(UID):
        assert dream_tools.apply_edit(UID, reverse, seen, authority='user') == 'applied'
    assert store.rows[('users', UID, 'knowledge_nodes', 'person:left')]['redirect_entity_id'] == 'person:right'
    for key in review_people.keys(('person:left', 'person:right')):
        assert ('users', UID, 'review_do_not_redo', review_store.safe_id(key)) not in store.rows


@pytest.mark.parametrize('authority', ['user', 'dream'])
@pytest.mark.parametrize('links', [[('c', 'left')], [('c', 'left'), ('d', 'c')], [('c', 'right'), ('d', 'left')]])
def test_undo_follows_people_into_nested_groups_and_manual_merge_releases_them(store, links, authority, monkeypatch):
    def latest_change_id():
        path = next(key for key in reversed(store.rows) if key[2:3] == ('review_changes',))
        return review_store.decode_doc(UID, store.rows[path])['change']['change_id']

    seen = person_merge_records(store)
    with review_store.user_request_authority(UID):
        assert dream_tools.apply_edit(UID, person_merge(), seen, authority=authority) == 'applied'
    review_changes.set_undone(UID, latest_change_id(), True)
    for key in ('c', 'd'):
        store.rows[('users', UID, 'people', key)] = {
            'name': key,
            'id': key,
            'type': 'person',
            'entity_id': 'person:' + key,
        }

    def merge(left, right):
        return person_merge().model_copy(update={'target': 'people/' + left, 'other': 'people/' + right})

    intermediate = []
    for parent, child in links:
        assert dream_tools.apply_edit(UID, merge(parent, child), records(store)) == 'applied'
        intermediate.append(latest_change_id())
    root = links[-1][0]
    other = 'c' if links[0][1] == 'right' else 'right'
    seen = records(store)
    for candidate in (merge(root, other), merge(other, root)):
        assert dream_tools.apply_edit(UID, candidate, seen) == 'suppressed'
    with monkeypatch.context() as admission:
        admission.setattr(review_changes, 'agent_change_allowed', lambda *args: True)
        with pytest.raises(review_store.ReviewConflict, match='undone'):
            dream_tools.apply_edit(UID, merge(root, other), seen)
    assert 'redirect_entity_id' not in store.rows.get(('users', UID, 'knowledge_nodes', 'person:' + other), {})
    with review_store.user_request_authority(UID):
        assert dream_tools.apply_edit(UID, merge(other, root), seen, authority='user') == 'applied'
    for key in review_people.keys(('person:left', 'person:right')):
        assert ('users', UID, 'review_do_not_redo', review_store.safe_id(key)) not in store.rows
    final = latest_change_id()
    # With C <- A, D <- C, B <- D, splitting D <- C first would detach A
    # while the original A/B block is still held by the B <- D journal.
    before = deepcopy(store.rows)
    with pytest.raises(review_store.ReviewConflict, match='newer people merge'):
        review_changes.set_undone(UID, intermediate[-1], True)
    assert store.rows == before
    for undone in (True, False, True):
        review_changes.set_undone(UID, final, undone)
        original = review_people.keys(('person:left', 'person:right'))[0]
        assert (('users', UID, 'review_do_not_redo', review_store.safe_id(original)) in store.rows) == undone
    for change_id in reversed(intermediate):
        review_changes.set_undone(UID, change_id, True)
    assert dream_tools.apply_edit(UID, merge('right', 'left'), records(store)) == 'suppressed'
    # A different reference spelling selects a different Dream change ID.
    alt = person_merge().model_copy(update={'target': 'entity/person:left', 'other': 'entity/person:right'})
    fresh = records(store)
    fresh.update({alt.target: fresh['people/left'], alt.other: fresh['people/right']})
    assert dream_tools.apply_edit(UID, alt, fresh) == 'suppressed'


@pytest.mark.parametrize(
    'pair', [None, {}, {1: 'a', 2: 'b'}, [None, 'person:y'], ('person:', 'person:y'), ('person:x', 'person:x')]
)
def test_empty_or_invalid_pair_does_not_create_an_undo_key(pair):
    assert review_people.keys(pair) == ()


def _people_groups(store, left, right):
    seen = person_merge_records(store)
    nodes = ('users', UID, 'knowledge_nodes')
    for name, size in [('left', left), ('right', right)]:
        root = 'person:' + name
        members = [root + str(i) for i in range(1, size)]
        store.rows[(*nodes, root)] = {
            'id': root,
            'node_type': 'person',
            'label': seen['people/' + name]['name'],
            'merged_entity_ids': members,
        }
        for member in members:
            store.rows[(*nodes, member)] = {'id': member, 'redirect_entity_id': root}
    return seen


@pytest.mark.parametrize('sizes', [(41, 1), (5, 5)])
def test_owner_merges_large_groups_and_undo_restores_only_lifted_blocks(store, sizes):
    seen = _people_groups(store, *sizes)
    markers = ('users', UID, 'review_do_not_redo')
    lifted = []
    if sizes == (5, 5):
        for i in (1, 2):
            key = review_people.keys((f'person:left{i}', f'person:right{i}'))[0]
            lifted.append(key)
            store.rows[(*markers, review_store.safe_id(key))] = {'edit_key': key}
    with pytest.raises(review_people.UnverifiedPair):
        dream_tools.apply_edit(UID, person_merge(), seen)
    with review_store.user_request_authority(UID):
        assert dream_tools.apply_edit(UID, person_merge(), seen, authority='user') == 'applied'
    [journal] = [
        review_store.decode_doc(UID, row) for path, row in store.rows.items() if path[2:3] == ('review_changes',)
    ]
    assert sorted(lifted) == journal.get('lifted_people_keys', [])
    assert not any(path[:3] == markers for path in store.rows)
    for undone in (True, False, True):
        review_changes.set_undone(UID, journal['change']['change_id'], undone)
        actual = {row['edit_key'] for path, row in store.rows.items() if path[:3] == markers}
        direct = review_people.keys(('person:left', 'person:right'))[0]
        # Redo clears pair blocks, while the one-off request receipt stays.
        assert actual == ({journal['edit_key'], direct, *lifted} if undone else {journal['edit_key']})


@pytest.mark.parametrize('limit', ['reads', 'markers'])
def test_manual_people_merge_limits_are_actionable_and_atomic(store, monkeypatch, limit):
    seen = _people_groups(store, 5, 5)
    if limit == 'reads':
        monkeypatch.setattr(review_people, '_MAX_OWNER_READS', 480)
    else:
        monkeypatch.setattr(review_people, '_MAX_LIFTED_MARKERS', 1)
        for key in review_people.keys(('person:left1', 'person:right2'))[:2]:
            store.rows[('users', UID, 'review_do_not_redo', review_store.safe_id(key))] = {'edit_key': key}
    before = deepcopy(store.rows)
    with review_store.user_request_authority(UID), pytest.raises(
        review_store.ReviewConflict, match='Undo a recent merge'
    ):
        dream_tools.apply_edit(UID, person_merge(), seen, authority='user')
    assert store.rows == before


def test_ambiguous_or_oversized_groups_never_admit_an_automatic_merge(store):
    seen = person_merge_records(store)
    edit = person_merge()
    for members in (['person:left'], ['person:right'], ['person:missing'], ['person:' + str(i) for i in range(17)]):
        store.rows[('users', UID, 'knowledge_nodes', 'person:left')] = {'merged_entity_ids': members}
        with pytest.raises(review_people.UnverifiedPair):
            review_changes.agent_change_allowed(UID, dream_tools.edit_key(edit), edit, seen)


@pytest.mark.parametrize('prefix', ['agent:', 'dream:', 'merge:', 'mixed'])
def test_old_pair_marker_blocks_another_reference_spelling_without_history_reads(store, prefix):
    seen = person_merge_records(store)
    edit = person_merge()
    typed = edit.model_copy(update={'target': 'entity/person:right', 'other': 'entity/person:left'})
    key = dream_tools.edit_key(typed).replace('agent:', prefix)
    if prefix == 'merge:':
        key = 'merge:person:left:person:right'
    elif prefix == 'mixed':
        key = dream_tools.edit_key(edit.model_copy(update={'target': 'knowledge_nodes/person:left'}))
    marker = ('users', UID, 'review_do_not_redo', review_store.safe_id(key))
    store.rows[marker] = {'edit_key': key, 'change_id': 'previous'}
    original = deepcopy(store.rows)
    assert dream_tools.apply_edit(UID, edit, seen) == 'suppressed'
    assert store.rows == original
    assert not any(path[2:3] == ('review_changes',) for path in store.reads)
    assert review_changes.agent_change_allowed('other-owner', dream_tools.edit_key(edit), edit, seen)


def test_people_merge_rechecks_undo_in_writer_even_after_admission(store, monkeypatch):
    seen = person_merge_records(store)
    edit = person_merge()
    key = dream_tools.edit_key(edit)
    assert review_changes.agent_change_allowed(UID, key, edit, seen)
    # Simulate the earlier check admitting this attempt before a concurrent Undo.
    monkeypatch.setattr(review_changes, 'agent_change_allowed', lambda *args: True)
    other_key = 'merge:person:left:person:right'
    path = ('users', UID, 'review_do_not_redo', review_store.safe_id(other_key))
    store.rows[path] = {'edit_key': other_key, 'change_id': 'concurrent'}
    with pytest.raises(review_store.ReviewConflict, match='undone'):
        dream_tools.apply_edit(UID, edit, seen)
    assert 'redirect_entity_id' not in store.rows[('users', UID, 'knowledge_nodes', 'person:right')]
    assert path in store.rows
    assert not any(key[2:3] == ('review_changes',) for key in store.rows)


def test_missing_person_snapshot_cannot_publish_merge_offer(store):
    seen = person_merge_records(store)
    edit = person_merge()
    del seen[edit.other]
    assert not review_changes.agent_change_allowed(UID, dream_tools.edit_key(edit), edit, seen)


def test_random_old_user_marker_does_not_identify_a_pair(store):
    seen = person_merge_records(store)
    edit = person_merge()
    key = 'agent:user:old-request'
    marker = ('users', UID, 'review_do_not_redo', review_store.safe_id(key))
    store.rows[marker] = {'edit_key': key, 'change_id': 'unrelated'}
    assert review_changes.agent_change_allowed(UID, dream_tools.edit_key(edit), edit, seen)
    assert not any(path[2:3] == ('review_changes',) for path in store.reads)
    assert store.rows[marker]['change_id'] == 'unrelated'


def test_person_bootstrap_merge_undo_redo_and_visible_survivor(store):
    seen = person_merge_records(store)
    operation = person_merge()
    fences = dream_tools.proposal_fences(UID, {'records': seen})
    assert fences['knowledge_nodes/person:left'] is None
    assert dream_tools.apply_edit(UID, operation, seen, expected_records=fences) == 'applied'
    left = ('users', UID, 'knowledge_nodes', 'person:left')
    right = ('users', UID, 'knowledge_nodes', 'person:right')
    assert store.rows[right]['redirect_entity_id'] == 'person:left'
    journal = next(
        review_store.decode_doc(UID, row) for key, row in store.rows.items() if key[2:3] == ('review_changes',)
    )
    change = journal['change']
    assert change['before'] == 'Qorbi + Qorby' and change['after'] == 'Qorbi'
    assert [ref['id'] for ref in change['refs']] == ['left', 'right']
    after = deepcopy((store.rows[left], store.rows[right]))
    review_changes.set_undone(UID, change['change_id'], True)
    assert 'redirect_entity_id' not in store.rows[right]
    assert 'merged_entity_ids' not in store.rows[left]
    assert not review_changes.agent_change_allowed(UID, dream_tools.edit_key(operation), operation, seen)
    review_changes.set_undone(UID, change['change_id'], False)
    assert (store.rows[left], store.rows[right]) == after
    assert review_changes.agent_change_allowed(UID, dream_tools.edit_key(operation))


@pytest.mark.parametrize(
    'changed',
    [
        None,
        'id',
        'label',
        'label_lower',
        'node_type',
        'aliases',
        'aliases_lower',
        'memory_ids',
        'redirect_entity_id',
        'merged_entity_ids',
        'extra',
        'person',
        'missing_witness',
    ],
)
def test_person_bootstrap_gate_retry_accepts_only_exact_canonical_nodes(store, monkeypatch, changed):
    seen = person_merge_records(store)
    monkeypatch.setattr(dream_tools, 'proposal_record', lambda uid, ref, snapshot: records(store).get(ref))
    fences = dream_tools.proposal_fences(UID, {'records': seen})
    fences['people/missing-witness'] = None
    record = review_changes.record_agent_change

    def contend(*args, **kwargs):
        raise DestructiveOperationInProgress('canonical mutation blocked by destructive operation')

    monkeypatch.setattr(review_changes, 'record_agent_change', contend)
    with pytest.raises(DestructiveOperationInProgress):
        dream_tools.apply_verified_edit(UID, person_merge(), seen, expected_records=fences, authority='dream')
    node = store.rows[('users', UID, 'knowledge_nodes', 'person:left')]
    assert node['label'] == 'Qorbi'
    assert not any(key[2:3] == ('review_changes',) for key in store.rows)
    monkeypatch.setattr(review_changes, 'record_agent_change', record)
    if changed == 'person':
        store.rows[('users', UID, 'people', 'left')]['name'] = 'Later synthetic name'
    elif changed == 'missing_witness':
        store.rows[('users', UID, 'people', 'missing-witness')] = {'name': 'New identity'}
    elif changed:
        node[changed] = ['later'] if isinstance(node.get(changed), list) else 'later'

    def retry():
        return dream_tools.apply_verified_edit(
            UID, person_merge(), seen, expected_records=fences, authority='dream', gate_retry=True
        )

    if changed:
        with pytest.raises(review_store.ReviewConflict):
            retry()
        assert not any(key[2:3] == ('review_changes',) for key in store.rows)
    else:
        assert retry() == 'applied'
        assert store.rows[('users', UID, 'knowledge_nodes', 'person:right')]['redirect_entity_id'] == 'person:left'
    assert fences['knowledge_nodes/person:left'] is None


def test_already_merged_person_is_rejected_during_propose_with_actionable_feedback(store):
    import asyncio
    from utils.agent_capabilities.staging import stage

    seen = person_merge_records(store)
    operation = person_merge()
    dream_tools.apply_edit(UID, operation, seen, expected_records=dream_tools.proposal_fences(UID, {'records': seen}))
    with pytest.raises(ValueError, match='agent_person_already_merged'):
        asyncio.run(stage(UID, operation, seen, authority='dream'))


@pytest.mark.parametrize('race', ['node', 'missing_witness'])
def test_person_bootstrap_cannot_bless_post_bootstrap_changes(store, monkeypatch, race):
    seen = person_merge_records(store)
    fences = dream_tools.proposal_fences(UID, {'records': seen})
    fences['people/missing-witness'] = None
    original = review_changes.record_agent_change

    def racing(*args, **kwargs):
        if race == 'node':
            store.rows[('users', UID, 'knowledge_nodes', 'person:left')]['label'] = 'A later edit'
        else:
            store.rows[('users', UID, 'people', 'missing-witness')] = {'name': 'New identity'}
        return original(*args, **kwargs)

    monkeypatch.setattr(review_changes, 'record_agent_change', racing)
    with pytest.raises(review_store.ReviewConflict):
        dream_tools.apply_edit(UID, person_merge(), seen, expected_records=fences)
    assert not any(key[2:3] == ('review_changes',) for key in store.rows)


@pytest.mark.parametrize(
    'field', ['speech_samples', 'speaker_embedding', 'user_confirmed', 'is_user_created', 'pinned', 'label_evidence']
)
def test_autonomous_person_merge_preserves_user_identity(store, field):
    seen = person_merge_records(store)
    seen['people/right'][field] = True
    with pytest.raises(ValueError, match='agent_person_user_protected'):
        dream_tools.validate_edit(person_merge(), seen, authority='dream')
    dream_tools.validate_edit(person_merge(), seen, authority='user')


def test_new_schemas_report_precise_validation_and_keep_bounded_tool_outputs():
    with pytest.raises(ValidationError):
        HarnessEdit(kind='retire_memory', target='memory_items/one', reason=' ', evidence=['conversations/one'])
    with pytest.raises(ValidationError):
        Search(limit=100)
    assert {tool['function']['name'] for tool in tool_schemas()} == {
        'search',
        'read',
        'propose_edit',
        'ask',
        'learn_term',
        'finish',
    }


def test_cleanup_fences_cannot_be_replaced_with_a_newer_target_snapshot(store):
    operation = edit('retire_task')
    seen = records(store)
    fences = dream_tools.proposal_fences(UID, {'records': seen})
    store.rows[('users', UID, 'action_items', 'one')]['description'] = 'Concurrent user change'
    with pytest.raises(review_store.ReviewConflict):
        dream_tools.apply_edit(UID, operation, seen, expected_records=fences)
    assert not store.rows[('users', UID, 'action_items', 'one')].get('deleted')


def test_undo_suppression_keys_ignore_merge_direction_and_optional_before_text(store):
    seen = records(store)
    operation = edit('merge_tasks', other='action_items/two')
    reversed_operation = operation.model_copy(update={'target': operation.other, 'other': operation.target})
    assert dream_tools.edit_key(operation, seen) == dream_tools.edit_key(reversed_operation, seen)
    retirement = edit('retire_task')
    quoted = retirement.model_copy(update={'before': seen[retirement.target]['description']})
    assert dream_tools.edit_key(retirement, seen) == dream_tools.edit_key(quoted, seen)


def test_redo_rejects_a_changed_or_deleted_merge_survivor(store):
    """After Undo, Redo must not restore links to a moved/removed survivor."""
    operation = edit('merge_tasks', other='action_items/two')
    seen = records(store)
    dream_tools.apply_edit(UID, operation, seen, expected_records=dream_tools.proposal_fences(UID, {'records': seen}))
    change = next(
        decoded['change']
        for decoded in (
            review_store.decode_doc(UID, row) for key, row in store.rows.items() if key[2:3] == ('review_changes',)
        )
        if decoded
    )
    review_changes.set_undone(UID, change['change_id'], True)
    store.rows[('users', UID, 'action_items', 'two')]['description'] = 'Edited while undone'
    before = deepcopy(store.rows[('users', UID, 'action_items', 'one')])
    with pytest.raises(review_store.ReviewConflict, match='survivor'):
        review_changes.set_undone(UID, change['change_id'], False)
    assert store.rows[('users', UID, 'action_items', 'one')] == before
    # Restoring the survivor lets Redo proceed.
    store.rows[('users', UID, 'action_items', 'two')]['description'] = seen['action_items/two']['description']
    review_changes.set_undone(UID, change['change_id'], False)
    assert store.rows[('users', UID, 'action_items', 'one')]['superseded_by'] == 'two'


def test_redo_rejects_a_deleted_merge_survivor(store):
    operation = edit('merge_conversations', other='conversations/two')
    seen = records(store)
    dream_tools.apply_edit(UID, operation, seen)
    change = next(
        decoded['change']
        for decoded in (
            review_store.decode_doc(UID, row) for key, row in store.rows.items() if key[2:3] == ('review_changes',)
        )
        if decoded
    )
    review_changes.set_undone(UID, change['change_id'], True)
    del store.rows[('users', UID, 'conversations', 'two')]
    with pytest.raises(review_store.ReviewConflict, match='survivor'):
        review_changes.set_undone(UID, change['change_id'], False)


def test_task_cleanup_and_reversal_bump_the_action_items_list_cache(store, monkeypatch):
    calls = []
    monkeypatch.setattr(review_changes, 'bump_action_items_list_version', lambda uid: calls.append(uid))
    operation = edit('merge_tasks', other='action_items/two')
    seen = records(store)
    dream_tools.apply_edit(UID, operation, seen, expected_records=dream_tools.proposal_fences(UID, {'records': seen}))
    change = next(
        decoded['change']
        for decoded in (
            review_store.decode_doc(UID, row) for key, row in store.rows.items() if key[2:3] == ('review_changes',)
        )
        if decoded
    )
    review_changes.set_undone(UID, change['change_id'], True)
    review_changes.set_undone(UID, change['change_id'], False)
    assert calls == [UID, UID, UID]
