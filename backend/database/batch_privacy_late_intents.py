"""Atomically schedule post-window checks for in-flight batch artifact receipts."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from google.cloud.firestore_v1.types import Document, DocumentTransform, Value, Write

from database.batch_account_authority_schema import ACCOUNT_DELETION_COLLECTION, data_protection_denies

COLLECTION = 'batch_privacy_late_sweeps'
DELAY = timedelta(minutes=10)
PROTECTION_FIELDS = ('data_protection_level', 'migration_status')
CONVERSATION_SCOPE_FIELDS = ('record_lane_owner', 'private_cloud_sync_enabled', 'uses_custom_stt')
ACCOUNT_RECORDING_FIELDS = ('private_cloud_sync_enabled',)
# The Commit itself certified the scope: the intent goes straight to execution.
COMMIT_PROOF = 'commit'
SCOPE_HISTORY_REQUIRED = 'scope_history_required'


def _field(write: Write, field: str) -> Value | None:
    mask = write.update_mask.field_paths
    if not write.update.name or (Write.pb(write).HasField('update_mask') and field not in mask):
        return None
    return write.update.fields.get(field)


def _denies_recording(write: Write, field: str) -> bool:
    value = _field(write, field)
    return (
        value is not None
        and Value.pb(value).WhichOneof('value_type') == 'boolean_value'
        and value.boolean_value == (field == 'uses_custom_stt')
    )


def _scopes(write: Write, parts: list[str]) -> list[tuple[str, str]]:
    family = parts[5]
    if family == ACCOUNT_DELETION_COLLECTION and len(parts) == 7:
        status = _field(write, 'wipe_status')
        return [('account_deleted', '')] if status is not None and status.string_value == 'completed' else []
    if family != 'users':
        return []
    if len(parts) == 7:
        reasons = []
        protection = _field(write, 'data_protection_level')
        migration = _field(write, 'migration_status')
        # Absent fields alone cannot introduce a denial. Final state is
        # verified at this Commit in case other writes change the same root.
        if data_protection_denies(
            {
                'data_protection_level': protection.string_value if protection is not None else 'enhanced',
                'migration_status': (
                    migration
                    if migration is not None and Value.pb(migration).WhichOneof('value_type') != 'null_value'
                    else None
                ),
            }
        ):
            reasons.append(('data_protection', ''))
        # Only a batch capture denial can erase batch artifacts. The
        # separate playback-storage preference still invalidates decisions.
        if _denies_recording(write, 'private_cloud_sync_enabled'):
            reasons.append(('recording_policy', ''))
        return reasons
    if len(parts) == 9 and parts[7] == 'conversations':
        # A masked edit may omit the lane. The reconciler verifies the scope
        # at the policy commit before it can act on this candidate.
        maskless = not Write.pb(write).HasField('update_mask')
        lane = _field(write, 'record_lane_owner')
        if (maskless or lane is not None) and (lane is None or lane.string_value != 'batch_live_v1'):
            return []
        sync = _field(write, 'private_cloud_sync_enabled')
        clears_sync = (maskless or 'private_cloud_sync_enabled' in write.update_mask.field_paths) and (
            sync is None or Value.pb(sync).WhichOneof('value_type') == 'null_value'
        )
        if (
            clears_sync
            or _denies_recording(write, 'private_cloud_sync_enabled')
            or _denies_recording(write, 'uses_custom_stt')
        ):
            return [('recording_policy', parts[8])]
    return []


def _write_path(write: Write) -> str:
    return write.delete or write.update.name or write.transform.document


def _commit_proves(write: Write, reason: str, source: str, writers: int) -> bool:
    """True when this Commit's own write fixes every field the scope decision reads.

    _scopes only emits a scope when the written values deny (absent fields
    default to allowing values), so the denial is the committed state whenever
    this is the document's only write in the Commit and no transform rewrites a
    scope field. A conversation also needs its lane in the write: a masked edit
    that omits the lane leaves the committed lane unknown here, so the
    reconciler still proves it, inside the version window.
    """
    if reason == 'account_deleted' or writers != 1:
        return False
    fields = (
        CONVERSATION_SCOPE_FIELDS
        if source
        else PROTECTION_FIELDS if reason == 'data_protection' else ACCOUNT_RECORDING_FIELDS
    )
    if any(t.field_path.split('.', 1)[0].strip('`') in fields for t in write.update_transforms):
        return False
    if source:
        lane = _field(write, 'record_lane_owner')
        return lane is not None and lane.string_value == 'batch_live_v1'
    return True


def late_sweep_writes(writes) -> list[Write]:
    parsed = [Write(raw) if isinstance(raw, dict) else raw for raw in writes]
    writers: dict[str, int] = {}
    for write in parsed:
        path = _write_path(write)
        writers[path] = writers.get(path, 0) + 1
    scopes: dict[tuple[str, str, str, str], bool] = {}
    for write in parsed:
        parts = write.update.name.split('/')
        if len(parts) >= 7 and parts[0] == 'projects' and parts[2] == 'databases' and parts[4] == 'documents':
            root, uid = '/'.join(parts[:5]), parts[6]
            for reason, source in _scopes(write, parts):
                key = (root, uid, reason, source)
                proven = _commit_proves(write, reason, source, writers[write.update.name])
                # Two writes owing the same scope keep one intent; it is
                # certified only if every contributing write proves it.
                scopes[key] = scopes.get(key, True) and proven
    if not scopes:
        return []
    now = datetime.now(timezone.utc)
    intents = []
    for (root, uid, reason, source), proven in sorted(scopes.items()):
        fields = {
            'uid': Value(string_value=uid),
            'reason': Value(string_value=reason),
            'conversation_id': Value(string_value=source),
        }
        if reason == 'account_deleted' or proven:
            # Certified at the authority write (SCA-6348): no history read can
            # later make this obligation unprovable.
            fields['execute_at'] = Value(timestamp_value=now + DELAY)
            if proven:
                fields['scope_verified'] = Value(boolean_value=True)
                fields['scope_proof'] = Value(string_value=COMMIT_PROOF)
        else:
            fields[SCOPE_HISTORY_REQUIRED] = Value(boolean_value=True)
            fields['due_at'] = Value(timestamp_value=now)
        intents.append(
            Write(
                update=Document(name=f'{root}/{COLLECTION}/{uuid4().hex}', fields=fields),
                update_transforms=[
                    DocumentTransform.FieldTransform(
                        field_path='changed_at',
                        set_to_server_value=DocumentTransform.FieldTransform.ServerValue.REQUEST_TIME,
                    )
                ],
            )
        )
    return intents
