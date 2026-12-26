"""Run with the same command as record.py, substituting record_privacy.py."""

import datetime
import json

from record import COUNTER, HASH, HERE, PATH, UID, USER, backend, parity, seed_docs

BIND = USER + '/recording_sessions/rec'
ROW = USER + '/conversations/target'
LINK = dict(uid=UID, recording_session_id='rec', conversation_id='target', lifecycle_phase='completed')
CONVERSATION = dict(
    id='target',
    record_lane_owner='batch_live_v1',
    private_cloud_sync_enabled=True,
    record_audio_closed=True,
    external_data=dict(recording_session_id='rec', recording_origin_id='rec'),
    client_device_id='device',
    source='omi',
)
ACCOUNT = dict(private_cloud_sync_enabled=True)
BODY = dict(conversation_id='target', recording_session_id='rec')
DOCS = {USER: ACCOUNT, BIND: LINK, ROW: CONVERSATION}


def cases():
    yield 'allow', BODY, DOCS
    yield 'unauthenticated', BODY, {}
    yield 'deleting', BODY, {'account_deletions/' + UID: dict(wipe_status='pending')}
    yield 'limit', BODY, {}
    yield 'missing', {}, {}
    yield 'invalid', dict(conversation_id='.', recording_session_id='-'), {}
    yield 'whitespace', dict(BODY, conversation_id=' x'), {}
    yield 'unicode', dict(BODY, conversation_id='é' * 129), {}
    yield 'slash', dict(BODY, recording_session_id='a/b'), {}
    yield 'bad-type', dict(BODY, recording_session_id=5, no_stored_reason=1), {}
    yield 'extra', dict(BODY, other='x'), {}
    yield 'no-session', BODY, {}
    yield 'no-user', BODY, {BIND: LINK, ROW: CONVERSATION}
    yield 'no-target', BODY, {USER: ACCOUNT, BIND: LINK}
    yield 'unset', BODY, DOCS | {USER: {}}
    yield 'unset-old', dict(BODY, no_stored_reason=True), DOCS | {USER: {}}
    yield 'off-old', dict(BODY, no_stored_reason=True), DOCS | {USER: dict(private_cloud_sync_enabled=False)}
    yield 'blocked', BODY, DOCS | {'batch_pipeline_privacy/' + HASH: dict(blocked=True)}
    yield 'tombstone', BODY, DOCS | {USER + '/deleted_conversations/target': dict(deleted=True)}
    for k, v in [
        ('uid', 'other'),
        ('lifecycle_phase', 'active'),
        ('mapping_conflict', True),
        ('recording_session_id', 'other'),
    ]:
        yield 'binding-' + k, BODY, DOCS | {BIND: LINK | {k: v}}
    for k, v in [
        ('migration_status', 'running'),
        ('uses_custom_stt', True),
        ('byok', dict(active=True)),
        ('stt_byok_enabled', True),
        ('data_protection_level', 'invalid'),
    ]:
        yield 'user-' + k, BODY, DOCS | {USER: ACCOUNT | {k: v}}
    for k, v in [
        ('uid', 'other'),
        ('owner_id', 'other'),
        ('private_cloud_sync_enabled', False),
        ('record_audio_closed', False),
        ('retained_without_transcription_at', None),
        ('external_data', {}),
        ('record_lane_owner', 'other'),
    ]:
        yield k, BODY, DOCS | {ROW: CONVERSATION | {k: v}}
    for k in (
        'deleted',
        'discarded',
        'is_locked',
        'deferred',
        'uses_custom_stt',
        'sync_merged_into',
        'sync_merged_from',
        'record_audio_removal_pending',
        'merge_job_id',
        'wal_duplicate_merge_plan_v1',
        'wal_duplicate_settled_v1',
        'wal_duplicate_merge_target_v1',
        'wal_duplicate_retained_donors_v1',
    ):
        yield k, BODY, DOCS | {ROW: CONVERSATION | {k: True}}
    yield 'empty-list', BODY, DOCS | {ROW: CONVERSATION | {'sync_merged_from': []}}
    sibling = dict(
        CONVERSATION, id='next', external_data=dict(recording_session_id='sibling', recording_origin_id='rec')
    )
    other = USER + '/conversations/next'
    docs = DOCS | {
        USER + '/recording_sessions/sibling': dict(LINK, recording_session_id='sibling', conversation_id='next')
    }
    for key, val in [
        ('same', ''),
        ('client_device_id', 'other'),
        ('source', 'other'),
        ('external_data', dict(recording_session_id='absent', recording_origin_id='rec')),
    ]:
        yield 'sibling-' + key, dict(BODY, conversation_id='next'), docs | {
            other: sibling if key == 'same' else sibling | {key: val}
        }


def main():
    instant = datetime.datetime.fromtimestamp(1800000100, datetime.timezone.utc)
    parity.freeze_clock(instant)
    parity.seed_ids(1)
    answers = []
    with backend() as (client, emu, rc):
        for name, body, docs in cases():
            emu.clear()
            rc.delete(COUNTER)
            if name == 'limit':
                rc.set(COUNTER, 40, ex=20)
            seed_docs(emu, docs)
            before = emu.dump()
            headers = {} if name == 'unauthenticated' else {'Authorization': 'Bearer ' + parity.TEST_ADMIN_KEY + UID}
            with parity._request_clock(instant):
                response = client.post(PATH + '/privacy-check', headers=headers, json=body)
            print('CASE', name, response.status_code, response.text[:180], flush=True)
            answers.append(
                dict(
                    name=name,
                    input=body,
                    docs=docs,
                    status=response.status_code,
                    headers=parity._response_headers(response),
                    body=parity._response_body(response),
                    counter=int(rc.get(COUNTER) or 0),
                    changed=parity.changed_documents(before, emu.dump()),
                )
            )
    HERE.joinpath('privacy.json').write_text(json.dumps(answers, sort_keys=True, separators=(',', ':')) + '\n')


if __name__ == '__main__':
    main()
