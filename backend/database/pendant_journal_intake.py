"""Intent -> verified original -> stored range + work, shared by both v1 adapters.

There is no positive release response at this stage. The processing owner
promotes verified independent backing after it has determined the source cuts.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from google.cloud import firestore

from database._client import run_transactional
from database.pendant_journal_page import Key, PageConflict, admit, decisions, identity
from utils.batch_pipeline.pendant_journal_archive import Intent, Original
from utils.batch_pipeline.pendant_journal_wire import MAX_BODY, Extent, manifest


class IntakeDenied(ValueError):
    pass


class Intake:
    """Operate within one explicit stage on the caller's current customer data plane.

    authorize(tx, key) must enroll every current privacy/account/entitlement
    dependency in this Firestore transaction. It must never cache an allow.
    A write intent stays outside users/{uid} so a recursive account wipe cannot
    discard the only locator for an in-flight original.
    """

    def __init__(self, client, stage: str, authorize: Callable):
        if stage not in ('prod', 'dev'):
            raise IntakeDenied('unknown data stage')
        self.client = client
        self.stage = stage
        self.authorize = authorize

    def _tx(self, fn):
        return run_transactional(self.client, firestore.transactional(fn), transient=True)

    def _owner(self, key):
        return self.client.collection('pendant_journal_' + self.stage).document(key.owner_key)

    def _refs(self, key, offered):
        owner = self._owner(key)
        mid = manifest(key.source, offered)
        attempt = identity(['pendant-pack/v1', self.stage, key.payload, mid])
        return owner.collection('pages').document(key.id), owner.collection('intents').document(attempt), mid

    def _check(self, tx, key):
        # Owner erasure installs a durable fence here before walking attempted
        # objects. A delayed writer cannot recreate an absent parent authority.
        self.authorize(tx, key)
        row = self._owner(key).get(transaction=tx).to_dict() or {}
        if row.get('generation') != key.generation or row.get('state') != 'open':
            raise IntakeDenied('journal generation is not open')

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

    def prepare(self, key: Key, offered: tuple[Extent, ...], size: int):
        if type(size) is not int or not 0 < size <= MAX_BODY:
            raise IntakeDenied('invalid pack size')
        page, intent, mid = self._refs(key, offered)
        owner = self._owner(key)
        immutable = {
            'schema': 1,
            'key': key.payload,
            'manifest': mid,
            'bytes': size,
            'extents': [asdict(e) for e in offered],
        }

        def prepare(tx):
            self._check(tx, key)
            self._bounds(tx, key, offered)
            states = decisions(key, page.get(transaction=tx).to_dict(), offered)
            if 'missing' not in states:
                return states, None
            prior = intent.get(transaction=tx).to_dict()
            if prior:
                if prior.get('state') != 'pending' or any(prior.get(k) != v for k, v in immutable.items()):
                    raise IntakeDenied('attempt changed or retired')
            else:
                budget = owner.collection('quota').document('pending')
                row = budget.get(transaction=tx).to_dict() or {}
                n, b = row.get('objects', 0), row.get('bytes', 0)
                if type(n) is not int or type(b) is not int or n < 0 or b < 0 or n >= 64 or b + size > 16 * MAX_BODY:
                    raise IntakeDenied('pending-object quota')
                tx.set(budget, {'objects': n + 1, 'bytes': b + size})
                tx.create(intent, {**immutable, 'state': 'pending'})
            return states, Intent(key.owner_key, intent.id)

        return self._tx(prepare)

    def stored(self, key: Key, offered: tuple[Extent, ...], original: Original):
        page, intent, mid = self._refs(key, offered)
        if original.intent != Intent(key.owner_key, intent.id):
            raise PageConflict('original from another intent')
        owner = self._owner(key)

        def commit(tx):
            self._check(tx, key)
            epoch_ref, epoch = self._bounds(tx, key, offered)
            row = intent.get(transaction=tx).to_dict() or {}
            if (
                row.get('key') != key.payload
                or row.get('manifest') != mid
                or row.get('extents') != [asdict(e) for e in offered]
            ):
                raise IntakeDenied('unregistered original')
            previous = page.get(transaction=tx).to_dict()
            evidence = {'bucket': original.bucket, 'generation': original.generation, 'sha256': original.sha256}
            if row.get('state') == 'stored':
                if row.get('original') != evidence:
                    raise IntakeDenied('original generation changed')
                return decisions(key, previous, offered)
            if row.get('state') != 'pending':
                raise IntakeDenied('attempt retired')
            next_page, obligation, states = admit(key, previous, offered, intent.id)
            budget = owner.collection('quota').document('pending')
            quota = budget.get(transaction=tx).to_dict() or {}
            n, b = quota.get('objects'), quota.get('bytes')
            if type(n) is not int or type(b) is not int or n < 1 or b < row['bytes']:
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
            tx.update(intent, {'state': 'stored', 'original': evidence, 'unreferenced': next_page is None})
            tx.set(budget, {'objects': n - 1, 'bytes': b - row['bytes']})
            return states

        return self._tx(commit)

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

    def claim_work(self, key: Key, work_id: str, token: str, now: float, lease: int = 45):
        """Keyed recovery. No release authority, even for an already claimed job."""
        import math
        import re

        if not re.fullmatch('[a-f0-9]{64}', work_id) or not re.fullmatch('[a-f0-9]{32}', token):
            raise IntakeDenied('invalid work identity')
        if not math.isfinite(now) or not 1 <= lease <= 120:
            raise IntakeDenied('invalid work lease')
        ref = self._owner(key).collection('pendant_journal_work').document(work_id)

        def claim(tx):
            self._check(tx, key)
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
        """A process restart can recover raw packets solely from the durable work and pack."""
        from database.batch_pipeline_privacy import privacy_owner_key
        from utils.batch_pipeline.pendant_journal_archive import read_pack

        if key.owner_key != privacy_owner_key(uid):
            raise IntakeDenied('foreign processing owner')
        owner = self._owner(key)

        def lookup(tx):
            self._check(tx, key)
            row = owner.collection('pendant_journal_work').document(claimed['id']).get(transaction=tx).to_dict() or {}
            if row != claimed or row.get('state') != 'claimed' or row.get('key') != key.payload:
                raise IntakeDenied('superseded work')
            record = owner.collection('intents').document(row['pack']).get(transaction=tx).to_dict() or {}
            if record.get('state') != 'stored' or record.get('key') != key.payload:
                raise IntakeDenied('original unavailable')
            return record, row

        record, row = self._tx(lookup)
        original = Original(intent=Intent(key.owner_key, row['pack']), **record['original'])
        inventory = tuple(Extent(**e) for e in record['extents'])
        bodies = read_pack(bucket, uid, original, key.source, inventory)
        wanted = tuple(Extent(**e) for e in row['extents'])
        index = dict(zip(inventory, bodies, strict=True))
        return [(e, index[e]) for e in wanted]

    def fence_owner(self, key: Key, verify_erasure: Callable):
        """Verify the trusted erasure authority in the SAME transaction as disabling writes.

        Keep this marker until the successor generation is explicitly reopened.
        No generic client request is permitted to supply a deletion scope.
        """
        ref = self._owner(key)

        def close(tx):
            verify_erasure(tx, key)
            current = ref.get(transaction=tx).to_dict() or {}
            if current.get('generation') != key.generation:
                raise IntakeDenied('stale erasure')
            if current.get('state') == 'open':
                tx.update(ref, {'state': 'erasing'})
            elif current.get('state') != 'erasing':
                raise IntakeDenied('unknown erasure state')

        return self._tx(close)
