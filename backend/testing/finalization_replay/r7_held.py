"""Drive one fresh sync assignment and its original enrichment obligation."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from selectors import DefaultSelector, EVENT_READ
import subprocess
from tempfile import TemporaryFile
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx

from database import users
from database.outbox_firestore import FirestoreEnrichmentOutbox
from models.conversation import CreateConversation
from models.finalization_owner import CUSTODY_FIELD, ENGINE_FIELD, EPOCH_FIELD
from testing.finalization_replay.corpus import seed_document
from testing.finalization_replay.metrics import suspend_meter
from testing.finalization_replay.ordinary_sync_retry import UNREADABLE
from testing.finalization_replay.providers import allow_provider_port
from testing.finalization_replay.r7_assignment import (
    MATCHED_UNREADABLE_ENV,
    _assign,
    _assignment_row,
    assignment_index_snapshot,
    privacy_operations,
    scope_witness,
    seed_matched_unreadable,
)
from utils import encryption
from utils.byok import has_byok_keys, set_byok_keys
from utils.conversations.deterministic_minimum import build_deterministic_minimum_structured
from utils.conversations.lifecycle import ingest_sync_conversation
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.enrichment import age_gate, callback, outbox
from utils.enrichment.consumer import EnrichmentConsumer
from utils.rollout import go_finalization_admission as rollout
from utils.sync import go_finalization, processing_hold

ENTRYPOINT = 'go_serving_sync_admission_from_fresh_held_assignment'
CONTROL_ORIGIN = 'https://worker.example.invalid'
ADMISSION_PATH = '/internal/finalization/sync-admission'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_control(process, prefix, timeout=65):
    with DefaultSelector() as selector:
        selector.register(process.stdout, EVENT_READ)
        if not selector.select(timeout=timeout):
            raise TimeoutError(f'workerd did not report {prefix}')
        line = process.stdout.readline(4096).decode('ascii').strip()
    if not line.startswith(prefix):
        raise RuntimeError(f'workerd did not report {prefix}: {line[:200]}')
    return line[len(prefix) :]


def send_control(process, value):
    process.stdin.write((json.dumps(value) + '\n').encode())


@contextmanager
def worker(binary, database, key, url, proxy, state):
    lifecycle = 'erase' if state.replay_erase else 'fence' if state.replay_fence else ''
    env = {
        'PATH': os.environ['PATH'],
        'FIRESTORE_EMULATOR_HOST': proxy.address,
        'TEST_DATABASE_URL': database,
        'TEST_DATABASE_REQUIRED': '1',
        'OMI_ORDINARY_SYNC_REPLAY': '1',
    }
    with TemporaryFile() as log, subprocess.Popen(
        [str(binary), '-test.run=^TestOrdinarySyncReplay$', '-test.timeout=75s'],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=log,
        bufsize=0,
    ) as process:
        try:
            send_control(
                process,
                {
                    'Project': state.client.project,
                    'Origin': url,
                    'Key': key,
                    'Owner': state.uid,
                    'Conversation': state.cid,
                    'Lifecycle': lifecycle,
                    'HeldAssignment': True,
                },
            )
            yield process
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            if process.returncode:
                log.seek(max(0, log.seek(0, os.SEEK_END) - 2000))
                print(log.read().decode(errors='replace'), end='')


@contextmanager
def fixture_controls(state):
    # The isolated synthetic owner is the only owner whose decision may change.
    # The production switch and allowlist remain closed.
    with (
        patch.object(rollout, '_switch', rollout._Switch(lambda: {'percents': {rollout.RAMP_NAME: 100}})),
        patch.object(
            rollout.policy,
            'in_rollout_cohort',
            lambda owner, cohort, *, legacy_all=False: owner == state.uid and cohort == rollout.COHORT,
        ),
        patch.object(go_finalization, '_control_endpoint', return_value=(CONTROL_ORIGIN, 'replay')),
        patch.object(go_finalization, 'identity_token', return_value='replay-only'),
    ):
        yield


def assign_and_enqueue(state, scope):
    require(processing_hold.scheduling_enabled(), 'fresh serving assignment requires hold scheduling')
    with suspend_meter():
        require(not state.conversation.get().exists, 'conversation was seeded before assignment')
    row = _assignment_row(state.raw_case, state, seed_document, encryption)
    # The frozen lifecycle reads the archived upstream clock. Re-admitting the
    # same recording must not substitute the wall clock of this replay.
    arrival = utc(row.get('arrival_at')) or utc(row.get('processing_admitted_at')) or row['created_at']
    row['arrival_at'] = arrival
    # Model a fresh delivery in the age gate without rewriting persisted
    # capture dates. The frozen Python lifecycle uses the archived dates
    # for downstream work, including the profile refresh lookback.
    recent_end = datetime.now(timezone.utc) - timedelta(minutes=10)
    age_offset = (recent_end - row['finished_at']).total_seconds()
    expired = age_gate.expired

    def fixture_age(obligation, created_at=None, *, now):
        created = age_gate.timestamp(created_at)
        return expired(obligation, created + age_offset if created is not None else None, now=now)

    scope.enter_context(patch.object(age_gate, 'expired', fixture_age))
    row['structured'] = build_deterministic_minimum_structured(
        CreateConversation.model_validate(row), uid=state.uid
    ).model_dump()
    assigned, revision = _assign(ingest_sync_conversation, state, row)
    assignment_index = assignment_index_snapshot(state.user)
    with suspend_meter():
        stored = state.conversation.get().to_dict() or {}
    hold = stored.get(processing_hold.FIELD) or {}
    require(assigned['id'] == state.cid and stored.get('sync_content_revision') == revision, 'wrong source revision')
    require(stored.get('created_at') == row['created_at'], 'assignment changed the archived capture date')
    require(stored.get('arrival_at') == arrival, 'assignment changed the upstream arrival timestamp')
    require(
        hold.get('held') is True
        and hold.get('pending_since')
        and all(field not in stored for field in (ENGINE_FIELD, EPOCH_FIELD, CUSTODY_FIELD)),
        'assignment did not create an unowned held source',
    )
    scope.enter_context(patch.object(outbox, '_enqueue', return_value=None))
    row_id = outbox.key(state.uid, state.cid)
    ref = state.client.collection(outbox.COLLECTION).document(row_id)
    outbox.mark(
        state.uid,
        state.cid,
        row.get('language') or 'en',
        sync_hold=True,
        fresh_assignment=revision == 1,
        scheduling_metadata=assigned if revision == 1 else None,
    )
    with suspend_meter():
        marked = ref.get().to_dict() or {}
    require(
        marked.get('sync_hold') and (marked.get('uid'), marked.get('conversation_id')) == (state.uid, state.cid),
        'serving assignment did not enqueue the held source',
    )
    state.held_assignment = {
        'source_existed_before_assignment': False,
        'owner_present_at_assignment': False,
        'hold_pending_at_assignment': True,
        'source_revision': revision,
        'assignment_index': assignment_index,
        'outbox_key': row_id,
    }
    if state.case['name'] == UNREADABLE:
        state.held_assignment['scope_witness'] = {
            'assignment_input': scope_witness(row),
            'committed': scope_witness(stored),
        }
    return ref, marked, hold


class HeldDelivery:
    def __init__(self, state, ref, marked, hold):
        self.state = state
        self.ref = ref
        self.marked = marked
        self.quiet_at = hold['last_content_at'] + processing_hold.quiet_seconds()
        self.due = max(self.quiet_at, marked['due_at'])
        self.now = self.quiet_at - 1
        self.store = FirestoreEnrichmentOutbox(state.client, create_wake=lambda *_args: None)
        self.consumer = EnrichmentConsumer(self.store)

    def read_outbox(self):
        with suspend_meter():
            return self.ref.get().to_dict() or {}

    def deliver(self, token, now, *, phase):
        self.now = now
        before = self.state.cost()['firestore_operations']
        outcome = self.consumer.run_push(self.ref.id, token, now=now).outcome.value
        self.record_delivery(phase, outcome, before)
        return outcome

    def record_delivery(self, phase, outcome, before):
        after = self.state.cost()['firestore_operations']
        counts = {key: after[key] - before[key] for key in before}
        self.state.held_assignment.setdefault('delivery_operations', []).append(
            {
                'phase': phase,
                'outcome': outcome,
                'reads': counts['document_reads'] + counts['query_documents'],
                'writes': counts['writes'],
                'deletes': counts['deletes'],
                'privacy': privacy_operations(counts),
            }
        )

    def verify_quiet(self):
        # Before the due delivery the same callback refuses to release the hold.
        context = {'owner': self.state.uid, 'sync_hold': True, 'first_pending_at': self.marked['first_pending_at']}
        token = PROCESS_CONTEXT.set(context)
        try:
            self.consumer._callback()(self.state.uid, self.state.cid, 'en')
        finally:
            PROCESS_CONTEXT.reset(token)
        require(context.get('hold_outcome') == 'quiet_wait', 'producer released before the quiet deadline')

    def recover(self):
        token = self.marked['task_token']
        outcome = self.deliver(token, self.due + 1, phase='lost_response_recovery')
        parked = self.read_outbox()
        expected = 'deferred' if parked.get('task_token') == token else 'stale'
        require(outcome == expected, 'queued recovery did not defer or reject the retired wake')
        # Ownership parking puts the same obligation back on the sweep lane.
        require(
            outbox.ownership_parked(parked)
            and all(
                parked.get(k) == self.marked.get(k)
                for k in (
                    'document_id',
                    'uid',
                    'conversation_id',
                    'first_pending_at',
                    'summary_deadline_at',
                    'sync_hold',
                    'dispatch',
                )
            ),
            'queued recovery replaced the original obligation',
        )

    def settle(self):
        now = self.read_outbox()['due_at']
        before = self.state.cost()['firestore_operations']
        repaired = outbox.sweep(
            now=now,
            client=self.state.client,
            wake=lambda _row: None,
            cursor=False,
            settle_parked=self.store.settle_parked_hold,
        )
        renewed = self.read_outbox()
        old = self.marked['task_token']
        if repaired.get('settled'):
            self.record_delivery('guarded_acknowledgement', 'done', before)
            require(self.deliver(old, now, phase='superseded_wake') == 'stale', 'old held wake was accepted')
        else:
            token = renewed.get('task_token')
            require(repaired['repaired'] >= 1 and token and token != old, 'sweep did not rotate the held wake')
            require(self.deliver(old, now, phase='superseded_wake') == 'stale', 'old held wake was accepted')
            outcome = self.deliver(token, now, phase='guarded_acknowledgement')
            require(outcome == 'done', 'new held wake did not acknowledge')
            renewed = self.read_outbox()
        require(not renewed.get('uid') and not renewed.get('conversation_id'), 'settled outbox still has an owner')


def drive_admission(state, delivery, origin, connect, connect_ex):
    parsed = urlsplit(origin)
    require(parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port, 'invalid worker origin')
    requests = []
    decisions = []
    allow = go_finalization.allow_new_source

    def observe_candidate(uid, **kwargs):
        require(not has_byok_keys(), 'queued callback unexpectedly carries request BYOK keys')
        permitted = allow(uid, **kwargs)
        decisions.append(permitted)
        return permitted

    with allow_provider_port(parsed.port, connect, connect_ex), httpx.Client(trust_env=False) as http:

        def post(target, **kwargs):
            require(target == CONTROL_ORIGIN + ADMISSION_PATH, 'unexpected Go admission URL')
            with suspend_meter():
                source = state.conversation.get().to_dict() or {}
            hold = source.get(processing_hold.FIELD) or {}
            body = kwargs['json']
            require(
                source.get(ENGINE_FIELD) == 'pending'
                and source.get(EPOCH_FIELD) == body['pending_epoch']
                and source.get('sync_content_revision') == body['source_revision']
                and hold.get('held') is False
                and hold.get('pending_since') is None
                and delivery.read_outbox().get('task_token') == delivery.marked['task_token'],
                'POST preceded producer release or changed the source binding',
            )
            response = http.post(origin + ADMISSION_PATH, **kwargs)
            requests.append((kwargs, response))
            if response.status_code == 200:
                raise httpx.ReadTimeout('fixture dropped the successful admission response')
            return response

        with (
            patch.object(go_finalization.httpx, 'post', side_effect=post),
            patch.object(go_finalization, 'allow_new_source', side_effect=observe_candidate),
            patch.object(callback, 'time', SimpleNamespace(time=lambda: delivery.now, monotonic=time.monotonic)),
            patch.object(callback.capture_end_db, 'proven', return_value=False),
        ):
            delivery.verify_quiet()
            require(not requests, 'admission POST arrived before the quiet deadline')
            outcome = delivery.deliver(delivery.marked['task_token'], delivery.due, phase='initial_admission')
            if state.case.get('own_key'):
                require(
                    decisions == [False] and not requests and outcome == 'done',
                    'active BYOK did not refuse Go and acknowledge the Python delivery',
                )
                with suspend_meter():
                    source = state.conversation.get().to_dict() or {}
                    active = users.is_byok_active(state.uid)
                require(
                    active is True and not source.get(CUSTODY_FIELD) and not source.get(ENGINE_FIELD),
                    'active BYOK orphaned or admitted Go custody',
                )
                state.held_assignment.update(
                    byok_serving_refusal=True, stored_byok_active=True, admission_posts=0, delivery=outcome
                )
                return None
            require(outcome == 'retry' and len(requests) == 1, f'held delivery did not request Go admission: {outcome}')
            original, response = requests[0]
            require(response.status_code == 200, f'Workerd serving admission returned {response.status_code}')
            delivery.recover()
            retry = http.post(origin + ADMISSION_PATH, **original)
            binding = response.json()
            require(retry.status_code == 200 and retry.json() == binding, 'same-key HTTP retry changed the binding')
    state.held_assignment.update(
        producer_released=True,
        admission_posts=2,
        lost_response_recovered=True,
        binding=binding,
    )
    return binding


def run_worker(
    state, binary, database, key, url, proxy, delivery, wait_for_background, checkpoint, connect, connect_ex
):
    # The shared fixture binds vendor keys for direct Python requests. This
    # delivery comes from Cloud Tasks and must consult the stored heartbeat.
    set_byok_keys({})
    with worker(binary, database, key, url, proxy, state) as process:
        origin = read_control(process, 'ORDINARY_SYNC_ORIGIN=')
        binding = drive_admission(state, delivery, origin, connect, connect_ex)
        if binding is not None:
            # Manufacture the adverse change only after the real producer has
            # bound the source. The initial assignment remains readable.
            if state.replay_fence:
                send_control(process, binding)
                require(
                    read_control(process, 'ORDINARY_SYNC_CHECKPOINT=') == 'fence', 'missing worker fence checkpoint'
                )
                checkpoint('fence')
                send_control(process, 'fence')
            else:
                if state.case['name'] == UNREADABLE:
                    with suspend_meter():
                        if os.environ.get(MATCHED_UNREADABLE_ENV) == '1':
                            bound = state.conversation.get().to_dict()
                            fields = (
                                'status',
                                ENGINE_FIELD,
                                EPOCH_FIELD,
                                CUSTODY_FIELD,
                                'finalization_job_id',
                                'finalization_revision',
                            )
                            state.expected_ciphertext, witness = seed_matched_unreadable(
                                state, binding={field: bound[field] for field in fields}
                            )
                            state.held_assignment['scope_witness']['matched_unreadable'] = witness
                        else:
                            raw = seed_document(state.raw_case, state.cid)
                            state.conversation.update(
                                {
                                    'transcript_segments': raw['transcript_segments'],
                                    'transcript_segments_compressed': raw.get('transcript_segments_compressed', False),
                                }
                            )
                            state.expected_ciphertext = state.conversation.get().to_dict()
                        state.held_assignment['scope_witness']['after_ciphertext_injection'] = scope_witness(
                            state.expected_ciphertext
                        )
                send_control(process, binding)
            require(read_control(process, 'ORDINARY_SYNC_CHECKPOINT=') == 'settlement', 'missing worker settlement')
            wait_for_background()
            if not state.replay_fence and state.case['name'] != UNREADABLE:
                with patch.object(
                    callback, 'time', SimpleNamespace(time=lambda: delivery.now, monotonic=time.monotonic)
                ):
                    delivery.settle()
                state.held_assignment['guarded_acknowledgement'] = True
            send_control(process, 'settlement')
            if state.replay_erase:
                require(read_control(process, 'ORDINARY_SYNC_CHECKPOINT=') == 'erase', 'missing worker erasure')
                checkpoint('erase')
                send_control(process, 'erase')
        else:
            send_control(process, None)
        stdout, _ = process.communicate(timeout=15)
        require(process.returncode == 0, f'workerd replay failed: {stdout.decode(errors="replace")[-1500:]}')
    return stdout.decode('ascii')
