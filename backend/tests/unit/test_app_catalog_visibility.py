"""Exercise the app catalog's policy for public reviews and owner visibility updates."""

from unittest.mock import patch

import pytest
from fastapi import HTTPException

from routers import apps


@pytest.mark.parametrize(
    'app_record',
    [
        None,
        {'id': 'fixture', 'private': True},
        {'id': 'fixture', 'uid': None, 'private': True, 'approved': True},
        {'id': 'fixture', 'uid': None, 'private': False, 'approved': False},
        {'id': 'fixture', 'uid': 'owner', 'private': True, 'approved': True},
        {'id': 'fixture', 'uid': 'owner', 'private': False, 'approved': False},
        {'id': 'fixture', 'uid': 'owner', 'private': False},
    ],
)
def test_public_reviews_require_an_approved_public_app(app_record):
    with (
        patch.object(apps, 'get_app_by_id_db', return_value=app_record),
        patch.object(apps, 'get_app_reviews') as read,
    ):
        assert apps.app_reviews('fixture') == []

    read.assert_not_called()


def test_public_app_reviews_redact_third_party_uids_for_anonymous_and_other_viewers():
    reviews = {
        'reviewer-a': {'uid': 'reviewer-a', 'review': 'Example review', 'score': 5, 'rated_at': '2026-12-01T00:00:00Z'},
        'reviewer-b': {'uid': 'reviewer-b', 'review': 'Another review', 'score': 4, 'rated_at': '2026-12-02T00:00:00Z'},
        'rating_only': {'uid': 'reviewer-c', 'review': '', 'score': 5, 'rated_at': '2026-12-03T00:00:00Z'},
    }
    app_record = {'id': 'fixture', 'uid': 'owner', 'private': False, 'approved': True}
    with (
        patch.object(apps, 'get_app_by_id_db', return_value=app_record),
        patch.object(apps, 'get_app_reviews', return_value=reviews),
    ):
        anon = apps.app_reviews('fixture')
        anon_uids = [r['uid'] for r in anon]
        assert all(u.startswith('anon_') and len(u) > 5 for u in anon_uids)
        assert len(set(anon_uids)) == 2
        assert 'reviewer-a' not in anon_uids and 'reviewer-b' not in anon_uids
        assert [r['review'] for r in anon] == ['Example review', 'Another review']

        with patch.object(apps, '_resolve_optional_viewer_uid', return_value='reviewer-a'):
            self_view = apps.app_reviews('fixture')
        assert self_view[0]['uid'] == 'reviewer-a'
        assert self_view[1]['uid'] == anon_uids[1]

        with patch.object(apps, '_resolve_optional_viewer_uid', return_value='owner'):
            owner_view = apps.app_reviews('fixture')
        assert [r['uid'] for r in owner_view] == ['reviewer-a', 'reviewer-b']


def test_owner_can_read_reviews_of_own_private_or_unapproved_app():
    reviews = {
        'reviewer-a': {'uid': 'reviewer-a', 'review': 'Draft feedback', 'score': 5, 'rated_at': '2026-12-01T00:00:00Z'},
    }
    for app_record in (
        {'id': 'fixture', 'uid': 'owner', 'private': True, 'approved': False},
        {'id': 'fixture', 'uid': 'owner', 'private': False, 'approved': False},
    ):
        with (
            patch.object(apps, 'get_app_by_id_db', return_value=app_record),
            patch.object(apps, 'get_app_reviews', return_value=reviews),
            patch.object(apps, '_resolve_optional_viewer_uid', return_value='owner'),
        ):
            result = apps.app_reviews('fixture')
        assert len(result) == 1
        assert result[0]['uid'] == 'reviewer-a'

        with (
            patch.object(apps, 'get_app_by_id_db', return_value=app_record),
            patch.object(apps, 'get_app_reviews') as read,
            patch.object(apps, '_resolve_optional_viewer_uid', return_value='other'),
        ):
            assert apps.app_reviews('fixture') == []
        read.assert_not_called()


@pytest.fixture
def example_app():
    return {
        'id': 'fixture',
        'uid': 'owner',
        'name': 'Example app',
        'description': 'Example description',
        'image': 'https://example.test/image',
        'category': 'productivity',
        'author': 'Example author',
        'capabilities': ['chat'],
        'private': False,
        'is_popular': True,
        'approved': True,
    }


@pytest.mark.parametrize('exists', [False, True])
def test_unavailable_app_detail_returns_a_neutral_not_found(example_app, exists):
    candidate = {**example_app, 'private': True} if exists else None
    with patch.object(apps, 'get_available_app_by_id_with_reviews', return_value=candidate):
        with pytest.raises(HTTPException) as exc:
            apps.get_app_details('fixture', uid='viewer')

    assert (exc.value.status_code, exc.value.detail) == (404, 'App not found')


def test_visibility_update_invalidates_popular_catalog_for_an_ordinary_app(example_app):
    with (
        patch.object(apps, 'get_available_app_by_id', return_value={**example_app, 'private': True}),
        patch.object(apps, 'update_app_visibility_in_db') as store,
        patch.object(apps, 'invalidate_approved_apps_cache'),
        patch.object(apps, 'invalidate_popular_apps_cache') as invalidate,
        patch.object(apps, 'delete_app_cache_by_id'),
    ):
        assert apps.change_app_visibility('fixture', False, 'owner') == {'status': 'ok'}

    store.assert_called_once_with('fixture', False)
    invalidate.assert_called_once_with()


@pytest.mark.parametrize('private', [False, True])
def test_showing_an_app_again_asks_for_its_subscriptions_back_after_the_change(example_app, private):
    app = {**example_app, 'private': not private, 'payment_product_id': 'product'}
    steps = []
    with (
        patch.object(apps, 'get_available_app_by_id', return_value=app),
        patch.object(apps, 'update_app_in_db', lambda fields: steps.append('changed')),
        patch.object(apps, 'update_app_visibility_in_db', lambda *args: steps.append('changed')),
        patch.object(apps, 'order_unpublished', lambda *args: steps.append('stop')),
        patch.object(apps, 'order_subscriptions_back', lambda *args: steps.append('back')),
        patch.object(apps, 'invalidate_approved_apps_cache'),
        patch.object(apps, 'invalidate_popular_apps_cache'),
        patch.object(apps, 'delete_app_cache_by_id'),
    ):
        apps.change_app_visibility('fixture', private, 'owner')

    assert steps == (['stop', 'changed'] if private else ['changed', 'back'])
