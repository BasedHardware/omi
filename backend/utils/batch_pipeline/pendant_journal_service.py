"""Authenticated production composition of range intake on the current customer plane.

An epoch is allocated only by an explicit v1 registration. An existing epoch
can replay after enrollment stops. Every storage/worker transaction verifies
the current paid period and private-recording consent on the live user row.
"""

import time

from config.batch_pipeline_pendant_journal import batch_bucket_name, elected, stage_name
from config.go_batch import session_bucket_contains
from database.pendant_journal_intake import owners
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key, read_batch_owner_snapshot
from database.pendant_journal_intake import Intake, IntakeDenied
from database.pendant_journal_page import Key, identity
from models.users import Subscription, SubscriptionStatus
from utils.batch_pipeline import pendant_journal_shadow as shadow


def authority(client, tx, uid, generation):
    from utils.subscription import is_paid_plan

    rows = {}
    gen = read_batch_owner_snapshot(
        client, tx, uid, conversation_ids=(), expected_generation=generation, snapshots=rows, read_budget=None
    )
    user = rows['user']
    sub = user.get('subscription')
    if (
        user.get('private_cloud_sync_enabled') is not True
        or user.get('store_recording_permission') is not True
        or user.get('data_protection_level') not in ('standard', 'enhanced')
        or not isinstance(sub, dict)
    ):
        raise IntakeDenied('private funded archive unavailable')
    plan = Subscription.model_validate(sub)
    if (
        plan.status != SubscriptionStatus.active
        or not is_paid_plan(plan.plan)
        or (plan.current_period_end or 0) <= time.time()
    ):
        raise IntakeDenied('paid period unavailable')
    return gen


def python_owner_pin(client, tx, uid) -> bool:
    """True only for an owner with no Go custody. The durable pin decides, never the current percent.

    One owner-document point read inside the caller's transaction (the batch pipeline owner row).
    """
    from types import SimpleNamespace

    from database.batch_engine_pin import InvalidEnginePin, owner_reference, read_pin
    from utils.sync.stage import current_stage

    ref = owner_reference(SimpleNamespace(client=client, namespace=f'batch_pipeline_{current_stage()}'), uid)
    try:
        return read_pin(ref.get(transaction=tx).to_dict() or {}).engine == 'python'
    except InvalidEnginePin:
        return False


def repository(uid, client=None, *, on_work=None, serving=False):
    client = get_data_plane_firestore_client() if client is None else client

    def authorize(tx, key):
        if serving and session_bucket_contains(uid):
            # An owner who entered the Go Batch cohort after enrolling: the worker could never admit
            # a new range, so it is held (409) and the client keeps its copy; no STORED receipt.
            raise IntakeDenied('go batch owner')
        if serving:
            # One extra owner-document read per stored range: an owner pinned to_go, go or to_python
            # never stores a journal range in Python, whatever the percent says.
            if not python_owner_pin(client, tx, uid):
                raise IntakeDenied('go batch owner')
        if (
            privacy_owner_key(uid) != key.owner_key
            or authority(client, tx, uid, key.generation >> 24) != key.generation >> 24
        ):
            raise IntakeDenied('owner or generation mismatch')

    return Intake(client, stage_name(), authorize, processing_owner=uid, on_work=on_work)


def capability(uid, source=None, *, client=None):
    if source is not None and not elected(uid):
        raise IntakeDenied('new enrollment disabled')
    if source is not None and session_bucket_contains(uid):
        # Go Batch owners cannot complete a journal claim's fenced batch receipt.
        raise IntakeDenied('go batch owner')
    if source is not None:
        from database.pendant_journal_erasure import qualify_bucket
        from utils.other.storage import get_private_cloud_sync_bucket

        from utils.other.local_storage import create_storage_client

        batch_bucket = batch_bucket_name()
        if not batch_bucket:
            raise IntakeDenied('batch staging unavailable')
        qualify_bucket(get_private_cloud_sync_bucket())
        qualify_bucket(create_storage_client().bucket(batch_bucket))
    repo = repository(uid, client)
    owner_key = privacy_owner_key(uid)

    def lookup(tx):
        privacy = authority(repo.client, tx, uid, None)
        root = owners(repo.client, repo.stage).document(owner_key)
        snapshot = root.get(transaction=tx)
        owner = snapshot.to_dict() or {}
        # One extra owner-document read per capability call: a pinned owner can neither enroll nor be told it is enabled.
        pinned = not python_owner_pin(repo.client, tx, uid)
        if source is not None and pinned:
            raise IntakeDenied('go batch owner')
        generation = max(privacy << 24, owner.get('generation', 0))
        if generation >= 2**53 or generation >> 24 != privacy:
            raise IntakeDenied('invalid owner generation')
        if owner and owner.get('state') not in ('open', 'erased'):
            raise IntakeDenied('owner closed')
        if owner.get('state') == 'open' and owner.get('generation') != generation:
            raise IntakeDenied('previous generation requires purge')
        result = {'owner': uid, 'version': 1, 'generation': generation, 'cloud_audio': True, 'release': False}
        if source is None:
            return {
                **result,
                'replay': owner.get('state') == 'open',
                'enabled': elected(uid) and not session_bucket_contains(uid) and not pinned,
            }
        key = Key(owner_key, source, generation, 0)
        epoch = root.collection('epochs').document(identity(key.payload[:-1]))
        row = epoch.get(transaction=tx).to_dict()
        if row is None:
            now = snapshot.read_time.timestamp()
            recent = [t for t in owner.get('registrations', []) if t > now - 60]
            if len(recent) >= 8:
                raise IntakeDenied('registration capacity')
            tx.set(root, {'generation': generation, 'state': 'open', 'registrations': [*recent, now]}, merge=True)
            tx.create(epoch, {'key': key.payload[:-1], 'frontier': 0, 'registered_at': now})
        elif row.get('key') != key.payload[:-1] or row.get('exclusive') is not None:
            raise IntakeDenied('closed epoch')
        return {**result, 'enabled': True, 'replay': True, 'device': source.device, 'epoch': source.epoch}

    return repo.transaction(lookup)


def dispatch(uid, body, transport, *, on_work=None):
    from utils.other.storage import get_private_cloud_sync_bucket
    from utils.batch_pipeline.pendant_journal_transport import handle

    # An epoch registered before enrollment closed, or before the owner joined Go Batch, is
    # held (409) rather than served: the phone keeps its original and nothing is admitted.
    if not elected(uid):
        raise IntakeDenied('enrollment disabled')
    if session_bucket_contains(uid):
        raise IntakeDenied('go batch owner')
    return handle(
        repository(uid, on_work=on_work, serving=True),
        get_private_cloud_sync_bucket(),
        uid,
        body,
        opus320=True,
        observe=lambda proof, count: shadow.ranges(transport, proof, count),
    )
