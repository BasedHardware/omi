"""PL-1002: Python and Go agree on the runtime Firestore database binding."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from database import _client

_CASES = json.loads((Path(__file__).resolve().parents[1] / 'fixtures/firestore_database_binding.json').read_text())


@pytest.mark.parametrize('case', _CASES, ids=lambda case: case['name'])
def test_pl1002_firestore_binding(case, monkeypatch):
    for key in (
        'FIRESTORE_DATABASE_ID',
        'FIRESTORE_EMULATOR_HOST',
        'FIREBASE_PROJECT_ID',
        'OMI_DEPLOYMENT',
        _client.DATA_PLANE_DATABASE_ENV,
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', case['project'])
    if case['input'] is not None:
        monkeypatch.setenv('FIRESTORE_DATABASE_ID', case['input'])
    if 'emulator' in case:
        monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', case['emulator'])

    monkeypatch.setattr(_client, '_firestore_client', None)
    monkeypatch.setattr(_client, 'customer_data_service_account', Mock(return_value=None))
    monkeypatch.setattr(_client, 'prepare_google_credentials', Mock())
    constructor = Mock()
    monkeypatch.setattr(_client.firestore, 'Client', constructor)

    if case.get('refused'):
        with pytest.raises(RuntimeError, match='FIRESTORE_DATABASE_ID'):
            _client.get_firestore_client()
        constructor.assert_not_called()
        return

    assert _client.get_firestore_client() is constructor.return_value
    kwargs = {'project': case['project']}
    if case['expected']:
        kwargs['database'] = case['expected']
    constructor.assert_called_once_with(**kwargs)
