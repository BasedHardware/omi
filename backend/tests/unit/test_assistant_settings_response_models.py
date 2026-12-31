import json

from scripts.export_openapi import DEFAULT_APP_CLIENT_SPEC_PATH, GO_APP_CLIENT_FRAGMENT_PATH


def test_app_client_openapi_assistant_settings_response_exposes_known_fields_and_allows_future_sections():
    spec = json.loads(DEFAULT_APP_CLIENT_SPEC_PATH.read_text(encoding='utf-8'))
    schema = spec['components']['schemas']['AssistantSettingsResponse']

    fragment = json.loads(GO_APP_CLIENT_FRAGMENT_PATH.read_text(encoding='utf-8'))
    assert fragment['components']['schemas']['AssistantSettingsResponse'] == schema
    assert schema['title'] == 'AssistantSettingsResponse'
    assert schema.get('additionalProperties') is True
    assert {'shared', 'focus', 'task', 'advice', 'memory', 'floating_bar', 'update_channel'} <= set(
        schema['properties']
    )
