"""New words that Python adds to a quiet conversation without a recording take its quiet mark off.

Real assignment and the real merge run over a strict in-memory Firestore; rows and words are synthetic.
"""

import pytest

from database import conversations as db
from database.batch_privacy_attempt import CONVERSATION_AUTHORITY_FIELDS
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_conversation_smart_merge_flatten import world  # noqa: F401
from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake, load_dependencies  # noqa: F401


def words(index, **fields):
    line = chunk(f'unit-{index}', 1000 + 10 * index, text=f'Sentence {index} is about topic {index * 7}.')
    line['transcript_segments'][0]['id'] = f'line-{index}'
    return {**line, **fields}


def quiet_conversation(**fields):
    store = StrictFirestore()
    intake(store, words(0))
    [row] = conversations(store)
    row.update({'v3_quiet_repair': True, 'data_protection_level': 'standard', **fields})
    store.rows[('users', 'u', 'conversations', row['id'])] = row
    return store, row


@pytest.mark.parametrize('replaces', [False, True])
@pytest.mark.parametrize(
    'fields, quiet',
    [({}, False), ({'v3_quiet_repair': False}, False), ({'v3_derived': True}, True)],
)
def test_an_upload_takes_the_mark_off(fields, quiet, replaces):
    """``replaces``: an upload into a server recording replaces its part of it, in a branch of its own."""
    lane = {'record_lane_owner': 'batch_sync_v1'} if replaces else {}
    store, row = quiet_conversation(**lane, **fields)
    span = {'_batch_replace_live': {'start': 1010, 'end': 1020}} if replaces else {}
    intake(store, words(1, **span), target_id=row['id'])
    [row] = conversations(store)
    assert len(row['transcript_segments']) == 2
    assert row['v3_quiet_repair'] is quiet


def test_a_repeat_of_the_same_words_leaves_the_mark():
    store, row = quiet_conversation()
    intake(store, words(0), target_id=row['id'])
    [row] = conversations(store)
    assert len(row['transcript_segments']) == 1 and row['v3_quiet_repair'] is True


def test_a_conversation_without_the_mark_gets_no_new_field():
    store, row = quiet_conversation()
    del store.rows[('users', 'u', 'conversations', row['id'])]['v3_quiet_repair']
    intake(store, words(1), target_id=row['id'])
    [row] = conversations(store)
    assert 'v3_quiet_repair' not in row


def test_the_bridge_to_a_live_conversation_takes_the_mark_off():
    """``utils/sync/bridge.py`` hands over a stored conversation instead of an upload."""
    store, live = quiet_conversation()
    other = StrictFirestore()
    intake(other, words(3))
    [row] = conversations(other)
    store.rows[('users', 'u', 'conversations', row['id'])] = row
    joined, _, _ = db.assign_sync_conversation('u', dict(row), target_id=live['id'], firestore_client=store)
    assert joined['id'] == live['id'] and len(joined['transcript_segments']) == 2
    assert joined['v3_quiet_repair'] is False


@pytest.mark.parametrize('marked', [True, False])
def test_a_merge_of_two_conversations_takes_the_mark_off(world, marked):  # noqa: F811
    world.add('p', 0, 10)
    world.add('n', 15, 10)
    if marked:
        world.raw('p')['v3_quiet_repair'] = True
    world.finish('n')
    assert world.raw('n')['sync_merged_into'] == 'p'
    assert world.raw('p').get('v3_quiet_repair') is (False if marked else None)


@pytest.mark.parametrize('replaces', [False, True])
def test_sync_append_omits_unchanged_authority(replaces):
    lane = {'record_lane_owner': 'batch_sync_v1'} if replaces else {}
    store, row = quiet_conversation(is_locked=False, home_hidden_reason=None, **lane)
    span = {'_batch_replace_live': {'start': 1010, 'end': 1020}} if replaces else {}
    intake(store, words(1, data_protection_level='standard', **span), target_id=row['id'])
    [patch] = [patch for path, patch in store.transactions[-1].updates if path[2] == 'conversations']
    assert len(patch['transcript_segments']) == 2
    assert not CONVERSATION_AUTHORITY_FIELDS.intersection(patch)
