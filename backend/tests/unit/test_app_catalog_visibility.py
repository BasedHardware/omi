"""Exercise the app catalog's policy for public reviews and owner visibility updates."""

from unittest.mock import patch

import pytest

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


def test_visibility_update_invalidates_popular_catalog_for_an_ordinary_app():
    app = {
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
    with (
        patch.object(apps, 'get_available_app_by_id', return_value=app),
        patch.object(apps, 'update_app_visibility_in_db') as store,
        patch.object(apps, 'invalidate_approved_apps_cache'),
        patch.object(apps, 'invalidate_popular_apps_cache') as invalidate,
        patch.object(apps, 'delete_app_cache_by_id'),
    ):
        assert apps.change_app_visibility('fixture', True, 'owner') == {'status': 'ok'}

    store.assert_called_once_with('fixture', True)
    invalidate.assert_called_once_with()
