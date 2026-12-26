from typing import Optional

from pydantic import TypeAdapter

from routers.apps import UnapprovedPublicAppResponse
from routers.mcp import McpScreenActivitySummaryResponse
from routers.users import AIUserProfileResponse, AssistantSettingsResponse


def test_ai_profile_response_preserves_missing_profile_null():
    adapter = TypeAdapter(Optional[AIUserProfileResponse])

    assert adapter.validate_python(None) is None


def test_assistant_settings_response_keeps_forward_compatible_sections():
    response = AssistantSettingsResponse.model_validate(
        {
            'focus': {'enabled': True},
            'update_channel': 'beta',
            'future_section': {'enabled': False, 'threshold': 3},
        }
    )

    assert response.model_dump()['future_section'] == {'enabled': False, 'threshold': 3}


def test_unapproved_public_app_response_tolerates_legacy_partial_docs():
    response = UnapprovedPublicAppResponse.model_validate(
        {
            'id': 'legacy-app',
            'approved': False,
            'private': False,
            'unexpected_admin_note': 'needs cleanup',
        }
    )

    assert response.id == 'legacy-app'
    assert response.capabilities == []
    assert response.model_dump()['unexpected_admin_note'] == 'needs cleanup'


def test_mcp_screen_activity_summary_response_models_known_shape():
    response = McpScreenActivitySummaryResponse.model_validate(
        {
            'apps': {
                'Omi': {
                    'count': 2,
                    'first_seen': '2026-07-03T10:00:00Z',
                    'last_seen': '2026-07-03T10:05:00Z',
                    'window_titles': ['Main'],
                }
            },
            'total_screenshots': 2,
        }
    )

    assert response.apps['Omi'].count == 2
    assert response.apps['Omi'].window_titles == ['Main']
    assert response.total_screenshots == 2


def test_versioned_moderation_refuses_stale_submissions_before_side_effects(monkeypatch):
    from unittest.mock import Mock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from routers import apps

    app = FastAPI()
    app.add_api_route('/v1/apps/{app_id}/approve', apps.approve_app, methods=['PUT'])
    app.add_api_route('/v1/apps/{app_id}/reject', apps.reject_app, methods=['PUT'])
    app.add_api_route('/v1/apps/public/unapproved', apps.get_unapproved_public_apps, methods=['GET'])
    monkeypatch.setattr(apps, 'has_valid_admin_key', lambda key: key == 'fixture')
    review = Mock(return_value=None)
    monkeypatch.setattr(apps, 'apply_versioned_app_review', review)
    notify = Mock()
    monkeypatch.setattr(apps, 'send_notification', notify)
    cache = Mock()
    for attr in ('invalidate_approved_apps_cache', 'invalidate_popular_apps_cache', 'delete_app_cache_by_id'):
        monkeypatch.setattr(apps, attr, cache)
    version = '2026-12-15T00:00:00.000001Z'
    monkeypatch.setattr(
        apps,
        'get_unapproved_public_apps_db',
        lambda *, review_versions: (
            [{'id': 'app1', 'review_version': version, 'mcp_oauth_tokens': {'fixture': True}}]
            if review_versions
            else []
        ),
    )
    client = TestClient(app, headers={'secret-key': 'fixture'})
    response = client.get('/v1/apps/public/unapproved?review_versions=true')
    assert response.headers['x-omi-app-review-versioning'] == '1'
    assert response.json()[0]['review_version'] == version
    assert response.json()[0]['review_has_credentials'] is True
    assert 'mcp_oauth_tokens' not in response.json()[0]
    assert client.put('/v1/apps/app1/approve', params={'uid': 'owner'}).status_code == 422
    assert client.put('/v1/apps/app1/approve', params={'uid': 'owner', 'review_version': version}).status_code == 409
    review.assert_called_once_with('app1', 'owner', True, version)
    cache.assert_not_called()
    notify.assert_not_called()
    review.return_value = 'App'
    response = client.put(
        '/v1/apps/app1/reject', params={'uid': 'owner', 'review_version': version, 'reason': 'prompt'}
    )
    assert response.status_code == 200
    assert cache.call_count == 3
    assert 'replace the placeholder' in notify.call_args.args[2]
    assert 'resubmit' in notify.call_args.args[2]


def test_review_write_uses_firestore_version_precondition(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from google.api_core.datetime_helpers import DatetimeWithNanoseconds
    from google.api_core.exceptions import FailedPrecondition

    from database import apps

    client = Mock()
    ref = client.collection.return_value.document.return_value
    version = '2026-12-15T00:00:00.123456789Z'
    stamp = DatetimeWithNanoseconds.from_rfc3339(version)
    record = {'status': 'under-review', 'approved': False, 'private': False, 'uid': 'owner', 'name': 'App'}
    ref.get.return_value = SimpleNamespace(update_time=stamp, to_dict=lambda: record)
    monkeypatch.setattr(apps, 'get_firestore_client', lambda: client)

    assert apps.apply_versioned_app_review('app', 'other', True, version) is None
    assert apps.apply_versioned_app_review('app', 'owner', True, '2026-12-15T00:00:01Z') is None
    ref.update.assert_not_called()

    ref.update.side_effect = FailedPrecondition('concurrent edit')
    assert apps.apply_versioned_app_review('app', 'owner', True, version) is None
    assert client.write_option.call_args.kwargs['last_update_time'].rfc3339() == version
    ref.update.assert_called_once_with(
        {'approved': True, 'status': 'approved'}, option=client.write_option.return_value
    )
