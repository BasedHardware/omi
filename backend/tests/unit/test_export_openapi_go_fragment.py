"""The Go-owned app-client fragment: graduated routes only, one owner per operation."""

import json

import pytest
from fastapi import FastAPI

from scripts import export_openapi

DEPLOY = export_openapi.ROOT_DIR / 'backend-go' / 'deploy' / 'apid'


def _fragment():
    return json.loads(export_openapi.GO_APP_CLIENT_FRAGMENT_PATH.read_text(encoding='utf-8'))


def _graduated():
    waves = json.loads((DEPLOY / 'waves.json').read_text(encoding='utf-8'))
    routes = {(r['method'], r['pattern']) for w in waves['waves'] for r in w['routes'] if r.get('graduated')}
    canary = json.loads((DEPLOY / 'canary.json').read_text(encoding='utf-8'))
    if canary.get('graduated'):
        routes.add((canary['method'], canary['path']))
    return routes


def test_fragment_holds_only_graduated_operations():
    operations = {(method.upper(), path) for path, item in _fragment()['paths'].items() for method in item}
    assert operations
    assert operations <= _graduated()


def test_merge_publishes_the_fragment_operations_and_components():
    schema = {'paths': {}}
    export_openapi._merge_go_app_client_fragment(FastAPI(), schema)
    assert schema['paths'] == _fragment()['paths']
    assert schema['components'] == _fragment()['components']


def test_merge_refuses_an_operation_fastapi_still_serves():
    app = FastAPI()
    app.add_api_route('/v1/users/profile', lambda: None, methods=['GET'])
    with pytest.raises(export_openapi.OpenAPIContractError, match='served by FastAPI'):
        export_openapi._merge_go_app_client_fragment(app, {'paths': {}})


def test_merge_refuses_a_component_that_differs():
    schema = {'paths': {}, 'components': {'schemas': {'UserProfileResponse': {'type': 'string'}}}}
    with pytest.raises(export_openapi.OpenAPIContractError, match='UserProfileResponse differs'):
        export_openapi._merge_go_app_client_fragment(FastAPI(), schema)
