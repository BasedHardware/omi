"""Intent -> verified original -> stored range + work, shared by both v1 adapters.

There is no positive release response at this stage. The processing owner
promotes verified independent backing after it has determined the source cuts.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from google.cloud import firestore

from database._client import run_transactional
from database import pendant_journal_reads
from utils.batch_pipeline.artifact_reads import status_read_budget
from database.pendant_journal_page import IntakeDenied as IntakeDenied
from database.pendant_journal_reservations import active_reservations, prepare_upload
from database.pendant_journal_page import Key, PageConflict, admit, decisions, identity
from utils.batch_pipeline.pendant_journal_archive import Original
from utils.batch_pipeline.pendant_journal_wire import Extent, manifest


def owners(client, stage):
    return client.collection('pendant_journal_' + stage)


def dispatch_queue(client, stage):
    return client.collection('pendant_journal_dispatch_' + stage)


def erasure_queue(client, stage):
    return client.collection('pendant_journal_erasures_' + stage)


def check_journal_generation(client, transaction, owner_id, generation):
    """Refuse a journal-admitted batch item once its owner's journal generation is no longer open.

    Non-journal items (generation None) read nothing. Every fence that settles a refused
    batch item (artifact reads, recovery quarantine, projection privacy) uses this check, so
    a journal revocation that leaves the account privacy row unchanged still settles the item.
    """
    from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
    from config.batch_pipeline_pendant_journal import stage_name

    if generation is None:
        return None
    root = owners(client, stage_name()).document(privacy_owner_key(owner_id))
    # This fence can be the last read while flushing a status-poll redrive.
    budget = status_read_budget.get()
    options = {'timeout': budget.timeout(10), 'retry': None} if budget is not None else {}
    state = root.get(transaction=transaction, **options).to_dict() or {}
    if state.get('generation') != generation or state.get('state') != 'open':
        raise BatchPrivacyBlocked('recording_privacy_changed')
    return root


def artifact_owner(store, transaction, item):
    """Admitted batch items carry their original generation through worker reads and writes."""
    generation = getattr(item, 'journal_generation', None)
    if generation is None:
        return None
    return check_journal_generation(store.client, transaction, item.owner_id, generation)


class Intake:
    """Operate within one explicit stage on the caller's current customer data plane.

    authorize(tx, key) must enroll every current privacy/account/entitlement
    dependency in this Firestore transaction. It must never cache an allow.
    A write intent stays outside users/{uid} so a recursive account wipe cannot
    discard the only locator for an in-flight original.
    """

    def __init__(self, client, stage: str, authorize: Callable, *, processing_owner: str | None = None, on_work=None):
        if stage not in ('prod', 'dev'):
            raise IntakeDenied('unknown data stage')
        self.client = client
        self.stage = stage
        self.authorize = authorize
        self.processing_owner = processing_owner
        self.on_work = on_work

    def _tx(self, fn):
        return run_transactional(self.client, firestore.transactional(fn), transient=True)

    def _owner(self, key):
        return owners(self.client, self.stage).document(key.owner_key)

    def _refs(self, key, offered):
        owner = self._owner(key)
        mid = manifest(key.source, offered)
        attempt = identity(['pendant-pack/v1', self.stage, key.payload, mid])
        return owner.collection('pages').document(key.id), owner.collection('intents').document(attempt), mid

    def _check(self, tx, key):
        # Owner erasure installs a durable fence here before walking attempted
        # objects. A delayed writer cannot recreate an absent parent authority.
        self.authorize(tx, key)
        return self._open_generation(tx, key)

    def check_settlement(self, tx, uid, key):
        """Accounting only, inside publication_fence. No authority to read or admit audio."""
        from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key

        if uid != self.processing_owner or privacy_owner_key(uid) != key.owner_key:
            raise IntakeDenied('journal owner mismatch')
        ref = self.client.collection(PRIVACY_COLLECTION).document(key.owner_key)
        privacy = ref.get(transaction=tx).to_dict() or {}
        if privacy.get('blocked') or privacy.get('purging') or privacy.get('generation', 0) != key.generation >> 24:
            raise IntakeDenied('privacy generation changed')
        return self._open_generation(tx, key)

    def _open_generation(self, tx, key):
        snapshot = self._owner(key).get(transaction=tx)
        row = snapshot.to_dict() or {}
        if row.get('generation') != key.generation or row.get('state') != 'open':
            raise IntakeDenied('journal generation is not open')
        return snapshot

    # Serving adapters share exactly the base contract's transaction retry and owner fence.
    transaction = _tx
    owner_ref = _owner
    check_owner = _check

    def _bounds(self, tx, key, offered):
        ref = self._owner(key).collection('epochs').document(identity(key.payload[:-1]))
        epoch = ref.get(transaction=tx).to_dict()
        if not epoch or epoch.get('key') != key.payload[:-1] or type(epoch.get('frontier')) is not int:
            raise IntakeDenied('unknown capture epoch')
        end = epoch.get('exclusive')
        if end is not None and (type(end) is not int or any(leaf.end > end for leaf in offered)):
            raise IntakeDenied('audio after terminal ordinal')
        return ref, epoch

    def offer(self, key: Key, offered: tuple[Extent, ...]):
        page, _, _ = self._refs(key, offered)

        def lookup(tx):
            self._check(tx, key)
            self._bounds(tx, key, offered)
            return decisions(key, page.get(transaction=tx).to_dict(), offered)

        return self._tx(lookup)

    def prepare(self, key: Key, offered: tuple[Extent, ...], size: int, bucket):
        return prepare_upload(self, key, offered, size, bucket)

    def stored(self, key: Key, offered: tuple[Extent, ...], original: Original):
        page, intent, mid = self._refs(key, offered)
        if original.intent.owner_key != key.owner_key:
            raise PageConflict('original from another intent')
        owner = self._owner(key)

        def commit(tx):
            self._check(tx, key)
            epoch_ref, epoch = self._bounds(tx, key, offered)
            row = intent.get(transaction=tx).to_dict() or {}
            if (
                row.get('object') != original.intent.attempt
                or row.get('bucket') != original.bucket
                or row.get('key') != key.payload
                or row.get('manifest') != mid
                or row.get('extents') != [asdict(e) for e in offered]
            ):
                raise IntakeDenied('unregistered original')
            previous = page.get(transaction=tx).to_dict()
            evidence = {'bucket': original.bucket, 'generation': original.generation, 'sha256': original.sha256}
            if row.get('state') == 'stored':
                if row.get('original') != evidence:
                    raise IntakeDenied('original generation changed')
                return decisions(key, previous, offered), None
            if row.get('state') != 'pending':
                raise IntakeDenied('attempt retired')
            next_page, obligation, states = admit(key, previous, offered, intent.id)
            budget = owner.collection('quota').document('pending')
            active = active_reservations(budget.get(transaction=tx))
            slot = active.pop(intent.id, {})
            if slot.get('object') != original.intent.attempt or slot.get('size') != row['bytes']:
                raise IntakeDenied('reservation missing')
            # Even a losing race still has a real original: retain its intent,
            # exact generation and cleanup obligation until erasure completes.
            if (next_page is None) != (obligation is None):
                raise IntakeDenied('coverage and processing obligation disagree')
            if next_page is not None and obligation is not None:
                frontier = max(e['start'] + e['count'] for e in obligation['extents'])
                if frontier > epoch['frontier']:
                    tx.update(epoch_ref, {'frontier': frontier})
                tx.set(page, next_page)
                tx.create(owner.collection('pendant_journal_work').document(obligation['id']), obligation)
                if self.processing_owner is not None:
                    queue = dispatch_queue(self.client, self.stage).document(obligation['id'])
                    tx.create(
                        queue,
                        {
                            'uid': self.processing_owner,
                            'key': key.payload,
                            'available': 0,
                            'registered_at': epoch['registered_at'],
                        },
                    )
            tx.update(intent, {'state': 'stored', 'original': evidence, 'unreferenced': next_page is None})
            tx.set(budget, {'active': active})
            return states, obligation['id'] if obligation is not None else None

        states, work = self._tx(commit)
        if work and self.on_work is not None:
            self.on_work(work)
        return states

    def end(self, key: Key, exclusive: int):
        if type(exclusive) is not int or not 0 <= exclusive <= 2**53 - 1:
            raise IntakeDenied('invalid End')

        def record_end(tx):
            self._check(tx, key)
            ref, epoch = self._bounds(tx, key, ())
            if exclusive < epoch['frontier'] or epoch.get('exclusive') not in (None, exclusive):
                raise IntakeDenied('conflicting End')
            if epoch.get('exclusive') is None:
                tx.update(ref, {'exclusive': exclusive})
            return exclusive

        return self._tx(record_end)

    def claim_work(self, key: Key, work_id: str, token: str, lease: int = 45):
        """Keyed recovery. No release authority, even for an already claimed job."""
        import re

        if not re.fullmatch('[a-f0-9]{64}', work_id) or not re.fullmatch('[a-f0-9]{32}', token):
            raise IntakeDenied('invalid work identity')
        if type(lease) is not int or not 1 <= lease <= 120:
            raise IntakeDenied('invalid work lease')
        ref = self._owner(key).collection('pendant_journal_work').document(work_id)

        def claim(tx):
            now = self._check(tx, key).read_time.timestamp()
            data = ref.get(transaction=tx).to_dict() or {}
            if data.get('key') != key.payload or data.get('id') != work_id:
                raise IntakeDenied('unknown work')
            if data.get('state') == 'claimed' and data.get('until', 0) > now:
                return data if data.get('token') == token else None
            if data.get('state') not in ('claimed', 'ready'):
                return None
            changes = {'state': 'claimed', 'token': token, 'until': now + lease}
            tx.update(ref, changes)
            return {**data, **changes}

        return self._tx(claim)

    def read_for_processing(self, bucket, uid, key: Key, claimed: dict):
        return pendant_journal_reads.read_for_processing(self, bucket, uid, key, claimed)

    def fence_owner(self, key: Key, verify_erasure: Callable) -> bool:
        return pendant_journal_reads.fence_owner(self, key, verify_erasure)
