from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

from scripts import inventory_app_client_schemas

ROOT_DIR = Path(__file__).resolve().parents[3]
SPEC_PATH = ROOT_DIR / 'docs' / 'api-reference' / 'app-client-openapi.json'


def test_repo_relative_path_uses_forward_slashes_on_windows(monkeypatch):
    windows_root = PureWindowsPath('C:/repo')
    monkeypatch.setattr(inventory_app_client_schemas, 'ROOT_DIR', windows_root)

    assert inventory_app_client_schemas.repo_relative_path(windows_root / 'app/lib/model.dart') == 'app/lib/model.dart'


@pytest.fixture(scope='module')
def repository_report():
    # The immutable checkout scan is shared setup; each test keeps its own
    # contract assertions over the complete real inventory.
    return inventory_app_client_schemas.build_report(SPEC_PATH)


def test_inventory_separates_generated_backed_adapters_from_raw_manual_dtos(repository_report):
    report = repository_report

    generated_backed_paths = {item['path'] for item in report['generated_backed_adapter_files']}
    remaining_manual_paths = {item['path'] for item in report['remaining_manual_dart_json_schema_files']}
    local_non_rest_paths = {item['path'] for item in report['local_non_rest_schema_files']}
    unmodeled_operations = {
        (item['method'], item['path'], item['operation_id']) for item in report['app_used_unmodeled_success_responses']
    }
    all_unmodeled_operations = {
        (item['method'], item['path'], item['operation_id']) for item in report['unmodeled_success_responses']
    }

    assert 'app/lib/backend/schema/conversation.dart' in generated_backed_paths
    # action_item.dart was fully migrated to typedefs (no fromJson/toJson), so it's
    # correctly absent from manual_files entirely — neither generated_backed nor remaining.
    assert 'app/lib/backend/schema/dream_report.dart' in generated_backed_paths
    assert 'app/lib/backend/schema/dream_report.dart' not in remaining_manual_paths
    assert 'app/lib/backend/schema/folder.dart' in generated_backed_paths
    assert 'app/lib/backend/schema/dream_report.dart' in generated_backed_paths
    assert 'app/lib/backend/http/api/apps.dart' in generated_backed_paths
    assert 'app/lib/backend/http/api/users.dart' in generated_backed_paths
    assert 'app/lib/backend/schema/action_item.dart' not in remaining_manual_paths
    assert 'app/lib/backend/schema/folder.dart' not in remaining_manual_paths
    assert 'app/lib/backend/schema/bt_device/bt_device.dart' in local_non_rest_paths
    assert 'app/lib/backend/schema/audio_custody_event.dart' in local_non_rest_paths
    assert 'app/lib/backend/schema/capture_committed_event.dart' in local_non_rest_paths
    assert (
        'POST',
        '/v1/conversations/search',
        'search_conversations_endpoint_v1_conversations_search_post',
    ) not in unmodeled_operations
    assert ('GET', '/v1/app-categories', 'get_app_categories_v1_app_categories_get') not in unmodeled_operations
    assert ('POST', '/v1/app/generate', 'generate_app_endpoint_v1_app_generate_post') not in unmodeled_operations
    assert ('GET', '/v2/apps', 'get_apps_v2_v2_apps_get') not in unmodeled_operations
    assert (
        'GET',
        '/v1/apps/{app_id}/reviews',
        'app_reviews_v1_apps__app_id__reviews_get',
    ) not in all_unmodeled_operations
    assert ('GET', '/v2/apps/search', 'search_apps_v2_apps_search_get') not in unmodeled_operations
    assert (
        'DELETE',
        '/v1/import/limitless/conversations',
        'delete_limitless_conversations_v1_import_limitless_conversations_delete',
    ) not in unmodeled_operations
    assert (
        'PUT',
        '/v1/integrations/apple-health/sync',
        'sync_apple_health_data_v1_integrations_apple_health_sync_put',
    ) not in unmodeled_operations
    assert (
        'DELETE',
        '/v1/knowledge-graph',
        'delete_knowledge_graph_v1_knowledge_graph_delete',
    ) not in unmodeled_operations
    assert ('POST', '/v1/users/fcm-token', 'save_token_v1_users_fcm_token_post') not in unmodeled_operations
    assert ('GET', '/v1/fair-use/status', 'get_my_fair_use_status_v1_fair_use_status_get') not in unmodeled_operations
    assert (
        'GET',
        '/v1/users/daily-summaries',
        'get_daily_summaries_v1_users_daily_summaries_get',
    ) not in unmodeled_operations
    assert (
        'DELETE',
        '/v1/users/delete-account',
        'delete_account_v1_users_delete_account_delete',
    ) not in unmodeled_operations
    assert (
        'GET',
        '/v1/users/developer/webhooks/status',
        'get_user_webhooks_status_v1_users_developer_webhooks_status_get',
    ) not in unmodeled_operations
    assert (
        'GET',
        '/v1/users/migration/requests',
        'get_migration_requests_v1_users_migration_requests_get',
    ) not in unmodeled_operations
    assert (
        'POST',
        '/v1/users/migration/batch-requests',
        'handle_batch_migration_requests_v1_users_migration_batch_requests_post',
    ) not in unmodeled_operations
    assert (
        'POST',
        '/v1/users/migration/requests',
        'handle_migration_requests_v1_users_migration_requests_post',
    ) not in unmodeled_operations
    assert (
        'POST',
        '/v1/users/migration/requests/data-protection-level/finalize',
        'finalize_migration_request_v1_users_migration_requests_data_protection_level_finalize_post',
    ) not in unmodeled_operations
    assert (
        'PUT',
        '/v1/users/preferences/app',
        'set_preferred_app_for_user_v1_users_preferences_app_put',
    ) not in unmodeled_operations
    assert ('GET', '/v1/users/profile', 'get_user_profile_endpoint_v1_users_profile_get') not in unmodeled_operations
    assert ('GET', '/v2/firmware/latest', 'get_latest_version_v2_firmware_latest_get') not in unmodeled_operations
    assert ('GET', '/v2/firmware/stable', 'get_stable_version_v2_firmware_stable_get') not in unmodeled_operations
    assert ('GET', '/v3/speech-profile', 'has_speech_profile_v3_speech_profile_get') not in unmodeled_operations
    assert (
        'DELETE',
        '/v3/speech-profile/expand',
        'delete_extra_speech_profile_sample_v3_speech_profile_expand_delete',
    ) not in unmodeled_operations
    assert (
        'GET',
        '/v3/speech-profile/expand',
        'get_extra_speech_profile_samples_v3_speech_profile_expand_get',
    ) not in unmodeled_operations
    assert ('POST', '/v3/upload-audio', 'upload_profile_v3_upload_audio_post') not in unmodeled_operations
    assert ('GET', '/v4/speech-profile', 'get_speech_profile_v4_speech_profile_get') not in unmodeled_operations
    assert (
        'GET',
        '/v1/users/store-recording-permission',
        'get_store_recording_permission_v1_users_store_recording_permission_get',
    ) not in unmodeled_operations
    assert ('GET', '/v1/users/language', 'get_user_language_v1_users_language_get') not in unmodeled_operations
    assert ('GET', '/v1/users/export', 'export_all_user_data_v1_users_export_get') not in unmodeled_operations
    spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
    export_properties = spec['components']['schemas']['UserDataExportResponse']['properties']
    assert {
        'profile',
        'conversations',
        'conversation_photo_manifest',
        'frame_requests',
        'frame_vision_receipts',
        'conversation_keyframe_jobs',
        'memories',
        'memory_review_data',
        'memory_ledger_data',
        'jit_data',
        'people',
        'action_items',
        'task_data',
        'chat_messages',
    } <= set(export_properties)
    assert ('POST', '/v2/sync-local-files', 'sync_local_files_v2_v2_sync_local_files_post') not in unmodeled_operations
    assert (
        'POST',
        '/v2/messages/{message_id}/report',
        'report_message_v2_messages__message_id__report_post',
    ) not in unmodeled_operations
    assert ('POST', '/v2/tts/synthesize', 'tts_synthesize_v2_tts_synthesize_post') not in unmodeled_operations
    assert (
        'POST',
        '/v2/voice-message/transcribe',
        'transcribe_voice_message_v2_voice_message_transcribe_post',
    ) not in unmodeled_operations
    assert (
        'POST',
        '/v2/voice-messages',
        'create_voice_message_stream_v2_voice_messages_post',
    ) not in unmodeled_operations
    assert report['unmodeled_success_response_count'] == 0
    assert report['app_used_unmodeled_success_response_count'] == 0
    assert report['remaining_manual_dart_json_schema_file_count'] == 0
    assert report['unmodeled_success_response_count'] == len(report['unmodeled_success_responses'])
    assert report['app_used_unmodeled_success_response_count'] == len(report['app_used_unmodeled_success_responses'])
    assert report['app_operation_manifest_count'] == len(report['app_operation_manifest'])
    message_routes = {
        (item['path'], item['http_method'], item['normalized_route']): item for item in report['app_operation_manifest']
    }
    message_report_route = message_routes[
        ('app/lib/backend/http/api/messages.dart', 'POST', '/v2/messages/{param}/report')
    ]
    assert any(
        operation['operation_id'] == 'report_message_v2_messages__message_id__report_post'
        and operation['response_schema'] == 'MessageReportResponse'
        for operation in message_report_route['operations']
    )
    assert message_report_route['http_method'] == 'POST'
    assert message_report_route['function_name'] == 'reportMessageServer'
    assert message_report_route['raw_decode_scope'] == 'enclosing_function_and_called_helpers'
    assert message_report_route['raw_decode_site_count'] == 0
    assert message_report_route['raw_response_decode_site_count'] == 0
    message_send_route = message_routes[('app/lib/backend/http/api/messages.dart', 'POST', '/v2/messages')]
    assert message_send_route['http_method'] == 'POST'
    assert message_send_route['function_name'] == 'sendMessageStreamServer'
    assert any(item['function_name'] == 'parseMessageChunk' for item in message_send_route['called_function_ranges'])
    assert message_send_route['raw_decode_site_count'] == 0
    assert message_send_route['generated_backed_decode_site_count'] > 0
    memory_revert_route = message_routes[
        ('app/lib/backend/http/api/memories.dart', 'POST', '/v3/memories/{param}/revert')
    ]
    assert memory_revert_route['function_name'] == 'revertMemoryServer'
    assert memory_revert_route['operations'] == [
        {
            'method': 'POST',
            'normalized_path': '/v3/memories/{param}/revert',
            'operation_id': 'revert_memory_v3_memories__memory_id__revert_post',
            'path': '/v3/memories/{memory_id}/revert',
            'request_schema': 'MemoryRevertRequest',
            'response_schema': 'MemoryEditResponse',
            'unmodeled_success_response': False,
        }
    ]
    assert memory_revert_route['raw_response_decode_site_count'] == 0
    assert report['manual_dart_json_schema_file_count'] == (
        report['generated_backed_adapter_file_count'] + report['remaining_manual_dart_json_schema_file_count']
    )
    assert report['raw_dart_decode_site_count'] > 0

    assert any(
        item['path'] == 'app/lib/backend/schema/app.dart'
        and item['kind'] == 'field_access'
        and 'updated_at' in item['snippet']
        for item in report['raw_dart_decode_sites']
    )
    assert any(
        item['path'] == 'app/lib/backend/schema/conversation.dart'
        and item['kind'] == 'fromJson'
        and 'ConversationExternalData.fromJson' in item['snippet']
        for item in report['raw_dart_decode_sites']
    )
    assert any(
        item['path'] == 'app/lib/backend/http/api/apps.dart' and item['kind'] in {'jsonDecode', 'field_access', 'cast'}
        for item in report['raw_dart_decode_sites']
    )


@pytest.fixture(scope='module')
def app_routes():
    # One scan of the Flutter API sources, shared by the route tests below as setup.
    return tuple(inventory_app_client_schemas.scan_app_routes())


def test_inventory_normalizes_interpolated_dart_route_segments(app_routes):
    routes = app_routes
    routes_by_file = {}
    for route in routes:
        routes_by_file.setdefault(route.path.name, set()).add(route.normalized_route)

    assert '/v2/messages/{param}/report' in routes_by_file['messages.dart']
    assert '/v1/apps/{param}' in routes_by_file['apps.dart']
    assert '/v1/conversations/{param}/reprocess' in routes_by_file['conversations.dart']


def test_inventory_scopes_record_return_type_route_functions(app_routes):
    routes = app_routes
    route = next(
        item
        for item in routes
        if item.path.name == 'apps.dart'
        and item.normalized_route == '/v2/apps/capability/{param}/grouped'
        and item.http_method == 'GET'
    )

    assert route.function_name == 'retrieveCapabilityAppsGroupedByCategory'
    assert route.function_start_line is not None
    assert route.function_end_line is not None


def test_inventory_ignores_static_base_url_field_routes(app_routes):
    routes = [
        route
        for route in app_routes
        if route.path.name == 'knowledge_graph_api.dart' and route.normalized_route == '/v1/knowledge-graph'
    ]

    assert routes
    assert all(route.function_name is not None for route in routes)


def test_inventory_route_parser_handles_comments_queries_and_nested_interpolation():
    source = """
// '${Env.apiBaseUrl}v1/commented'
/* '${Env.apiBaseUrl}v1/block-commented' */
final app = '${Env.apiBaseUrl}v1/apps/${appData['id']}?tab=$tab';
final reprocess = '${Env.apiBaseUrl}v1/conversations/$conversationId/reprocess${appId != null ? '?app_id=$appId' : ''}';
final onlyBase = _baseUrl;
"""
    masked = inventory_app_client_schemas._mask_dart_comments(source)

    assert inventory_app_client_schemas._scan_marker_routes(
        masked,
        'Env.apiBaseUrl',
        must_start_with='v',
    ) == [
        "v1/apps/${appData['id']}?tab=$tab",
        "v1/conversations/$conversationId/reprocess${appId != null ? '?app_id=$appId' : ''}",
    ]
    assert inventory_app_client_schemas._scan_marker_routes(masked, '_baseUrl', must_start_with='/') == []
    assert inventory_app_client_schemas.normalize_app_route("v1/apps/${appData['id']}?tab=$tab") == '/v1/apps/{param}'
    assert (
        inventory_app_client_schemas.normalize_app_route(
            "v1/conversations/$conversationId/reprocess${appId != null ? '?app_id=$appId' : ''}"
        )
        == '/v1/conversations/{param}/reprocess'
    )


def test_inventory_classifies_bounded_error_discriminator_as_non_rest_decode(tmp_path, monkeypatch):
    api_dir = tmp_path / 'api'
    schema_dir = tmp_path / 'schema'
    api_dir.mkdir()
    schema_dir.mkdir()
    (api_dir / 'conversations.dart').write_text(
        """
bool isSyncRecoveryWindowExceededResponse(Response response) {
  final body = jsonDecode(response.body);
  return body is Map && body['code'] == 'backfill_lookback_exceeded';
}
""",
        encoding='utf-8',
    )

    monkeypatch.setattr(inventory_app_client_schemas, 'APP_API_DIR', api_dir)
    monkeypatch.setattr(inventory_app_client_schemas, 'APP_SCHEMA_DIR', schema_dir)
    monkeypatch.setattr(inventory_app_client_schemas, 'MODEL_REST_DTO_FILES', ())
    monkeypatch.setattr(inventory_app_client_schemas, 'LOCAL_NON_REST_SCHEMA_FILES', frozenset())
    monkeypatch.setattr(
        inventory_app_client_schemas,
        'NON_REST_RESPONSE_DECODER_FUNCTIONS',
        frozenset({(api_dir / 'conversations.dart', 'isSyncRecoveryWindowExceededResponse')}),
    )

    sites = inventory_app_client_schemas.scan_dart_decode_sites()

    assert [(site.kind, site.context) for site in sites] == [
        ('jsonDecode', 'error_discriminator'),
        ('field_access', 'error_discriminator'),
    ]


def test_sync_error_reason_classification_is_exact_to_helper_and_file(tmp_path, monkeypatch):
    api_dir = tmp_path / 'api'
    schema_dir = tmp_path / 'schema'
    api_dir.mkdir()
    schema_dir.mkdir()
    (api_dir / 'conversations.dart').write_text(
        """
String? syncUploadErrorReason(Response response) {
  final decoded = jsonDecode(response.body);
  final value = decoded['detail'];
  if (value is String) return value.length > 200 ? value.substring(0, 200) : value;
  return null;
}
bool isRetryableConversationProcessingResponse(Response response) {
  final decoded = jsonDecode(response.body);
  final detail = decoded['detail'];
  return detail is Map && detail['code'] == 'conversation_processing_retryable';
}
dynamic decodeOrdinaryResponse(Response response) {
  return jsonDecode(response.body);
}
""",
        encoding='utf-8',
    )
    (api_dir / 'other.dart').write_text(
        """
dynamic syncUploadErrorReason(Response response) {
  return jsonDecode(response.body);
}
""",
        encoding='utf-8',
    )
    # Translate the real production registrations into the fixture directory;
    # do not inject a test-only exemption that would pass without the fix.
    registered = frozenset(
        (api_dir / path.name, function)
        for path, function in inventory_app_client_schemas.NON_REST_RESPONSE_DECODER_FUNCTIONS
    )
    monkeypatch.setattr(inventory_app_client_schemas, 'APP_API_DIR', api_dir)
    monkeypatch.setattr(inventory_app_client_schemas, 'APP_SCHEMA_DIR', schema_dir)
    monkeypatch.setattr(inventory_app_client_schemas, 'MODEL_REST_DTO_FILES', ())
    monkeypatch.setattr(inventory_app_client_schemas, 'LOCAL_NON_REST_SCHEMA_FILES', frozenset())
    monkeypatch.setattr(inventory_app_client_schemas, 'NON_REST_RESPONSE_DECODER_FUNCTIONS', registered)

    sites = inventory_app_client_schemas.scan_dart_decode_sites()

    assert [(site.path.name, site.kind, site.context) for site in sites] == [
        ('conversations.dart', 'jsonDecode', 'error_discriminator'),
        ('conversations.dart', 'field_access', 'error_discriminator'),
        ('conversations.dart', 'jsonDecode', 'error_discriminator'),
        ('conversations.dart', 'field_access', 'error_discriminator'),
        ('conversations.dart', 'field_access', 'error_discriminator'),
        ('conversations.dart', 'jsonDecode', 'response_decode'),
        ('other.dart', 'jsonDecode', 'response_decode'),
    ]


def test_inventory_strict_raw_decode_site_gate_fails_with_actionable_sites():
    result = subprocess.run(
        [
            sys.executable,
            'scripts/inventory_app_client_schemas.py',
            '--fail-on-raw-dart-decode-sites',
        ],
        cwd=ROOT_DIR / 'backend',
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert 'Raw Dart decode sites:' in result.stdout
    assert re.search(r'app/lib/backend/schema/app\.dart:\d+ \(field_access\)', result.stdout)


def test_inventory_openapi_route_response_decode_migration_complete(repository_report):
    report = repository_report
    response_violations = [item for item in report['app_operation_manifest'] if item['raw_response_decode_site_count']]
    assert not response_violations
    voice_operation = next(
        item for item in report['app_operation_manifest'] if item['function_name'] == 'sendVoiceMessageStreamServer'
    )

    assert voice_operation['raw_response_decode_site_count'] == 0
    assert voice_operation['stream_protocol_decode_site_count'] == 10
    assert {site['context'] for site in voice_operation['stream_protocol_decode_sites']} == {'stream_protocol'}


def test_sync_upload_422_schema_preserves_fastapi_validation_and_terminal_recovery_shapes():
    specification = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
    schema = specification['paths']['/v2/sync-local-files']['post']['responses']['422']['content']['application/json'][
        'schema'
    ]
    refs = {item['$ref'] for item in schema['anyOf']}
    assert refs == {
        '#/components/schemas/SyncRecoveryWindowExceededResponse',
        '#/components/schemas/SyncRequestValidationErrorResponse',
    }


def test_inventory_route_raw_decode_gate_checks_total_decode_sites_for_targeted_routes():
    clean_result = subprocess.run(
        [
            sys.executable,
            'scripts/inventory_app_client_schemas.py',
            '--fail-on-raw-json-decode-for-openapi-routes',
            '--operation-id',
            'update_transcription_preferences_endpoint_v1_users_transcription_preferences_patch',
        ],
        cwd=ROOT_DIR / 'backend',
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    assert clean_result.returncode == 0

    dirty_result = subprocess.run(
        [
            sys.executable,
            'scripts/inventory_app_client_schemas.py',
            '--fail-on-raw-json-decode-for-openapi-routes',
            '--operation-id',
            'suggest_goal_v1_goals_suggest_get',
        ],
        cwd=ROOT_DIR / 'backend',
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    assert dirty_result.returncode == 1
    assert 'suggestGoal' in dirty_result.stdout


def test_inventory_route_raw_decode_gate_can_target_operation_ids():
    clean_result = subprocess.run(
        [
            sys.executable,
            'scripts/inventory_app_client_schemas.py',
            '--fail-on-raw-json-decode-for-openapi-routes',
            '--operation-id',
            'send_message_v2_messages_post',
        ],
        cwd=ROOT_DIR / 'backend',
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    formerly_dirty_result = subprocess.run(
        [
            sys.executable,
            'scripts/inventory_app_client_schemas.py',
            '--fail-on-raw-json-decode-for-openapi-routes',
            '--operation-id',
            'get_user_enabled_apps_v1_apps_enabled_get',
        ],
        cwd=ROOT_DIR / 'backend',
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )

    assert clean_result.returncode == 0
    assert formerly_dirty_result.returncode == 0
    assert 'getApps' not in clean_result.stdout
    assert 'OpenAPI route functions with raw Dart decode sites:' not in formerly_dirty_result.stdout


def test_display_adapter_requires_generated_values_at_every_rest_consumer(tmp_path, monkeypatch):
    schema_dir, api_dir = tmp_path / 'schema', tmp_path / 'api'
    schema_dir.mkdir()
    api_dir.mkdir()
    model = schema_dir / 'report.dart'
    model.write_text('class Report { static Report fromJson(Map json) => Report(); }', encoding='utf-8')
    monkeypatch.setattr(inventory_app_client_schemas, 'APP_SCHEMA_DIR', schema_dir)
    monkeypatch.setattr(inventory_app_client_schemas, 'APP_API_DIR', api_dir)
    consumer = api_dir / 'reports.dart'
    prefix = "import 'package:omi/backend/schema/report.dart';\n"
    consumer.write_text(
        prefix + 'Report read(body) => Report.fromJson(wire.GeneratedReport.fromJson(body).toJson());', encoding='utf-8'
    )
    assert inventory_app_client_schemas.scan_dart_schema_file(model).generated_backed
    consumer.write_text(
        prefix + 'Report read(body) { final decoded = wire.GeneratedReport.fromJson(body).toJson(); '
        'return Report.fromJson(decoded); }',
        encoding='utf-8',
    )
    assert inventory_app_client_schemas.scan_dart_schema_file(model).generated_backed
    raw = api_dir / 'raw.dart'
    raw.write_text(prefix + 'Report read(body) => Report.fromJson(jsonDecode(body));', encoding='utf-8')
    assert not inventory_app_client_schemas.scan_dart_schema_file(model).generated_backed
    raw.unlink()
    consumer.write_text(
        prefix + 'Report read(body) { final decoded = wire.GeneratedReport.fromJson(body).toJson(); '
        'decoded = jsonDecode(body); return Report.fromJson(decoded); }',
        encoding='utf-8',
    )
    assert not inventory_app_client_schemas.scan_dart_schema_file(model).generated_backed
    consumer.write_text(
        prefix + 'void earlier(body) { final decoded = wire.GeneratedReport.fromJson(body).toJson(); } '
        'Report read(decoded) => Report.fromJson(decoded);',
        encoding='utf-8',
    )
    assert not inventory_app_client_schemas.scan_dart_schema_file(model).generated_backed


def test_route_scope_counts_only_unqualified_helper_calls():
    """A qualified `Type.fromJson(...)` invokes that type's method, not a
    same-file function that happens to share the name. Treating it as a helper
    dragged an unrelated decoder's raw field reads into every route in the file
    (SCA-6157 C: CloudHeldProcessReleased.fromJson leaked into users.dart
    routes), which reddened main's targeted route gate."""
    source = '''
class WireBacked {
  static WireBacked fromJson(Map<String, dynamic> json) {
    return WireBacked();
  }
}

Future<bool> qualifiedRoute() async {
  final data = WireBacked.fromJson(jsonDecode(response.body));
  return data.status == 'ok';
}

Future<bool> wrappedQualifiedRoute() async {
  final data = WireBacked
      .fromJson(jsonDecode(response.body));
  return data.status == 'ok';
}

Future<bool> unqualifiedRoute() async {
  return fromJson(jsonDecode(response.body));
}
'''
    functions = inventory_app_client_schemas._function_ranges(source)
    by_name = {function.name: function for function in functions}
    for route in ('qualifiedRoute', 'wrappedQualifiedRoute'):
        called = inventory_app_client_schemas._called_function_ranges(by_name[route], functions)
        assert called == (), route
    called = inventory_app_client_schemas._called_function_ranges(by_name['unqualifiedRoute'], functions)
    assert any(name == 'fromJson' for name, _, _ in called)


def test_wire_backed_names_include_model_rest_dto_adapters(tmp_path):
    """Model-owned REST DTO adapters (subscription.dart, announcement.dart,
    user_usage.dart) delegate to wire.Generated*, so a route decoding through
    their fromJson is generated-backed."""
    model = tmp_path / 'subscription.dart'
    model.write_text(
        'factory UserSubscriptionResponse.fromGenerated(wire.GeneratedUserSubscriptionResponse generated) '
        '=> UserSubscriptionResponse();\n',
        encoding='utf-8',
    )
    assert 'UserSubscriptionResponse' in inventory_app_client_schemas._collect_wire_backed_type_names([model])
    assert 'UserSubscriptionResponse' in inventory_app_client_schemas._WIRE_BACKED_NAMES


def test_model_rest_dto_adapters_hand_read_only_declared_wire_gaps():
    """A model-owned REST DTO adapter counts as generated-backed, so a route
    decoding through it leaves the route-level raw-decode signal. Pin the fields
    the generated wire does not carry yet: adding another hand-read response
    field must fail here instead of silently widening the adapter. #27005 lands
    `cloud_held_audio` in the wire; drop this pin when the adapter reads it from
    the generated DTO."""
    text = (ROOT_DIR / 'app' / 'lib' / 'models' / 'subscription.dart').read_text(encoding='utf-8')
    start = text.index('factory UserSubscriptionResponse.fromJson')
    end = text.index('factory UserSubscriptionResponse.fromGenerated')
    hand_read_fields = set(re.findall(r"json\['([a-z_]+)'\]", text[start:end]))
    assert hand_read_fields == {'cloud_held_audio'}
