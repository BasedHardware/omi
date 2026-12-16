"""Exercise the app catalog's policy for public reviews and owner visibility updates."""

from unittest.mock import patch

import pytest
from fastapi import HTTPException

from routers import apps


@pytest.mark.parametrize('app_record', [None, {'id': 'fixture', 'private': True}])
def test_public_reviews_require_a_public_app(app_record):
    with (
        patch.object(apps, 'get_app_by_id_db', return_value=app_record),
        patch.object(apps, 'get_app_reviews') as read,
    ):
        assert apps.app_reviews('fixture') == []

    read.assert_not_called()


def test_public_app_reviews_remain_available():
    review = {'review': 'Example review'}
    with (
        patch.object(apps, 'get_app_by_id_db', return_value={'id': 'fixture', 'private': False}),
        patch.object(apps, 'get_app_reviews', return_value={'author': review, 'rating_only': {'review': ''}}),
    ):
        assert apps.app_reviews('fixture') == [review]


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
