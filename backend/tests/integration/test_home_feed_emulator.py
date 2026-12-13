"""Compact Home acceptance against a disposable loopback Firestore emulator.

Exercise SDK encoding, atomic write augmentation and real transactions rather
than replacing the transaction runner. No cloud fallback or customer identity.
"""

import json
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import home_feed

pytestmark = pytest.mark.integration
AT = datetime(2026, 11, 15, 8, tzinfo=timezone.utc)


@pytest.fixture
def world():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('explicit loopback Firestore emulator required; no cloud fallback')
    client = firestore.Client(project='demo-home-feed', credentials=AnonymousCredentials())
    uid = 'home-feed-fixture-' + uuid4().hex
    user = client.collection('users').document(uid)
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    try:
        yield client, uid, user
    finally:
        # The owning mobile session destroys this synthetic emulator inventory.
        client.close()


def source(title, *, at=AT):
    return {
        'started_at': at,
        'created_at': AT,
        'finished_at': at + timedelta(minutes=2),
        'status': 'completed',
        'record_projection_revision': 'fixture-ready',
        'structured': {'title': title, 'overview': 'Synthetic saved notes'},
        'source': 'omi',
    }


def drain(client, uid):
    for step in range(60):
        result = home_feed.prepare(uid, firestore_client=client)
        assert result['processed'] <= home_feed.PREPARE_LIMIT
        if result['ready']:
            assert result['has_more'] is False
            return step + 1
    pytest.fail('bounded synthetic preparation did not converge')


def seed_group(user, count=2, *, composed=True):
    batch = user._client.batch()
    ids = [f'member-{i:03}' for i in range(count)]
    for i, cid in enumerate(ids):
        batch.set(user.collection('conversations').document(cid), source(f'Synthetic member {i}'))
        batch.set(user.collection('episode_links').document(cid), {'episode_id': 'episode'})
    batch.set(
        user.collection('episodes').document('episode'),
        {
            'started_at': AT,
            'status': 'closed',
            'conversation_ids': ids,
            **({'composed_at': AT} if composed else {}),
        },
    )
    batch.commit()
    return ids


def test_real_transactions_prepare_and_keyset_continuation_ignore_episode_groups(world):
    client, uid, user = world
    seed_group(user)
    for i in range(4):
        user.collection('conversations').document(f'old-{i}').set(
            source(f'Synthetic older {i}', at=AT - timedelta(days=i + 1))
        )
    with pytest.raises(home_feed.PreparationRequired):
        home_feed.feed(uid, firestore_client=client)
    drain(client, uid)
    first = home_feed.feed(uid, limit=2, firestore_client=client)
    # Episodes are retired (SCA-5535): a former episode's members are ordinary rows.
    assert {card['kind'] for card in first['items']} == {'conversation'}
    assert first['has_more'] is True
    seen = [card['id'] for card in first['items']]
    cursor = first['next_cursor']
    while cursor:
        page = home_feed.feed(uid, limit=2, cursor=cursor, firestore_client=client)
        seen.extend(card['id'] for card in page['items'])
        cursor = page['next_cursor']
    assert len(seen) == len(set(seen)) == 6
    assert not any(cid.startswith('episode:') for cid in seen)


def test_acknowledged_remote_deletion_invalidates_and_removes_old_display(world):
    client, uid, user = world
    ids = seed_group(user)
    drain(client, uid)
    before = home_feed.feed(uid, firestore_client=client)
    assert {card['detail_id'] for card in before['items']} == set(ids)
    user.collection('conversations').document(ids[0]).delete()
    with pytest.raises(home_feed.PreparationRequired):
        home_feed.feed(uid, firestore_client=client)
    drain(client, uid)
    after = home_feed.feed(uid, firestore_client=client)
    assert after['generation'] != before['generation']
    assert [card['detail_id'] for card in after['items']] == [ids[1]]
    assert 'Synthetic member 0' not in json.dumps(after, default=str)


def test_upload_custody_progress_keeps_prepared_cards_until_a_content_edit(world):
    client, uid, user = world
    ref = user.collection('conversations').document('recording')
    ref.set(source('Synthetic recording'))
    drain(client, uid)
    before = home_feed.feed(uid, firestore_client=client)
    version = ref.get().to_dict()['home_source_version']
    ref.update({'record_upload_sessions': {'live': True}})
    ref.update({'record_upload_sessions': {}, 'audio_files': []})
    assert ref.get().to_dict()['home_source_version'] == version
    assert home_feed.feed(uid, firestore_client=client) == before
    ref.update({'record_upload_sessions': {}, 'user_title': 'Synthetic renamed'})
    with pytest.raises(home_feed.PreparationRequired):
        home_feed.feed(uid, firestore_client=client)


def test_hard_episode_delete_recovers_surviving_member_history(world):
    client, uid, user = world
    ids = seed_group(user)
    drain(client, uid)
    user.collection('episodes').document('episode').delete()
    drain(client, uid)
    page = home_feed.feed(uid, firestore_client=client)
    assert {card['id'] for card in page['items']} == {f'conversation:{cid}' for cid in ids}


def test_dense_former_episode_prepares_in_bounded_chunks_as_conversation_rows(world):
    client, uid, user = world
    seed_group(user, count=120)
    steps = drain(client, uid)
    assert steps > 1
    page = home_feed.feed(uid, limit=100, firestore_client=client)
    assert len(page['items']) == 100 and page['has_more'] is True
    assert {card['kind'] for card in page['items']} == {'conversation'}


def test_older_revision_episodes_phase_passes_through_in_real_transactions(world):
    """SCA-5535 PR2: a schema-1 control an older revision left mid-episodes converges."""
    client, uid, user = world
    ids = seed_group(user)
    drain(client, uid)
    control = user.collection('episode_links').document(home_feed.CONTROL)
    control.update({'phase': 'episodes', 'cursor': 'episode', 'ready': False})
    user.collection('episode_links').document(ids[0]).set({'home_dirty': True}, merge=True)
    drain(client, uid)
    state = control.get().to_dict()
    assert state['schema'] == home_feed.SCHEMA and state['phase'] == 'dirty' and state['cursor'] is None
    assert user.collection('episode_links').document(ids[0]).get().to_dict()['home_dirty'] is False
    assert 'home_prepare_state' not in (user.collection('episodes').document('episode').get().to_dict() or {})
    page = home_feed.feed(uid, firestore_client=client)
    assert {card['detail_id'] for card in page['items']} == set(ids)
