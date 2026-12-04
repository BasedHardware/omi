"""Script adapter for the in-memory Python batch simulator."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import hashlib
import random
import re
from types import SimpleNamespace
import uuid
from unittest.mock import patch

from config.batch_pipeline import Priority
from config.policy import BatchUnitPolicy, ProjectionPolicy
from database import batch_pipeline_intake
from database.batch_pipeline_allowance_hold import IntakeRefusal, OWNERS, release_fence
from database.batch_pipeline_quarantine_recovery import expire_input_in_transaction
from database.batch_pipeline_privacy import BatchPrivacyBlocked, PRIVACY_COLLECTION, privacy_owner_key
from testing.batch_replay.emit.canonical import canonical, seconds, transcript_digest
from testing.batch_replay.emit.records import Emitter, compute_operation, decision
from testing.batch_replay.emit.tap import StoreTap, mirror_refresh_tap
from testing.batch_replay.recognizer import TimelineRecognizer
from testing.pipeline_sim.clock import VirtualClock
from testing.pipeline_sim.sim import DEFAULT_FLAGS
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline import scheduler as scheduler_module
from utils.batch_pipeline.allowance_hold import AllowanceHolds
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.projection import build_incoming
from utils.batch_pipeline.projection_parts import split_result
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.sync.assignment import assign_in_transaction

DIGEST_SECRET = b'omi-batch-replay-v1-synthetic'


def digest(data: bytes):
    return hashlib.sha256(data).hexdigest()


def relative(value):
    if not isinstance(value, str) or not re.fullmatch(r'[+-]\d+(?:\.\d+)?s', value):
        raise ValueError('expected relative script time')
    return float(value[:-1])


def driveable(case):
    actions = {'upload', 'drain', 'pump', 'pause', 'resume', 'privacy', 'entitlement', 'checkpoint', 'advance'}
    return (
        case['clock']['mode'] == 'virtual'
        and all(upload['mode'] == 'sync_v2' and len(upload['audio']) == 1 for upload in case['uploads'])
        and all(
            step['do'] in actions
            and (step['do'] != 'pause' or step['at'] == 'before_provider_submit')
            and (step['do'] != 'privacy' or step['op'] == 'purge')
            for step in case['script']
        )
    )


class PythonReplay:
    def __init__(self, case, sha, seed, offset, workers):
        self.case = case
        self.clock = VirtualClock(
            datetime.fromisoformat(case['clock']['epoch'].replace('Z', '+00:00')).timestamp() + offset
        )
        self.rng = random.Random(seed)
        self.emitter = Emitter(case['name'], sha, digest(canonical(case['policy'])), self.clock.time)
        self.customer = CustomerData()
        self.store = SimStore(self.customer, namespace='batch_pipeline_test_replay')
        self.tap = StoreTap(self.store, self.emitter, lookup=lambda table, key: self.store.rows.get((table, key)))
        self.workers = [Scheduler(self.tap, worker_id=self.token()) for _ in range(workers)]
        self.merge = OrderedMerge(self.tap, head_wait_seconds=30, catch_up_depth=0)
        self.recognizer = TimelineRecognizer(case['recognizer'])
        self.policy = BatchUnitPolicy.from_dict(case['policy']['batch_unit_policy'])
        self.owners = {owner['ref']: owner for owner in case['owners']}
        self.funding = {owner['id']: dict(owner['funding']) for owner in case['owners']}
        self.uploads = {upload['ref']: upload for upload in case['uploads']}
        self.audio = {audio['ref']: audio for audio in case['audio']}
        self.bindings = {}
        self.units = {}
        self.results = {}
        self.paused = set()
        self.inflight = {}
        self.lost_responses = set()
        self.checkpoints = []
        self.holds = AllowanceHolds(self.tap, self.entitlement)
        for owner in self.owners.values():
            uid = owner['id']
            if not uid.startswith('replay-'):
                raise ValueError('replay requires synthetic owners')
            self.customer.add_user(uid)
            self.customer.client.rows[(PRIVACY_COLLECTION, privacy_owner_key(uid))] = {
                'generation': owner['privacy_generation']
            }
        for upload in self.uploads.values():
            self.customer.add_conversation(self.owners[upload['owner']]['id'], upload['conversation'])

    def token(self):
        return uuid.UUID(int=self.rng.getrandbits(128), version=4).hex

    def entitlement(self, uid, _now, _previous):
        funding = self.funding[uid]
        return str(funding['generation']), not funding['exhausted']

    def publish(self, boundary, kind, subject, owner, disposition, **payload):
        self.emitter.publish([decision(boundary, kind, subject, owner, disposition, **payload)])

    def upload(self, ref):
        upload = self.uploads[ref]
        if upload['mode'] != 'sync_v2' or len(upload['audio']) != 1:
            raise ValueError('unsupported simulator upload mode or audio layout')
        uid = self.owners[upload['owner']]['id']
        conversation = upload['conversation']
        audio = self.audio[upload['audio'][0]]
        capture = self.clock.start + relative(upload['capture_at'])
        content = digest(canonical([uid, ref, audio['sha256']]))
        existing = self.bindings.get(ref)
        generation = self.owners[upload['owner']]['privacy_generation']
        funding = self.funding[uid]
        own_key = funding['own_key']
        policy = replace(self.policy, provider_reason='byok') if own_key else self.policy
        cap = self.case['policy']['flags']['max_unit_seconds']
        if type(cap) is not int or cap <= 0:
            raise ValueError('invalid replay unit size')
        count = int((audio['seconds'] + cap - 1) // cap)
        if not 1 <= count <= 128:
            raise ValueError('invalid number of replay units')
        items = []
        for index in range(count):
            start = index * cap
            end = min(start + cap, audio['seconds'])
            sid = digest(f'{content}:{index}'.encode())
            item = WorkItem(
                sid,
                uid,
                capture + start,
                f'sim://audio/{sid}',
                end - start,
                Priority.FRESH,
                conversation_id=conversation,
                privacy_generation=generation,
                requires_compute_admission=not own_key,
            )
            self.units[sid] = (ref, start, end, audio)
            items.append(item)
        binding = ProjectionBinding(
            uid,
            existing.job_id if existing else self.token(),
            content,
            tuple(item.segment_id for item in items),
            target_conversation_id=conversation,
            privacy_generation=generation,
        )
        hold = None
        if funding['exhausted'] and not own_key:
            row = self.store.rows.get((OWNERS, owner_key(uid)), {})
            hold = IntakeRefusal(self.clock.now, release_fence(row))
        try:
            outcome = batch_pipeline_intake.admit(
                self.tap,
                items,
                binding,
                self.clock.now,
                namespace=self.store.namespace,
                policy=policy,
                intake={
                    'owner_id': uid,
                    'content_id': content,
                    'segment_ids': list(binding.segment_ids),
                    'lane': 'fresh',
                },
                intake_refusal=hold,
            )
        except BatchPrivacyBlocked:
            self.publish(
                'privacy_refusal', 'owner', uid, uid, 'refused', shared={'generation': generation, 'scope': 'owner'}
            )
            return
        if outcome['outcome'] != 'batch':
            raise ValueError('unexpected simulator admission outcome')
        if existing:
            self.publish(
                'intake',
                'upload',
                content,
                uid,
                'cache_hit',
                issued={'job': outcome['job_id']},
                shared={'sibling_count': len(existing.segment_ids), 'ledger_outcome': 'reused'},
            )
        self.bindings[ref] = binding

    def compute(self, worker, lease):
        item = lease.item
        sid = item.segment_id
        ref, start, end, audio = self.units[sid]
        uid = item.owner_id
        if self.customer.blocked(uid, (item.conversation_id,), item.privacy_generation):
            self.publish(
                'privacy_refusal',
                'unit',
                sid,
                uid,
                'refused',
                shared={'generation': item.privacy_generation, 'scope': 'owner'},
            )
            return
        service = 'byok' if self.funding[uid]['own_key'] else 'parakeet'
        recovered = sid in self.results
        result = self.results[sid] if recovered else self.recognizer.recognize(ref, start, end, audio)
        operation = compute_operation(service, recovered)
        if operation and result.vad and (not recovered or sid in self.lost_responses):
            self.publish(
                'recovery',
                'unit',
                sid,
                uid,
                'recovered' if recovered else 'prepared',
                shared={'intent_state': 'settled' if recovered else 'prepared', 'service': service},
                issued={'intent': sid},
                external=[
                    {
                        'op': operation,
                        'service': service,
                        'identity': sid,
                        'audio_s': seconds(end - start),
                        'interval': [seconds(start), seconds(end)],
                        'target': sid,
                    }
                ],
            )
        if not recovered and result.fault == 'fail_retryable_once':
            worker.fail(sid, lease.token, self.clock.now)
            return
        self.results[sid] = result
        if not recovered and result.fault == 'lose_response_once':
            self.lost_responses.add(sid)
            return
        self.lost_responses.discard(sid)
        if not recovered and result.fault == 'delay_once':
            self.inflight['delayed'] = (worker, lease)
            return
        if item.requires_compute_admission:

            def authorize(tx):
                job = tx.get('jobs', sid)
                job['compute_admission_token'] = lease.token
                tx.put('jobs', sid, job)

            self.tap.run(authorize)
        work = WorkResult(sid, f'sim://result/{sid}', 'success' if result.words else 'silence')
        if not worker.complete(work, lease.token, self.clock.now):
            raise ValueError('simulator completion refused current lease')

    def pump(self, name):
        worker = self.workers[(ord(name[-1]) - ord('a')) % len(self.workers)]
        leases = worker.pull(self.clock.now)
        if name in self.paused:
            if name in self.inflight:
                raise ValueError('pump already paused with a lease')
            if leases:
                self.inflight[name] = worker, leases[0]
        else:
            for lease in leases:
                self.compute(worker, lease)
        return bool(leases)

    def project(self, entry):
        sid = entry['segment_id']
        job = self.store.rows['jobs', sid]
        binding = self.bindings[self.units[sid][0]]
        result = self.results[sid]
        speech = sum(span['end'] - span['start'] for span in result.vad)
        item = WorkItem.from_dict(job)
        payload = {
            'words': [
                {'word': word['text'], 'timestamp': [word['start'], word['end']], 'speaker': word.get('speaker')}
                for word in result.words
            ],
            'speech_spans': result.vad,
            'speech_seconds': speech,
            'audio_seconds': item.duration_seconds,
            'language': result.language,
            'diarization': {'turns': result.turns},
        }
        parts = {}
        edits = []
        if result.words:
            for part, part_payload in split_result(item, payload):
                if not part_payload['words']:
                    continue
                incoming = build_incoming(
                    part,
                    binding,
                    part_payload,
                    batch_segment_id=sid,
                    policy=ProjectionPolicy(authoritative_labels=True),
                )
                client = self.customer.client
                user = client.collection('users').document(binding.owner_id)
                target = user.collection('conversations').document(binding.target_conversation_id)
                # The corpus supplies a target ref, not a stored conversation
                # image. Seed its first bounded assignment from the real builder.
                # Subsequent parts run the real transaction body against it.
                if 'started_at' not in (target.get().to_dict() or {}):
                    client.rows[target.path] = {**deepcopy(incoming), 'id': target.id, 'transcript_segments': []}
                transaction = client.transaction()
                assigned, _, _ = assign_in_transaction(
                    transaction,
                    user,
                    incoming,
                    target_id=target.id,
                    decode=deepcopy,
                    encode=deepcopy,
                    invalidate=lambda _row: None,
                )
                client.transactions.clear()
                part_id = part.segment_id
                parts[part_id] = True
                fields = set()
                for path, values in [*transaction.sets, *transaction.updates, *transaction.creates]:
                    if len(path) == 4 and path[2] == 'conversations' and path[-1] == assigned.get('id'):
                        fields.update(values)
                upload_start = item.capture_at - self.units[sid][1]
                offset = assigned['started_at'].timestamp() - upload_start
                segments = [
                    {**segment, 'start': segment['start'] + offset, 'end': segment['end'] + offset}
                    for segment in assigned.get('transcript_segments', ())
                ]
                edits.append(
                    {
                        'conversation': assigned['id'],
                        'op': 'append_parts',
                        'units': [sid],
                        'parts': [part_id],
                        'fields_set': sorted(fields),
                        'status_values': [assigned['status']] if 'status' in fields and assigned.get('status') else [],
                        'transcript': transcript_digest(DIGEST_SECRET, binding.owner_id, segments),
                        'speech_s': seconds(part_payload['speech_seconds']),
                    }
                )
        self.store.mutate(
            'results',
            sid,
            lambda row: row.update(
                projection_state='persisted',
                projection_parts=parts,
            ),
        )
        self.tap.refresh(self.tap.namespace, [('results', sid)])
        self.store.mutate(
            'results',
            sid,
            lambda row: row.update(
                projection_state='completed',
                projection={'state': 'completed', 'speech_seconds': speech},
            ),
        )
        self.tap.refresh(self.tap.namespace, [('results', sid)])
        for edit in edits:
            self.publish(
                'projection_part',
                'unit',
                sid,
                binding.owner_id,
                'appended',
                edit=edit,
                shared={'part_ids': edit['parts']},
            )
        siblings = [self.store.rows.get(('results', segment), {}) for segment in binding.segment_ids]
        if not all(row.get('projection_state') == 'completed' for row in siblings):
            return
        key = f'{binding.owner_id}/{binding.content_id}'
        charged = sum(row['projection']['speech_seconds'] for row in siblings)
        self.store.mutate('content', key, lambda row: row.update(status='completed', usage_committed_seconds=charged))
        self.tap.refresh(self.tap.namespace, [('content', key)])

    def drain(self):
        for _ in range(1024):
            progressed = bool(self.workers[0].recover(self.clock.now))
            for sid in self.store.allowance_page(None, None, 100):
                progressed |= self.tap.run(
                    lambda tx: expire_input_in_transaction(tx, tx.get('jobs', sid), self.clock.now)
                )
            for index in range(len(self.workers)):
                name = 'pump_' + chr(ord('a') + index)
                if name not in self.paused:
                    progressed |= self.pump(name)
            for owner in self.owners.values():
                entry = self.merge.commit_next(owner['id'], self.clock.now)
                if entry is not None:
                    self.project(entry)
                    progressed = True
            if not progressed:
                delayed = self.inflight.pop('delayed', None)
                if delayed is not None:
                    self.compute(*delayed)
                    continue
                # A lost reply has a persisted receipt. Once the script has
                # passed lease expiry, wait out the scheduler's retry delay.
                retries = [
                    row['available_at'] - self.clock.now
                    for sid in sorted(self.lost_responses)
                    if (row := self.store.rows.get(('jobs', sid), {})).get('state') == 'retry'
                    and row['available_at'] > self.clock.now
                ]
                if retries:
                    self.clock.advance(min(retries))
                    continue
                return
        raise ValueError('replay did not quiesce')

    def checkpoint(self, step):
        rows = []
        for binding in self.bindings.values():
            row = self.store.rows.get(('content', f'{binding.owner_id}/{binding.content_id}'), {})
            status = row.get('status', 'erased')
            rows.append(
                decision(
                    'status_view',
                    'upload',
                    binding.content_id,
                    binding.owner_id,
                    status,
                    shared={
                        'status': status,
                        'poll_class': 'retry' if status == 'processing' else 'terminal',
                        'checkpoint': str(step),
                    },
                    issued={'job': row['job_id']} if row.get('job_id') else {},
                )
            )
        for row in rows:
            row['key']['seq'] = (1 << 32) + step
        self.emitter.publish(rows)
        self.checkpoints.append({'step': step, 'records': len(self.emitter.records)})

    def step(self, index, step):
        action = step['do']
        if 'at' in step and action in {'upload', 'advance'}:
            self.clock.advance(self.clock.start + relative(step['at']) - self.clock.now)
        if action == 'upload':
            self.upload(step['upload'])
        elif action == 'drain':
            self.drain()
        elif action == 'pump':
            self.pump(step['who'])
        elif action == 'pause' and step['at'] == 'before_provider_submit':
            self.paused.add(step['who'])
        elif action == 'resume':
            self.paused.remove(step['who'])
            pending = self.inflight.pop(step['who'], None)
            if pending:
                self.compute(*pending)
        elif action == 'privacy' and step['op'] == 'purge':
            uid = self.owners[step['owner']]['id']
            self.customer.block_privacy(uid)
            addresses = [key for key, row in self.store.rows.items() if row.get('owner_id') == uid]
            self.store.purge(uid)
            for address in addresses:
                if address in self.tap.known:
                    self.tap.refresh(self.tap.namespace, [address])
            generation = self.customer.client.rows[(PRIVACY_COLLECTION, privacy_owner_key(uid))]['generation']
            self.publish('purge', 'owner', uid, uid, 'purged', shared={'generation': generation, 'scope': 'owner'})
        elif action == 'entitlement':
            uid = self.owners[step['owner']]['id']
            self.funding[uid].update(generation=step['generation'], exhausted=step['exhausted'])
            self.holds._owner(owner_key(uid), self.clock.now, 100)
        elif action == 'checkpoint':
            self.checkpoint(index)
        elif action != 'advance':
            raise ValueError('unsupported replay script action')

    def run(self):
        if self.case['clock']['mode'] != 'virtual':
            raise ValueError('Python simulator supports virtual clock cases')
        flags = {
            **DEFAULT_FLAGS,
            'OMI_ENV_STAGE': 'offline',
            'BATCH_ALLOWANCE_PARK_ENABLED': 'true',
            'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED': 'true',
            **{
                key: str(value).lower()
                for key, value in self.case['policy']['flags'].items()
                if key.startswith('BATCH_')
            },
        }
        with (
            patch.dict('os.environ', flags),
            patch.object(scheduler_module, 'uuid', SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=self.token()))),
            patch.object(batch_pipeline_intake, 'time', self.clock.module()),
            mirror_refresh_tap(self.tap),
        ):
            for index, step in enumerate(self.case['script']):
                self.step(index, step)
            self.checkpoint(len(self.case['script']))
        return self
