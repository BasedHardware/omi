"""Post-commit notices from the customer-data plane to the Go session log."""

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.parse import urlsplit
from uuid import uuid4

from google.cloud import firestore_v1 as firestore

from config.go_batch import (
    go_refuses_id,
    production_session_cohort,
    step0_session_cohort_contains,
    workerd_endpoint,
    workerd_url,
)
from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
from database.batch_account_authority_schema import (
    PRIVACY_COLLECTION,
    data_protection_denies,
    account_recording_policy_denies,
)

logger = logging.getLogger(__name__)
PATH = '/internal/batch/privacy'
GO_BATCH_CUSTODY = 'go_batch_custody'
# Workerd's batchComputeTimeout allows 4 s for auth and the owner-locked write.
# Leave 1 s for the response. The purge run's 120 s finalization margin covers it.
NOTICE_READ_SECONDS = 5
# After a close that got no answer, how long the others wait without asking: one sweep asks for many recordings.
CLOSE_SILENT_SECONDS = 30.0
_close_silent_until = 0.0


class NoticeRejected(RuntimeError):
    """Workerd answered, and did not accept the notice."""


def _target() -> tuple[str, str] | None:
    if os.getenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'true').strip().lower() in {'0', 'false', 'no', 'off'}:
        return None
    origin, audience = workerd_endpoint()
    if not origin and not audience:
        return None
    parsed = urlsplit(origin)
    if (
        parsed.scheme != 'https'
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not audience
    ):
        raise ValueError('explicit workerd HTTPS origin and OIDC audience required')
    return origin + PATH, audience


def authority_fields(family: str, previous: dict, patch: dict | None, merge: bool | None) -> dict:
    """Project only batch policy in the same transaction as the source write."""
    following = {} if patch is None or merge is False else previous.copy()
    for field, value in (patch or {}).items():
        if value is firestore.DELETE_FIELD:
            following.pop(field, None)
        else:
            following[field] = value
    if family == 'users':
        protected = patch is None or data_protection_denies(following)
        sync_off = account_recording_policy_denies(following)
        fields = {'go_user_refused': protected or sync_off, 'go_sync_off': sync_off and not protected}
    else:
        fields = deletion_fields(patch is not None, following)
    return {**fields, 'go_revision': firestore.SERVER_TIMESTAMP}


def legacy_projection_enabled() -> bool:
    """Keep the refresh source current even when HTTP delivery is disabled."""
    return bool(workerd_url())


def _step0_privacy_scope(uid: str) -> bool:
    return not production_session_cohort() or step0_session_cohort_contains(uid)


def _privacy_reference(client, uid):
    return client.collection(PRIVACY_COLLECTION).document(hashlib.sha256(uid.encode()).hexdigest())


def in_privacy_scope(uid: str, *, client=None, transaction=None) -> bool:
    if _step0_privacy_scope(uid):
        return True
    if not legacy_projection_enabled():
        return False
    if client is None:
        from database._client import get_data_plane_firestore_client

        client = get_data_plane_firestore_client()
    row = _privacy_reference(client, uid).get(transaction=transaction, timeout=2, retry=None).to_dict() or {}
    return row.get(GO_BATCH_CUSTODY) is True


def project_legacy_authority(transaction, client, reference, before, patch, merge) -> None:
    key = hashlib.sha256(reference.id.encode()).hexdigest()
    owner = client.collection(PRIVACY_COLLECTION).document(key)
    fields = authority_fields(reference.parent.id, before, patch, merge)
    transaction.set(owner, {**fields, 'go_owner_key': key}, merge=True)


def write_user_with_projection(client, uid: str, patch: dict, *, account_check, merge: bool | None = None) -> None:
    """Keep the legacy user mutation and the Go projection atomic.

    ``account_check(transaction, client, uid)`` raises when the account may not be written. The caller passes it
    because the GPU batch image imports this module and must not import the account fence.
    """
    from database._client import run_transactional
    from database.batch_account_authority import write_account_authority

    user = client.collection('users').document(uid)
    operation_id = uuid4().hex

    @firestore.transactional
    def commit(transaction):
        account_check(transaction, client, uid)
        write_account_authority(transaction, user, patch, operation_id=operation_id, merge=merge, client=client)

    run_transactional(client, commit, transient=True)
    push_owner_privacy(client, uid)


def deletion_fields(exists: bool, data: dict) -> dict:
    status = normalize_account_deletion_status(marker_exists=exists, raw_status=data.get('wipe_status'))
    return {
        'go_deletion_refused': account_deletion_blocks_access(status),
        # A grace-period intent still permits restore. Destructive cleanup starts
        # with an immediate intent or when a worker claims the grace wipe.
        'go_deleting': status in {'pending', 'retrying', 'running', 'failed', 'completed'}
        or data.get('wipe_auth_deleted_at') is not None,
    }


def _send(target: tuple[str, str], body: dict, *, read_timeout: float = 2, answer: bool = False) -> bytes | None:
    """Raise unless workerd took the notice. ``answer`` asks for what it said."""
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2.id_token import fetch_id_token

    url, audience = target
    request = GoogleRequest()
    with request.session as session:

        def auth_request(url, method='GET', body=None, headers=None, timeout=None, **kwargs):
            return request(url, method, body, headers, timeout=2, **kwargs)

        token = fetch_id_token(auth_request, audience)
        with session.post(
            url,
            json={'version': 1, **body},
            headers={'Authorization': f'Bearer {token}'},
            allow_redirects=False,
            timeout=(1, read_timeout),
            stream=True,
        ) as response:
            if answer and response.status_code == 200:
                return response.content
            if response.status_code != 204:
                raise NoticeRejected('privacy notice rejected')


def fence_record_retention(uid: str, conversation_id: str, operation_at: str, version: str, *, action: str) -> None:
    """The operator must receive a positive ack from the existing privacy authority."""
    target = _target()
    if target is None:
        raise RuntimeError('workerd privacy writer required')
    url, audience = target
    _send(
        (url + '/record-retention', audience),
        {
            'uid': uid,
            'conversation_id': conversation_id,
            'operation_at': operation_at,
            'document_version': version,
            'action': action,
        },
    )


def show_late_sound(uid: str, first: float, last: float) -> int:
    """Go's part of ``omi-support-ops late-sound show``: how many sessions it publishes again.

    The marks must say first that their sound may be shown."""
    target = _target()
    if target is None:
        raise RuntimeError('workerd privacy writer required')
    url, audience = target
    body = {'uid': uid, 'first': first, 'last': last}
    said = _send((url + '/show-late-sound', audience), body, read_timeout=30, answer=True)
    if not said:
        raise RuntimeError('workerd did not say what it shows')
    return json.loads(said)['sessions']


class StillInGo(NamedTuple):
    """What Go still has of a recording: the end of the wait of words that a deletion hid, and sound to be shown."""

    until: datetime | None = None
    sound_waits: bool = False


def still_in_go(uid: str, recordings: list[str], first: float, last: float) -> StillInGo:
    """Asks for these recordings, and for hidden words of this time also for any other."""
    target = _target()
    if target is None:
        if workerd_url():
            raise RuntimeError('workerd privacy writer required')
        return StillInGo()  # Nothing is processed in Go here.
    url, audience = target
    body = {'uid': uid, 'recordings': recordings, 'first': first, 'last': last}
    said = json.loads(_send((url + '/hidden-until', audience), body, answer=True) or b'{}')
    until = datetime.fromtimestamp(said['until'], timezone.utc) if said['until'] else None
    return StillInGo(until, bool(said['sound_waits']))


def push_hidden_speech_deletion(uid: str, conversation_ids: list[str]) -> bool:
    """A person deleted these conversations: the words that Go hid from them are never shown again, and are erased."""
    try:
        target = _target()
        if target is None:
            return False
        url, audience = target
        _send(
            (url + '/hidden-delete', audience),
            {'uid': uid, 'conversation_ids': conversation_ids},
            read_timeout=NOTICE_READ_SECONDS,
        )
        return True
    except Exception as error:
        logger.warning('Go hidden speech deletion push failed (%s)', type(error).__name__)
        return False


def account_allows_go(client, uid: str) -> bool:
    """Whether the account itself still allows Go, whatever reason the projection holds.

    A server without ``go_sync_off`` moves an account to E2EE and leaves the old reason behind.
    """
    user = (
        client.collection('users')
        .document(uid)
        .get(field_paths=['data_protection_level', 'migration_status'], timeout=2, retry=None)
    )
    return user.exists and not data_protection_denies(user.to_dict() or {})


def push_owner_privacy(client, uid: str) -> None:
    """Use the current committed revision, even when a later writer won the race."""
    try:
        target = _target()
        if target is None:
            return
        row = _privacy_reference(client, uid).get(timeout=2, retry=None).to_dict() or {}
        if not _step0_privacy_scope(uid) and row.get(GO_BATCH_CUSTODY) is not True:
            return
        revision = row.get('go_revision')
        if revision is None:
            return
        deleting = row.get('blocked') is True or row.get('go_deleting') is True
        restorable = row.get('purging') is True or row.get('go_deletion_refused') is True
        policy = row.get('go_user_refused') is True
        # Cloud sync off alone: workerd takes no new audio, finishes what it accepted and keeps none
        # of it (allowed + purge_staging). A deletion grace period must not end work a restore resumes.
        sync_off = policy and not deleting and row.get('go_sync_off') is True
        if sync_off:
            try:
                sync_off = account_allows_go(client, uid)
            except Exception:
                # A deletion grace period or a cleanup refuses this owner whatever the account says.
                # A later refresh can still add the audio cleanup at this revision.
                if not restorable:
                    raise
        refused = deleting or restorable or (policy and not sync_off)
        staging = {'purge_staging': True} if policy and not deleting and not (sync_off and restorable) else {}
        _send(
            target,
            {
                'uid': uid,
                'revision': revision.rfc3339(),
                'generation': row.get('generation', 0),
                'memo_token': row.get('memo_token') or '',
                'state': 'refused' if refused else 'allowed',
                'deleting': deleting,
                **staging,
            },
            read_timeout=NOTICE_READ_SECONDS,
        )
    except Exception as error:
        logger.warning('Go batch privacy push failed (%s)', type(error).__name__)


def close_conversation(uid: str, conversation_id: str) -> bool:
    """Whether workerd holds no unfinished speech for the conversation and will bind no more to it.

    False also when workerd cannot be asked: the caller keeps the recording and asks again.
    """
    global _close_silent_until
    if go_refuses_id(conversation_id):
        return True
    if time.monotonic() < _close_silent_until:
        return False
    try:
        target = _target()
        if target is None:
            return False
        url, audience = target
        _send((url + '/conversation-close', audience), {'uid': uid, 'conversation_id': conversation_id})
        return True
    except Exception as error:
        if not isinstance(error, NoticeRejected):
            _close_silent_until = time.monotonic() + CLOSE_SILENT_SECONDS
        logger.info('Go batch conversation close waits (%s)', type(error).__name__)
        return False


def push_conversation_deletion(uid: str, conversation_id: str, *, required: bool = False) -> bool:
    # A durable notice for recorded Go custody still requires delivery after cohort handback.
    try:
        if not required and not in_privacy_scope(uid):
            return True
        target = _target()
        if target is not None:
            url, audience = target
            _send(
                (url + '/conversation-delete', audience),
                {'uid': uid, 'conversation_id': conversation_id},
                read_timeout=NOTICE_READ_SECONDS,
            )
        return target is not None or not required
    except Exception as error:
        logger.warning('Go batch conversation deletion push failed (%s)', type(error).__name__)
        return False
