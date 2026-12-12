import os
from unittest.mock import patch

try:
    from tests.unit.twilio_stub import install_phone_calls_stub, install_twilio_stub, prepare_twilio_service_import
except ModuleNotFoundError:
    from twilio_stub import install_phone_calls_stub, install_twilio_stub, prepare_twilio_service_import

os.environ.setdefault('TWILIO_ACCOUNT_SID', 'ACtest123')
os.environ.setdefault('TWILIO_AUTH_TOKEN', 'test_auth_token')
os.environ.setdefault('TWILIO_API_KEY_SID', 'SKtest123')
os.environ.setdefault('TWILIO_API_KEY_SECRET', 'test_api_secret')
os.environ.setdefault('TWILIO_TWIML_APP_SID', 'APtest123')
install_twilio_stub()
prepare_twilio_service_import()


# Stub `database.phone_calls` before twilio_service tries to import it so we can
# unit-test delete_user_caller_ids without dragging in firebase_admin and the
# rest of the database init chain. The real implementation only uses
# `get_phone_numbers`, which the tests override per-case via patch.object.
install_phone_calls_stub()

from utils import twilio_service
from database import phone_calls as phone_calls_db  # noqa: E402  (stub above)


def test_delete_caller_id_logs_only_failure_metadata(caplog):
    for error, expected in (
        (
            twilio_service.TwilioRestException(status=500, uri='', msg='private detail', code=50001),
            'status=500 code=50001',
        ),
        (RuntimeError('private detail'), 'type=RuntimeError'),
    ):
        caplog.clear()
        with patch.object(twilio_service, '_get_client', side_effect=error):
            assert twilio_service._delete_caller_id_status('PNprivate') == 'failed'
        assert expected in caplog.text
        assert 'private' not in caplog.text


def test_delete_user_caller_ids_calls_twilio_for_each_sid():
    numbers = [
        {'id': 'a', 'twilio_sid': 'PNaaaa'},
        {'id': 'b', 'twilio_sid': 'PNbbbb'},
    ]
    with patch.object(twilio_service, '_delete_caller_id_status', return_value='deleted') as mock_delete, patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=numbers
    ):
        deleted = twilio_service.delete_user_caller_ids('uid-1')
    assert deleted == 2
    assert mock_delete.call_count == 2
    assert mock_delete.call_args_list[0].args[0] == 'PNaaaa'
    assert mock_delete.call_args_list[1].args[0] == 'PNbbbb'


def test_delete_user_caller_ids_skips_entries_without_sid():
    numbers = [
        {'id': 'a', 'twilio_sid': 'PNaaaa'},
        {'id': 'b'},
        {'id': 'c', 'twilio_sid': None},
        {'id': 'd', 'twilio_sid': ''},
    ]
    with patch.object(twilio_service, '_delete_caller_id_status', return_value='deleted') as mock_delete, patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=numbers
    ):
        deleted = twilio_service.delete_user_caller_ids('uid-1')
    assert deleted == 1
    assert mock_delete.call_count == 1
    assert mock_delete.call_args_list[0].args[0] == 'PNaaaa'


def test_delete_user_caller_ids_continues_when_one_raises():
    # Simulates _get_client() raising mid-loop (e.g. credentials were rotated
    # and the cached client got reset between entries). Twilio API errors
    # themselves don't reach this path — delete_caller_id swallows those and
    # returns False — but the outer guard exists for _get_client() failures,
    # and it must not abort cleanup of the remaining caller IDs.
    numbers = [
        {'id': 'a', 'twilio_sid': 'PNaaaa'},
        {'id': 'b', 'twilio_sid': 'PNbbbb'},
        {'id': 'c', 'twilio_sid': 'PNcccc'},
    ]

    def fake_delete(sid):
        if sid == 'PNbbbb':
            return 'failed'
        return 'deleted'

    with patch.object(twilio_service, '_delete_caller_id_status', side_effect=fake_delete) as mock_delete, patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=numbers
    ):
        deleted = twilio_service.delete_user_caller_ids('uid-1')
    assert deleted == 2
    assert mock_delete.call_count == 3


def test_delete_user_caller_ids_returns_zero_when_no_phone_numbers():
    with patch.object(twilio_service, '_delete_caller_id_status', return_value='deleted') as mock_delete, patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=[]
    ):
        deleted = twilio_service.delete_user_caller_ids('uid-1')
    assert deleted == 0
    assert mock_delete.call_count == 0


def test_delete_user_caller_ids_swallows_phone_list_error():
    # If we can't even list the user's phone_numbers, we still must not raise —
    # the caller (delete_account background wipe) needs to keep going so the
    # Firestore wipe completes.
    with patch.object(twilio_service, '_delete_caller_id_status', return_value='deleted') as mock_delete, patch.object(
        phone_calls_db, 'get_phone_numbers', side_effect=RuntimeError('firestore down')
    ):
        deleted = twilio_service.delete_user_caller_ids('uid-1')
    assert deleted == 0
    assert mock_delete.call_count == 0


def test_delete_user_caller_ids_swallows_client_init_error():
    numbers = [{'id': 'a', 'twilio_sid': 'PNaaaa'}]
    with patch.object(twilio_service, '_get_client', side_effect=ValueError('twilio env missing')), patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=numbers
    ):
        assert twilio_service.delete_user_caller_ids('uid-1') == 0


def test_delete_user_caller_ids_strict_raises_on_delete_failure():
    numbers = [{'id': 'a', 'twilio_sid': 'PNaaaa'}]
    with patch.object(twilio_service, '_delete_caller_id_status', return_value='failed'), patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=numbers
    ):
        try:
            twilio_service.delete_user_caller_ids_strict('uid-1')
        except RuntimeError as exc:
            assert 'caller id' in str(exc)
        else:
            raise AssertionError('expected strict caller-id deletion to raise')


def test_delete_user_caller_ids_strict_treats_already_deleted_as_success():
    numbers = [{'id': 'a', 'twilio_sid': 'PNaaaa'}]
    with patch.object(twilio_service, '_delete_caller_id_status', return_value='already_deleted'), patch.object(
        phone_calls_db, 'get_phone_numbers', return_value=numbers
    ):
        assert twilio_service.delete_user_caller_ids_strict('uid-1') == 1


def test_delete_user_caller_ids_strict_raises_on_phone_list_error():
    with patch.object(phone_calls_db, 'get_phone_numbers', side_effect=RuntimeError('firestore down')):
        try:
            twilio_service.delete_user_caller_ids_strict('uid-1')
        except RuntimeError as exc:
            assert str(exc) == 'firestore down'
        else:
            raise AssertionError('expected strict caller-id list failure to raise')
