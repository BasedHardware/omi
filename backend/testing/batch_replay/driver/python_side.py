"""Script adapter for the in-memory Python batch simulator."""

from dataclasses import replace
from datetime import datetime
import hashlib
import math
import random
import re
from types import SimpleNamespace
import uuid
from unittest.mock import patch

from config.batch_pipeline import Priority
from config.policy import BatchUnitPolicy
from database import batch_pipeline_intake
from database.batch_pipeline_allowance_hold import IntakeRefusal, OWNERS, release_fence
from database.batch_pipeline_quarantine_recovery import expire_input_in_transaction
from database.batch_pipeline_privacy import BatchPrivacyBlocked, PRIVACY_COLLECTION, privacy_owner_key
from testing.batch_replay.driver.projection import complete_upload, project
from testing.batch_replay.driver.scripted import ReplayInterruption, ScriptActions, admission_duration, work_receipt
from testing.batch_replay.emit.canonical import canonical, seconds
from testing.batch_replay.emit.records import Emitter, compute_operation, decision
from testing.batch_replay.emit.tap import StoreTap, mirror_refresh_tap
from testing.batch_replay.meter.simulator import MeteredStore, SimulatorMeter, in_stage
from testing.batch_replay.recognizer import TimelineRecognizer
from testing.pipeline_sim.clock import VirtualClock
from testing.pipeline_sim.sim import DEFAULT_FLAGS
from testing.pipeline_sim.store import CustomerData
from utils.batch_pipeline import input_retention, scheduler as scheduler_module
from utils.batch_pipeline.allowance_hold import AllowanceHolds
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler, owner_key


def digest(data: bytes):
    return hashlib.sha256(data).hexdigest()


def relative(value):
    if not isinstance(value, str) or not re.fullmatch(r'[+-]\d+(?:\.\d+)?s', value):
        raise ValueError('expected relative script time')
    return float(value[:-1])


class PythonReplay:
    def __init__(self, case, sha, seed, offset, workers):
        self.case = case
        self.capture_epoch = datetime.fromisoformat(case['clock']['epoch'].replace('Z', '+00:00')).timestamp()
        self.clock = VirtualClock(self.capture_epoch + offset)
        self.rng = random.Random(seed)
        self.emitter = Emitter(case['name'], sha, digest(canonical(case['policy'])), self.clock.time)
        self.customer = CustomerData()
        self.cost = SimulatorMeter()
        self.store = MeteredStore(self.customer, namespace='batch_pipeline_test_replay', meter=self.cost)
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
        self.attempted = set()
        self.units = {}
        self.results = {}
        self.paused = set()
        self.inflight = {}
        self.lost_responses = set()
        self.expired_claims = set()
        self.checkpoints = []
        self.actions = ScriptActions(self)
        self.holds = AllowanceHolds(self.tap, self.entitlement)
        for owner in self.owners.values():
            uid = owner['id']
            if not uid.startswith('replay-'):
                raise ValueError('replay requires synthetic owners')
            self.customer.add_user(uid)
            self.customer.client.rows[(PRIVACY_COLLECTION, privacy_owner_key(uid))] = {
                'generation': owner['privacy_generation']
            }

    def token(self):
        return uuid.UUID(int=self.rng.getrandbits(128), version=4).hex

    def entitlement(self, uid, _now, _previous):
        funding = self.funding[uid]
        return str(funding['generation']), not funding['exhausted']

    def publish(self, boundary, kind, subject, owner, disposition, **payload):
        self.emitter.publish([decision(boundary, kind, subject, owner, disposition, **payload)])

    @in_stage('admission')
    def upload(self, ref):
        self.attempted.add(ref)
        upload = self.uploads[ref]
        if upload['mode'] != 'sync_v2' or len(upload['audio']) != 1:
            raise ValueError('unsupported simulator upload mode or audio layout')
        uid = self.owners[upload['owner']]['id']
        conversation = upload['conversation']
        audio = self.audio[upload['audio'][0]]
        capture = self.capture_epoch + relative(upload['capture_at'])
        content = digest(canonical([uid, ref, audio['sha256']]))
        existing = self.bindings.get(ref)
        generation = self.owners[upload['owner']]['privacy_generation']
        funding = self.funding[uid]
        own_key = funding['own_key']
        if funding['exhausted'] and not own_key and (funding['generation'] or 0) <= 0:
            self.publish('intake', 'upload', content, uid, 'retry_503')
            return
        policy = replace(self.policy, provider_reason='byok') if own_key else self.policy
        cap = self.case['policy']['flags']['max_unit_seconds']
        if type(cap) is not int or cap <= 0:
            raise ValueError('invalid replay unit size')
        duration = admission_duration(upload, audio)
        count = math.ceil(duration / cap) if duration else 0
        if not 1 <= count <= 128:
            self.publish('intake', 'upload', content, uid, 'refused_422')
            return
        items = []
        for index in range(count):
            start = index * cap
            end = min(start + cap, duration)
            sid = digest(f'{content}:{index}'.encode())
            item = WorkItem(
                sid,
                uid,
                capture + start,
                f'gs://replay-fixture-staging/{sid}',
                end - start,
                Priority.FRESH,
                conversation_id=conversation,
                privacy_generation=generation,
                capture_time_trust=upload.get('capture_time_trust'),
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
            data_protection_level='standard',
            client_device_id=upload['device'],
            privacy_generation=generation,
        )
        hold = None
        if funding['exhausted'] and not own_key:
            row = self.store.rows.get((OWNERS, owner_key(uid)), {})
            hold = IntakeRefusal(self.clock.now, release_fence(row))
        try:
            outcome = self.actions.admission(
                lambda: batch_pipeline_intake.admit(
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
                        'total_files': 1,
                    },
                    intake_refusal=hold,
                )
            )
        except ReplayInterruption:
            if self.store.rows.get(('intakes', binding.job_id)):
                self.bindings[ref] = binding
            return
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

    @in_stage('compute')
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
        if not recovered and (result.fault == 'fail_retryable_once' or (result.vad and not result.words)):
            worker.fail(sid, lease.token, self.clock.now, quarantine=bool(result.vad and not result.words))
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
        work = work_receipt(sid, result)
        if not worker.complete(work, lease.token, self.clock.now):
            raise ValueError('simulator completion refused current lease')

    def recover_scripted_claims(self, *, wait=False):
        if not self.expired_claims:
            return
        self.workers[0].recover(self.clock.now)
        # Explicit replacement pulls wait for the scheduler's durable retry
        # deadline. The old token is already expired at the script boundary.
        if wait:
            due = [
                row['available_at']
                for sid in self.expired_claims
                if (row := self.store.rows.get(('jobs', sid), {})).get('state') == 'retry'
            ]
            if due and min(due) > self.clock.now:
                self.clock.advance(min(due) - self.clock.now)
                self.workers[0].recover(self.clock.now)

    @in_stage('compute')
    def pump(self, name):
        self.recover_scripted_claims()
        worker = self.workers[(ord(name[-1]) - ord('a')) % len(self.workers)]
        leases = worker.pull(self.clock.now)
        if name in self.paused:
            if name in self.inflight:
                raise ValueError('pump already paused with a lease')
            if leases:
                self.inflight[name] = worker, leases[0]
                self.expired_claims.add(leases[0].item.segment_id)
        else:
            for lease in leases:
                if not self.actions.crash_compute(lease):
                    self.compute(worker, lease)
        return bool(leases)

    @in_stage('compute')
    def drain(self):
        if binding := self.actions.usage_replay:
            self.actions.usage_replay = None
            complete_upload(self, binding)
        for _ in range(1024):
            if entry := self.actions.pending_projection:
                self.actions.pending_projection = None
                project(self, entry)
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
                with self.cost.at('commit'):
                    entry, retry = self.actions.merge(owner['id'], self.clock.now)
                progressed |= retry
                if entry is not None:
                    self.actions.project(entry, project)
                    progressed = True
            if not progressed:
                delayed = self.inflight.pop('delayed', None)
                if delayed is not None:
                    self.compute(*delayed)
                    continue
                retries = [
                    row['available_at'] - self.clock.now
                    for sid in sorted(self.lost_responses | self.expired_claims)
                    if (row := self.store.rows.get(('jobs', sid), {})).get('state') == 'retry'
                    and row['available_at'] > self.clock.now
                ]
                if retries:
                    self.clock.advance(min(retries))
                    continue
                return
        raise ValueError('replay did not quiesce')

    @in_stage('harness')
    def checkpoint(self, step):
        rows = []
        for binding in self.bindings.values():
            row = self.store.rows.get(('content', f'{binding.owner_id}/{binding.content_id}'), {})
            status = (
                'erased'
                if self.customer.blocked(binding.owner_id, (binding.target_conversation_id,))
                else row.get('status', 'erased')
            )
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
                    issued={'job': row['job_id']} if status != 'erased' and row.get('job_id') else {},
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
        elif action == 'pause' and step['at'] in {'before_provider_submit', 'after_pull_claim'}:
            self.paused.add(step['who'])
        elif action == 'resume':
            self.paused.remove(step['who'])
            pending = self.inflight.pop(step['who'], None)
            if pending:
                worker, lease = pending
                row = self.store.rows.get(('jobs', lease.item.segment_id), {})
                if row.get('token') == lease.token or self.customer.blocked(lease.item.owner_id):
                    self.compute(worker, lease)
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
        elif action == 'privacy' and step['op'] == 'delete_conversation':
            binding = self.bindings[step['upload']]
            self.customer.delete_conversation(binding.owner_id, binding.target_conversation_id)
            self.store.purge(binding.owner_id, binding.target_conversation_id)
        elif action == 'entitlement':
            uid = self.owners[step['owner']]['id']
            self.funding[uid].update(generation=step['generation'], exhausted=step['exhausted'])
            self.holds._owner(owner_key(uid), self.clock.now, 100)
        elif action == 'checkpoint':
            self.checkpoint(index)
        elif action != 'advance':
            self.actions.run(step, index)

    def run(self):
        if self.case['clock']['mode'] != 'virtual':
            raise ValueError('Python simulator supports virtual clock cases')
        flags = {
            **DEFAULT_FLAGS,
            'OMI_ENV_STAGE': 'offline',
            # Transcript parity does not need subscription-driven summary
            # bookkeeping. The production encoder would otherwise use its
            # separate Firestore client for the subscription lookup.
            'FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED': 'false',
            'BATCH_ALLOWANCE_PARK_ENABLED': 'true',
            'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED': 'true',
            **{
                key: str(value).lower()
                for key, value in self.case['policy']['flags'].items()
                if key.startswith('BATCH_')
            },
        }
        if cap := self.case['policy']['flags'].get('max_attempts'):
            flags['BATCH_PIPELINE_MAX_ATTEMPTS'] = str(cap)
        with (
            patch.dict('os.environ', flags),
            patch.object(scheduler_module, 'uuid', SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=self.token()))),
            patch.object(batch_pipeline_intake, 'time', self.clock.module()),
            patch.object(input_retention, 'STAGING_BUCKET', 'replay-fixture-staging'),
            mirror_refresh_tap(self.tap),
            self.cost.watch_documents(self.customer.client),
        ):
            for index, step in enumerate(self.case['script']):
                self.step(index, step)
            self.checkpoint(len(self.case['script']))
        return self
