import json
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
SPEC_PATH = ROOT_DIR / 'docs' / 'api-reference' / 'app-client-openapi.json'


def test_app_client_openapi_assistant_settings_response_exposes_known_fields_and_allows_future_sections():
    spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
    schema = spec['components']['schemas']['AssistantSettingsResponse']

    assert schema['title'] == 'AssistantSettingsResponse'
    assert schema.get('additionalProperties') is True
    assert {'shared', 'focus', 'task', 'advice', 'memory', 'floating_bar', 'update_channel'} <= set(
        schema['properties']
    )
