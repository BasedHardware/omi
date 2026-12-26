"""Regression tests for coarse platform normalization (`database.users`).

Part of the Windows platform-recognition fix: the raw `X-App-Platform` header is
normalized into a coarse `desktop | mobile | web` bucket used for signup /
last-active platform telemetry and per-device `device_class`. Windows must bucket
as `desktop` (it previously fell through to an unrecognized `None` coarse value).
"""

from database.users import _normalize_platform


def test_windows_normalizes_to_desktop():
    coarse, os_value = _normalize_platform('windows')
    assert coarse == 'desktop'
    assert os_value == 'windows'


def test_windows_is_case_insensitive():
    assert _normalize_platform('Windows')[0] == 'desktop'
    assert _normalize_platform('  WINDOWS  ')[0] == 'desktop'


def test_macos_still_desktop():
    assert _normalize_platform('macos') == ('desktop', 'macos')


def test_mobile_platforms_unchanged():
    assert _normalize_platform('ios')[0] == 'mobile'
    assert _normalize_platform('android')[0] == 'mobile'


def test_unrecognized_platform_has_no_coarse_bucket():
    coarse, os_value = _normalize_platform('linux')
    assert coarse is None
    assert os_value == 'linux'


def test_missing_platform():
    assert _normalize_platform(None) == (None, None)
    assert _normalize_platform('') == (None, None)


# SCA-3508 step a: an existing profile gets an exists-only update (keeps the
# batch privacy token); a missing profile still upserts.
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import NotFound

import database.users as users_db
from tests.support.direct_account_writes import direct_account_writes  # noqa: F401

pytestmark = pytest.mark.usefixtures('direct_account_writes')


def _user_ref(monkeypatch, *, exists, update_error=None):
    ref = MagicMock()
    ref.get.return_value = MagicMock(exists=exists, to_dict=lambda: {'signup_platform': 'ios'} if exists else {})
    if update_error is not None:
        ref.update.side_effect = update_error
    db = MagicMock()
    db.collection.return_value.document.return_value = ref
    monkeypatch.setattr(users_db, 'db', db)
    monkeypatch.setattr(users_db, 'try_acquire_user_platform_write_lock', lambda uid, coarse: True)
    return ref


def test_existing_profile_uses_exists_only_update(monkeypatch):
    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    ref = _user_ref(monkeypatch, exists=True)
    users_db.record_user_platform('u', 'ios')
    ref.update.assert_called_once()
    ref.set.assert_not_called()
    fields = ref.update.call_args.args[0]
    assert 'signup_platform' not in fields and fields['last_active_platform'] == 'mobile'


def test_missing_profile_still_upserts(monkeypatch):
    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    ref = _user_ref(monkeypatch, exists=False)
    users_db.record_user_platform('u', 'ios')
    ref.update.assert_not_called()
    assert ref.set.call_args.kwargs['merge'] is True
    assert ref.set.call_args.args[0]['signup_platform'] == 'mobile'


def test_profile_deleted_after_read_falls_back_to_upsert(monkeypatch):
    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    ref = _user_ref(monkeypatch, exists=True, update_error=NotFound('gone'))
    users_db.record_user_platform('u', 'ios')
    ref.update.assert_called_once()
    assert ref.set.call_args.kwargs['merge'] is True


@pytest.mark.parametrize('value', ['false', '0'])
def test_kill_switch_restores_upsert(monkeypatch, value):
    monkeypatch.setenv('BPP_FENCE_PRECONDITION_EXEMPT', value)
    ref = _user_ref(monkeypatch, exists=True)
    users_db.record_user_platform('u', 'ios')
    ref.update.assert_not_called()
    assert ref.set.call_args.kwargs['merge'] is True
