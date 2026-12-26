"""Late-sweep intents certified by their own authority Commit (SCA-6348 ruling)."""

from google.cloud.firestore_v1.types import Document, DocumentMask, DocumentTransform, Value, Write
import pytest

from database import batch_privacy_late_intents as intents

ROOT = 'projects/p/databases/(default)/documents'
USER = f'{ROOT}/users/uid'
CONVERSATION = f'{USER}/conversations/c1'


def _write(name, fields, mask=None, transforms=()):
    write = Write(
        update=Document(name=name, fields=fields),
        update_transforms=[
            DocumentTransform.FieldTransform(
                field_path=path, set_to_server_value=DocumentTransform.FieldTransform.ServerValue.REQUEST_TIME
            )
            for path in transforms
        ],
    )
    if mask is not None:
        write.update_mask = DocumentMask(field_paths=mask)
    return write


def _intents(*writes):
    return [dict(write.update.fields) for write in intents.late_sweep_writes(list(writes))]


def _certified(fields):
    return (
        fields.get('scope_verified') is not None
        and fields['scope_verified'].boolean_value
        and fields['scope_proof'].string_value == intents.COMMIT_PROOF
        and 'execute_at' in fields
        and 'due_at' not in fields
    )


@pytest.mark.parametrize(
    'write,reason',
    [
        (
            _write(USER, {'data_protection_level': Value(string_value='maximum')}, ['data_protection_level']),
            'data_protection',
        ),
        (_write(USER, {'migration_status': Value(string_value='running')}, ['migration_status']), 'data_protection'),
        (
            _write(USER, {'private_cloud_sync_enabled': Value(boolean_value=False)}, ['private_cloud_sync_enabled']),
            'recording_policy',
        ),
        (
            _write(
                CONVERSATION,
                {
                    'record_lane_owner': Value(string_value='batch_live_v1'),
                    'uses_custom_stt': Value(boolean_value=True),
                },
            ),
            'recording_policy',
        ),
    ],
)
def test_a_commit_that_writes_every_scope_field_certifies_its_intent(write, reason):
    (fields,) = _intents(write)
    assert fields['reason'].string_value == reason
    assert _certified(fields)


def test_a_masked_conversation_edit_without_its_lane_still_needs_proof():
    write = _write(
        CONVERSATION, {'private_cloud_sync_enabled': Value(boolean_value=False)}, ['private_cloud_sync_enabled']
    )
    (fields,) = _intents(write)
    assert 'due_at' in fields and 'scope_verified' not in fields and 'execute_at' not in fields


def test_a_second_write_to_the_scope_document_defeats_commit_proof():
    deny = _write(USER, {'private_cloud_sync_enabled': Value(boolean_value=False)}, ['private_cloud_sync_enabled'])
    restore = _write(USER, {'private_cloud_sync_enabled': Value(boolean_value=True)}, ['private_cloud_sync_enabled'])
    (fields,) = _intents(deny, restore)
    assert 'due_at' in fields and 'scope_verified' not in fields


def test_a_transform_on_a_scope_field_defeats_commit_proof():
    write = _write(
        USER,
        {'data_protection_level': Value(string_value='maximum')},
        ['data_protection_level'],
        transforms=['migration_status'],
    )
    (fields,) = _intents(write)
    assert 'due_at' in fields and 'scope_verified' not in fields


def test_account_deletion_keeps_its_unverified_execution_schedule():
    write = _write(
        f'{ROOT}/{intents.ACCOUNT_DELETION_COLLECTION}/uid',
        {'wipe_status': Value(string_value='completed')},
        ['wipe_status'],
    )
    (fields,) = _intents(write)
    assert fields['reason'].string_value == 'account_deleted'
    assert 'execute_at' in fields and 'scope_verified' not in fields and 'due_at' not in fields
