"""The fixed incident set only permits a separate verified original, never new replay authority."""

from copy import deepcopy
import hashlib
from unittest.mock import Mock

import pytest

from config import record_wal_packet_diff as config
from tests.unit.test_record_wal_old_original import (
    FLAG,
    KEY,
    OLD_KEY,
    SIGNED_KEY,
    UID,
    OWNER,
    QA_KEY,
    NS,
    ROW_PATH,
    archived,
    chunks,
    client,
    old,
    old_clock,
    phone,
    rollover,
    sealed,
    selected,
    selected_s1,
    world,  # noqa: F401
    receipts,
    cases,
)
from tests.unit.test_record_wal_rollover_s1 import claim, evidence

OWNERS = 'RECORD_WAL_RETAIN_ORIGINAL_OWNER_SET'
SIGNED = 'RECORD_WAL_RETAIN_ORIGINAL_PERCENT'
OLD = 'RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_PERCENT'


def digest(uid):
    return hashlib.sha256(f'record-wal-29267-v1:{uid}'.encode()).hexdigest()


USERS = sorted([UID, *(f'synthetic-{n}' for n in range(467))], key=digest)
SECRET = '\n'.join(map(digest, USERS))


def configure(monkeypatch):
    for key in (KEY, SIGNED_KEY, FLAG, OLD_KEY, SIGNED, OLD):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(OWNERS, SECRET)
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv(config.PACKET_DIFF_MODE_ENV, 'enforce')
    monkeypatch.setenv(config.PACKET_DIFF_PERCENT_ENV, '1')


@pytest.mark.parametrize('old', [False, True])
def test_exact_nested_prefixes_and_independent_rollback(monkeypatch, old):
    configure(monkeypatch)
    users = [*USERS, *(f'outside-{n}' for n in range(500))]
    modes = [config.packet_diff_mode(u) for u in users]
    for step, n in [('0', 0), ('1', 4), ('10', 46), ('50', 234), ('100', 468), ('1', 4), ('0', 0)]:
        monkeypatch.setenv(OLD if old else SIGNED, step)
        assert [u for u in users if config.selected_original_owner(u, old=old)] == USERS[:n]
        assert not any(config.selected_original_owner(u, old=not old) for u in users)
        assert not any(config.selected_s1_owner(u) or config.selected_unsigned_owner(u) for u in users)
        assert [config.packet_diff_mode(u) for u in users] == modes


@pytest.mark.parametrize(
    'key,values',
    [
        (
            OWNERS,
            [
                '',
                '*',
                SECRET + '\n',
                SECRET[65:],
                SECRET + '\n' + '0' * 64,
                SECRET.upper(),
                SECRET[:65] + SECRET[:65] + SECRET[130:],
                SECRET[65:130] + SECRET[:65] + SECRET[130:],
                SECRET[:-1] + '０',
                SECRET[:-1] + 'g',
                SECRET.replace('\n', ','),
            ],
        ),
        ('K_SERVICE', ['', 'backend-sync-backfill', 'backend']),
        (config.PACKET_DIFF_MODE_ENV, ['', 'shadow', 'off', 'ENFORCE']),
        (config.PACKET_DIFF_PERCENT_ENV, ['', '0', '-1', '101', ' 1']),
    ],
)
def test_reject_invalid_configuration_and_recheck_after_valid(monkeypatch, key, values):
    configure(monkeypatch)
    for step in (SIGNED, OLD):
        monkeypatch.setenv(step, '100')
    assert config.selected_original_owner(USERS[0])
    monkeypatch.delenv(key)
    for value in [None, *values]:
        if value is not None:
            monkeypatch.setenv(key, value)
        assert not config.selected_original_owner(USERS[0])
        assert not config.selected_original_owner(USERS[0], old=True)


def test_invalid_percent_and_replay_key_interlock(monkeypatch):
    configure(monkeypatch)
    for step in [None, '*', '2', '50\n', ' 100', '01', '100.0', '-1', '１０', '101']:
        if step is not None:
            for key in (SIGNED, OLD):
                monkeypatch.setenv(key, step)
        assert not config.selected_original_owner(USERS[0])
        assert not config.selected_original_owner(USERS[0], old=True)
    monkeypatch.setenv(OLD, '100')
    monkeypatch.setenv(FLAG, 'a' * 64)
    assert not config.selected_original_owner(UID, old=True)


def test_incident_cannot_supply_missing_qa_pin(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv(SIGNED, '100')
    monkeypatch.setenv(OLD_KEY, QA_KEY)
    assert config.selected_original_owner(UID)
    assert not config.selected_original_owner(UID, old=True)
    monkeypatch.setenv(OWNERS, '')
    monkeypatch.setenv(SIGNED_KEY, QA_KEY)
    monkeypatch.setenv(KEY, QA_KEY)
    assert config.selected_original_owner(UID) and config.selected_original_owner(UID, old=True)


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_no_new_signed_or_headerless_replay(selected_s1, route, monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv(SIGNED, '100')
    case = selected_s1
    before = deepcopy(case.rows)
    assert config.packet_diff_mode(UID) == 'off'
    headers = evidence(claim(case.name))
    assert case.post(headers=headers, route=route).status_code == 409
    # The signed request checked the manifest. Headerless selection stays excluded.
    case.load.assert_called_once()
    assert case.post(route=route).status_code == 409
    case.load.assert_called_once()
    assert before == case.rows
    monkeypatch.setenv(config.PACKET_DIFF_PERCENT_ENV, '10')
    assert config.packet_diff_mode(UID) == 'enforce'
    assert case.post(headers=headers, route=route).json()['job_id'] == cases.JOB
    assert before == case.rows


def test_cannot_replay_even_if_verdict_returns_match(chunks, world, monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv(SIGNED, '100')
    before = deepcopy(chunks.rows)
    verdict = Mock(return_value=cases.packets.PacketDiff('matched', matched_seconds=0.2))
    monkeypatch.setattr(cases.packets, 'verdict', verdict)
    assert chunks.post(headers=chunks.signed).status_code == 409
    assert verdict.call_args.kwargs['original_only']
    assert not world.bucket.attempts and chunks.rows == before


@pytest.mark.parametrize('route', ['sync', 'receipt', 'old'])
def test_custody_only_and_post_rollback_poll(phone, world, monkeypatch, route):
    configure(monkeypatch)
    old = route == 'old'

    def post():
        return phone.unsigned(s1=True) if old else phone.post(headers=phone.signed, route=route)

    monkeypatch.setenv(SIGNED if old else OLD, '100')
    assert post().status_code == 409
    assert not world.bucket.attempts
    key = OLD if old else SIGNED
    monkeypatch.setenv(key, '100')
    result = post()
    assert result.status_code == 202, result.text
    job = result.json()['job_id']
    assert job.startswith('bp_wh_')
    assert post().json() == result.json()
    assert world.bucket.attempts == 1
    monkeypatch.setenv(key, '0')
    assert post().status_code == 409
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['reason_code'] == 'original_stored'


@pytest.mark.parametrize('unsigned', [False, True])
@pytest.mark.parametrize('stop', ['withdraw', 'consent', 'go', 'retire'])
def test_fail_closed_before_publication(phone, world, monkeypatch, unsigned, stop):
    configure(monkeypatch)
    monkeypatch.setenv(SIGNED, '100')
    monkeypatch.setenv(OLD, '100')
    if stop == 'withdraw':
        world.bucket.after_upload = lambda: monkeypatch.setenv(OLD if unsigned else SIGNED, '0')
    elif stop == 'consent':
        phone.rows[('users', UID)]['private_cloud_sync_enabled'] = False
    elif stop == 'go':
        phone.rows[OWNER]['batch_engine'] = 'to_go'
    else:
        phone.rows[ROW_PATH]['deleted'] = True
    result = phone.unsigned(s1=True) if unsigned else phone.post(headers=phone.signed)
    assert result.status_code in {409, 503}
    assert world.bucket.attempts == int(stop == 'withdraw')
    assert not world.rows('wal_files') and not world.bucket.rows
    assert not phone.rows[ROW_PATH].get('record_wal_original_ids_v1')
