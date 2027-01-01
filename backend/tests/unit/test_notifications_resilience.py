import pytest
from unittest.mock import MagicMock, call

from database.id_sanitizer import InvalidIdError, clean_id
import database.notifications as notifications_module
from database.notifications import (
    get_all_tokens,
    get_cached_user_time_zone,
    get_user_time_zone,
    remove_token,
    save_token,
)
from tests.support.direct_account_writes import direct_account_writes  # noqa: F401


def _mock_client_no_user():
    """A mocked Firestore client whose user document does not exist."""
    mock_client = MagicMock()
    mock_user_doc = MagicMock()
    mock_user_doc.exists = False
    mock_user_doc.to_dict.return_value = {}
    mock_user_ref = MagicMock()
    mock_user_ref.get.return_value = mock_user_doc
    mock_client.collection.return_value.document.return_value = mock_user_ref
    return mock_client, mock_user_ref


def test_clean_id_in_notifications():
    with pytest.raises(ValueError, match="uid cannot be empty"):
        save_token("", {"fcm_token": "tok123"})

    with pytest.raises(ValueError, match="uid contains prohibited path-traversal"):
        save_token("../bad_uid", {"fcm_token": "tok123"})

    with pytest.raises(ValueError, match="device_key contains prohibited path-traversal"):
        save_token("valid_uid", {"device_key": "../bad_key", "fcm_token": "tok123"})

    # Read paths degrade instead of raising; see the dedicated test below.
    assert get_all_tokens("") == []


def test_clean_id_branches_direct():
    # Firestore ids are not filesystem paths: '..' inside a value is legal.
    assert clean_id("a..b") == "a..b"
    assert clean_id("  user_1  ") == "user_1"
    with pytest.raises(ValueError, match="exceeds maximum allowable length"):
        clean_id("x" * 257)
    with pytest.raises(ValueError, match="prohibited"):
        clean_id("a/b")
    # Client-input failures carry the dedicated type routes translate to 400.
    assert issubclass(InvalidIdError, ValueError)
    with pytest.raises(InvalidIdError, match="prohibited"):
        clean_id("a\\b")
    with pytest.raises(ValueError, match="prohibited"):
        clean_id("a\x00b")


def test_get_all_tokens_success_and_fallback():
    mock_client = MagicMock()
    mock_user_ref = MagicMock()
    mock_user_doc = MagicMock()
    mock_user_doc.exists = True
    mock_user_doc.to_dict.return_value = {"fcm_token": "legacy_token_123"}
    mock_user_ref.get.return_value = mock_user_doc

    mock_token_doc = MagicMock()
    mock_token_doc.to_dict.return_value = {"token": "subcoll_token_456"}
    mock_user_ref.collection.return_value.stream.return_value = [mock_token_doc]

    mock_client.collection.return_value.document.return_value = mock_user_ref

    # Padded uid: the stripped uid is what must reach Firestore.
    tokens = get_all_tokens("  user_123  ", firestore_client=mock_client)
    assert "subcoll_token_456" in tokens
    assert "legacy_token_123" in tokens
    users_collection = mock_client.collection.return_value
    assert users_collection.document.call_args_list == [
        call("user_123"),
        call("user_123"),
    ]


@pytest.mark.usefixtures('direct_account_writes')
def test_save_token_happy_path_sanitizes_ids(monkeypatch):
    # Schedule defaults are covered elsewhere; keep this test on id sanitization.
    monkeypatch.setattr(notifications_module, '_update_summary_schedule', MagicMock())
    mock_client, mock_user_ref = _mock_client_no_user()
    result = save_token(
        "  user_123  ",
        {"device_key": "  dev_1  ", "fcm_token": "tok1", "time_zone": "America/New_York"},
        firestore_client=mock_client,
    )
    assert result is True
    # Stripped ids reach Firestore: user doc 'user_123', token doc 'dev_1'.
    users_collection = mock_client.collection.return_value
    assert users_collection.document.call_args_list == [call("user_123")]
    tokens_collection = mock_user_ref.collection.return_value
    assert tokens_collection.document.call_args_list == [
        call("dev_1"),
        call("unknown_default"),
    ]
    token_ref = tokens_collection.document.return_value
    token_ref.set.assert_called_once()
    assert token_ref.set.call_args.args[0]["token"] == "tok1"


@pytest.mark.usefixtures('direct_account_writes')
def test_save_token_null_device_key_writes_unknown_default(monkeypatch):
    monkeypatch.setattr(notifications_module, '_update_summary_schedule', MagicMock())
    mock_client, mock_user_ref = _mock_client_no_user()
    result = save_token("user_1", {"device_key": None, "fcm_token": "tok1"}, firestore_client=mock_client)
    assert result is True
    # An explicit JSON null must never become a document named 'None'.
    tokens_collection = mock_user_ref.collection.return_value
    assert tokens_collection.document.call_args_list == [call("unknown_default")]
    token_ref = tokens_collection.document.return_value
    token_ref.set.assert_called_once()
    assert token_ref.set.call_args.args[0]["token"] == "tok1"


def test_save_token_rejects_overlong_ids():
    with pytest.raises(ValueError, match="exceeds maximum allowable length"):
        save_token("u" * 257, {"fcm_token": "tok1"})
    with pytest.raises(ValueError, match="exceeds maximum allowable length"):
        save_token("user_1", {"device_key": "d" * 257, "fcm_token": "tok1"})


def test_save_token_registration_order_uses_transaction(monkeypatch):
    # Account-deletion fence is covered by its own tests; open account here.
    monkeypatch.setattr(notifications_module, 'require_active_account', lambda *_: None)
    mock_client, mock_user_ref = _mock_client_no_user()
    result = save_token(
        "user_1",
        {"device_key": "dev_1", "fcm_token": "tok1", "registration_order": 1},
        firestore_client=mock_client,
    )
    assert result is True
    assert mock_client.transaction.called
    transaction = mock_client.transaction.return_value
    transaction.set.assert_called()
    # save_ordered writes the token doc first, then the user schedule doc.
    ordered = [c for c in transaction.set.call_args_list if "registration_order" in c.args[1]]
    assert len(ordered) == 1
    assert ordered[0].args[1]["registration_order"] == 1
    assert ordered[0].args[1]["token"] == "tok1"
    # The ordered path must not also take the unversioned write.
    token_ref = mock_user_ref.collection.return_value.document.return_value
    token_ref.set.assert_not_called()


def test_fcm_token_route_returns_400_for_bad_device_header():
    from fastapi import HTTPException

    import routers.notifications as notifications_router
    from models.other import SaveFcmTokenRequest

    # No mock: the real save_token rejects the header-derived device_key in
    # clean_id (InvalidIdError) before any Firestore call.
    with pytest.raises(HTTPException) as raised:
        notifications_router.save_token(
            SaveFcmTokenRequest(fcm_token='tok1', time_zone='UTC'),
            uid='user_1',
            x_app_platform='ios',
            x_device_id_hash='../bad',
        )
    assert raised.value.status_code == 400


def test_fcm_token_route_propagates_non_client_value_error(monkeypatch):
    import routers.notifications as notifications_router
    from models.other import SaveFcmTokenRequest

    def raise_value_error(uid, token_data):
        # e.g. Firestore wrapping a spent Aborted retry in ValueError: a
        # server failure, not a client mistake, so it must stay a 500.
        raise ValueError('Aborted: transaction retry budget spent')

    monkeypatch.setattr(notifications_router.notification_db, 'save_token', raise_value_error)
    # HTTPException is not a ValueError, so this fails if the route converts
    # the failure to a 400 instead of letting it propagate (FastAPI -> 500).
    with pytest.raises(ValueError, match='Aborted'):
        notifications_router.save_token(
            SaveFcmTokenRequest(fcm_token='tok1', time_zone='UTC'),
            uid='user_1',
            x_app_platform='ios',
            x_device_id_hash='abc123',
        )


def test_save_token_safe_uid_reaches_account_writes(monkeypatch):
    require_active = MagicMock()
    set_for_account = MagicMock()
    update_schedule = MagicMock()
    monkeypatch.setattr(notifications_module, 'require_active_account', require_active)
    monkeypatch.setattr(notifications_module, 'set_for_account', set_for_account)
    monkeypatch.setattr(notifications_module, '_update_summary_schedule', update_schedule)
    mock_client, _mock_user_ref = _mock_client_no_user()

    # Ordered path: the account-deletion fence sees the stripped uid.
    assert (
        save_token(
            "  user_123  ",
            {"device_key": "dev_1", "fcm_token": "tok1", "registration_order": 1},
            firestore_client=mock_client,
        )
        is True
    )
    assert require_active.call_args.args[2] == "user_123"

    # Unversioned path: gated token write and schedule update get it too.
    assert (
        save_token(
            "  user_123  ",
            {"device_key": "dev_1", "fcm_token": "tok1"},
            firestore_client=mock_client,
        )
        is True
    )
    assert set_for_account.call_args.args[0] == "user_123"
    assert update_schedule.call_args.args[0] == "user_123"


def test_malformed_uid_read_paths_degrade_to_empty():
    # A malformed uid can only mean no such user on a read: empty results,
    # no Firestore access, no exception for unguarded callers to trip on.
    mock_client = MagicMock()
    assert remove_token("../bad_uid", "tok1", firestore_client=mock_client) is None
    mock_client.collection.assert_not_called()
    assert get_user_time_zone("../bad_uid") is None
    assert get_cached_user_time_zone("../bad_uid") is None
    assert get_all_tokens("../bad_uid", firestore_client=mock_client) == []
    mock_client.collection.assert_not_called()
    # Writes stay strict: the route turns this into a 400.
    with pytest.raises(InvalidIdError, match="prohibited"):
        save_token("../bad_uid", {"fcm_token": "tok1"})
