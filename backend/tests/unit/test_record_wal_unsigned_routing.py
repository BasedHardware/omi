"""Unsigned S1 is an isolated QA path. All other upload decisions stay on their original routes."""

from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from config.record_wal_packet_diff import packet_diff_mode, selected_s1_owner, selected_unsigned_owner
from tests.unit.test_record_wal_unsigned import (
    CID,
    FLAG,
    JOB,
    ORIGIN,
    QA_KEY,
    ROW_PATH,
    SIGNED_KEY,
    UID,
    archived,
    cases,
    claim,
    client,
    conflict,
    evidence,
    manifest,
    old,
    old_clock,
    rollover,
    sealed,
    selected,
    store,
    world,
)  # noqa: F401
from utils.batch_pipeline import live_upload as live


@pytest.mark.parametrize('receipt', [False, True])
@pytest.mark.parametrize('case', ['no_source', 'retry_header', 'invalid_manifest', 'plain'])
def test_headerless_answer_unchanged_inside_enforce(selected, monkeypatch, receipt, case):
    old = selected
    headers = {}
    if case == 'no_source':
        obj = json.loads(manifest(old).data)
        for frame in obj['frames']:
            del frame['source']
        store(old, obj)
    elif case == 'retry_header':
        headers['X-Omi-Wal-Retry'] = '1'
    elif case == 'invalid_manifest':
        headers['X-Omi-Sync-Capture-Manifest'] = 'expired'
    before = deepcopy(old.rows)
    answers = []
    for key in ('', QA_KEY):
        monkeypatch.setenv(FLAG, key)
        counts = cases.outcomes()
        response = old.unsigned(receipt=receipt, headers=headers)
        if receipt and case == 'no_source':
            # Without source ordinals sparse expansion already requires full-wire retry.
            assert response.status_code == 409 and response.headers['X-Omi-Shared-Receipt'] == 'miss'
            assert cases.outcomes() == counts
        else:
            assert response.status_code == 202 and response.json()['job_id'] == JOB
            assert cases.outcomes() - counts == {('receipt' if receipt else 'sync', 'replayed'): 1}
        answers.append(response.json())
    assert answers[0] == answers[1]
    assert old.rows == before


@pytest.mark.parametrize('receipt', [False, True])
@pytest.mark.parametrize(
    'issue', ['plain', 'device', 'source', 'custom', 'deleted', 'binding', 'target', 'read', 'byok']
)
@pytest.mark.parametrize('session', [ORIGIN, cases.LATEST])
def test_discovery_off_never_adds_reads_or_replaces_answer(old, monkeypatch, receipt, issue, session):
    if issue == 'device':
        old.rows[ROW_PATH]['client_device_id'] = 'ios_other'
    elif issue == 'source':
        old.rows[ROW_PATH]['source'] = 'phone'
    elif issue == 'custom':
        old.rows[ROW_PATH]['uses_custom_stt'] = True
    elif issue == 'deleted':
        old.rows[ROW_PATH]['deleted'] = True
    elif issue == 'byok':
        monkeypatch.setattr(cases.router, 'has_byok_keys', lambda: True)
    blocked = Mock(side_effect=AssertionError('unexpected discovery'))
    if issue == 'binding':
        monkeypatch.setattr(live.recording_sessions, 'get_recording_session', blocked)
    elif issue == 'target':
        monkeypatch.setattr(live, 'resolve_target', blocked)
    elif issue == 'read':
        monkeypatch.setattr(live, 'record_identity', blocked)
    before = deepcopy(old.rows)
    answers = []
    for key in ('', QA_KEY):
        monkeypatch.setenv(FLAG, key)
        counts = cases.outcomes()
        response = old.unsigned(
            s1=True, receipt=receipt, params=dict(conversation_id=CID, recording_session_id=session)
        )
        answers.append((response.status_code, response.json()))
        assert cases.outcomes() == counts
    assert answers[0] == answers[1]
    assert old.rows == before
    blocked.assert_not_called()
    old.load.assert_not_called()
    assert old.snapshots == 0


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('signed,unsigned', [(True, True), (False, True), (True, False), (False, False)])
def test_one_owner_neither_key_grants_the_other_path(selected, monkeypatch, route, signed, unsigned):
    old = selected
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '1')
    other = cases.privacy_owner_key('other')
    monkeypatch.setenv(SIGNED_KEY, QA_KEY if signed else other)
    monkeypatch.setenv(FLAG, QA_KEY if unsigned else other)
    assert selected_unsigned_owner(UID) == unsigned and selected_s1_owner(UID) == signed
    assert selected_unsigned_owner('other') != unsigned and selected_s1_owner('other') != signed
    assert packet_diff_mode(UID) == 'off'
    first = old.unsigned(s1=True, receipt=route == 'receipt')
    assert first.status_code == (202 if unsigned else 409)
    second = old.post(headers=evidence(claim(old.name)), route=route)
    assert second.status_code == (202 if signed else 409)
    conflict(old.unsigned(receipt=route == 'receipt'))
    conflict(old.post(route=route))
    assert packet_diff_mode(UID) == 'off'
    assert old.load.call_count == int(signed) + int(unsigned)


@pytest.mark.parametrize('reason', ['coverage', 'recovered', 'mixed', 'position', 'recent'])
def test_recovery_and_incomplete_evidence_are_never_admitted(selected, monkeypatch, reason):
    old = selected
    headers = {}
    params = {}
    if reason == 'coverage':
        monkeypatch.setattr(cases.router, 'coverage_recovery_enabled', lambda _: True)
    elif reason == 'position':
        headers = evidence(claim(old.name, position=dict(kind='live')))
    elif reason == 'recent':
        params = dict(conversation_id=CID, recording_session_id=ORIGIN, audio_end_seconds=cases.time() + 3600)
    else:
        headers['X-Omi-Upload-Journal-Recovery'] = reason
    conflict(old.unsigned(s1=True, headers=headers, params=params))
    old.load.assert_not_called()
    old.skip.assert_not_called()
