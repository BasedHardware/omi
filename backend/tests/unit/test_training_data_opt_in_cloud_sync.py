"""Training-data opt-in must not silently override the user's cloud-sync (Store audio on cloud) choice."""

from __future__ import annotations

import pytest

from routers import users as users_router

UID = 'uid-training-opt-in'


@pytest.fixture
def state(monkeypatch):
    s = {'cloud_sync': False, 'opt_in': None, 'notified': 0}
    monkeypatch.setattr(users_router, 'set_user_training_data_opt_in', lambda uid, status: s.update(opt_in=status))
    monkeypatch.setattr(users_router, 'get_user_private_cloud_sync_enabled', lambda uid: s['cloud_sync'])
    monkeypatch.setattr(users_router, 'set_user_private_cloud_sync_enabled', lambda uid, v: s.update(cloud_sync=v))
    monkeypatch.setattr(
        users_router, 'send_training_data_submitted_notification', lambda uid: s.update(notified=s['notified'] + 1)
    )
    return s


def test_opt_in_without_param_keeps_cloud_sync_off(state):
    response = users_router.set_training_data_opt_in_status(uid=UID)

    assert state['cloud_sync'] is False
    assert state['opt_in'] == 'pending_review'
    assert state['notified'] == 1
    assert response['status'] == 'ok'


def test_opt_in_with_explicit_enable_turns_cloud_sync_on(state):
    users_router.set_training_data_opt_in_status(enable_cloud_sync=True, uid=UID)

    assert state['cloud_sync'] is True
    assert state['opt_in'] == 'pending_review'
    assert state['notified'] == 1


@pytest.mark.parametrize('enable', [False, True])
def test_already_on_stays_on(state, enable):
    state['cloud_sync'] = True
    users_router.set_training_data_opt_in_status(enable_cloud_sync=enable, uid=UID)

    assert state['cloud_sync'] is True
