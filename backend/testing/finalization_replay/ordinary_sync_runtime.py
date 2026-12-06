"""Ordinary-sync serving bindings, loaded after pinning and emulator isolation."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import re
from selectors import DefaultSelector, EVENT_READ
import subprocess
from unittest.mock import patch

from fastapi.responses import JSONResponse
from pydantic import ValidationError

from database.apps import PUBLIC_APPROVED_APPS_CACHE_KEY
from database.cache import get_memory_cache
from database.redis_db import delete_generic_cache
from models.conversation import Structured
from models.finalization_owner import CUSTODY_FIELD, ENGINE_FIELD, EPOCH_FIELD
from routers.sync_finalization_reference import ReferenceRequest, _adapt
from testing.finalization_replay import reference as reference_module
from testing.finalization_replay import r7_held
from testing.finalization_replay.r7_assignment import memo_rotation
from testing.finalization_replay.corpus import FIXED_DATE, unpack
from testing.finalization_replay.driver import _observe
from testing.finalization_replay.firestore_proxy import FirestoreProxy
from testing.finalization_replay.gateway_v2 import ledger_path
from testing.finalization_replay.metrics import suspend_meter
from testing.finalization_replay.read_sources import ReadSources
from testing.finalization_replay.reference import _run as _run_python_job
from testing.finalization_replay.ordinary_sync_retry import UNREADABLE, check_ciphertext, retry_to_park
from testing.finalization_replay.speaker_trace import record_speaker_trace
from testing.replay_harness.env import emulator_endpoint
from utils import ai_profile_refresh, analytics, executors
from utils.conversations.llm_input_dedupe import output_fingerprint
from utils.enrichment import callback

HOURLY_USAGE_REPLAY_TIME = FIXED_DATE.replace(minute=30)


class HourlyUsageReplayClock(datetime):
    @classmethod
    def now(cls, tz=None):
        midhour = HOURLY_USAGE_REPLAY_TIME
        return midhour.astimezone(tz) if tz is not None else midhour.replace(tzinfo=None)


def _reset_fixture_caches():

    # The two replay sides each share a process and a fake Redis across fixtures.
    # Reset the marketplace's two cache layers before any measured work.
    get_memory_cache().clear()
    delete_generic_cache(PUBLIC_APPROVED_APPS_CACHE_KEY)


def _python_sync(state):
    try:

        result = callback.enrich_conversation(state.uid, state.cid, state.case['document'].get('language') or 'en')
    except ModuleNotFoundError as error:
        state.diag_missing_module = error.name
        raise
    if result is None:
        return 'deferred'
    return 'discarded' if result.discarded else result.status.value


def _seed_pending_sync_owner(state):
    # Model the stored creation-time decision. Workerd owns the transition
    # from this pending fence to folded custody and the durable SQL job.
    state.conversation.update(
        {
            ENGINE_FIELD: 'pending',
            EPOCH_FIELD: 1,
            'go_finalization_pin_authority': {
                'generation': 0,
                'protection': state.case['document'].get('data_protection_level', 'enhanced'),
                'expires_at': datetime.now(timezone.utc) + timedelta(minutes=5),
            },
        }
    )


class UnexpectedGoOutcome(RuntimeError):
    """An ordinary-sync fixture stopped before its expected terminal path."""


def _apply_go_checkpoint(state, lifecycle, proxy):
    if lifecycle == 'fence':
        state.conversation.delete()
        return

    with suspend_meter():
        state.capture_before_erasure()
        state.replay_provider_calls_before_erasure = len(state.provider_calls)
        now = datetime.now(timezone.utc)
        # The fixture supplies a live marker. The serving Go endpoint checks
        # the claim, reads the marker and commits queue erasure itself.
        state.client.collection('account_deletions').document(state.uid).set(
            {
                'wipe_status': 'running',
                'wipe_job_id': 'replay-account-wipe',
                'go_queue_erase_claim': 'a3c4' * 16,
                'go_queue_erase_armed_at': now,
                'go_queue_erase_claim_expires_at': now + timedelta(seconds=60),
            }
        )
    cost = state.before_erasure['cost']['firestore_operations']
    state.replay_firestore_before_erasure = proxy.counts()
    for key, count in state.replay_firestore_before_erasure.items():
        cost[key] += count
    if hasattr(state, 'held_assignment'):
        state.before_erasure['go_batch_privacy_operation_sources'] = proxy.privacy_sources.rows()


def _run_go_replay(state, binary, database, key, url, proxy, wait_for_background):
    lifecycle = ''
    if state.replay_fence:
        lifecycle = 'fence'
    if state.replay_erase:
        lifecycle = 'erase'
    args = [str(binary), '-test.run=^TestOrdinarySyncReplay$', '-test.timeout=75s']
    env = {
        'PATH': os.environ['PATH'],
        'FIRESTORE_EMULATOR_HOST': proxy.address,
        'TEST_DATABASE_URL': database,
        'TEST_DATABASE_REQUIRED': '1',
        'OMI_ORDINARY_SYNC_REPLAY': '1',
    }
    payload = json.dumps(
        {
            'Project': state.client.project,
            'Origin': url,
            'Key': key,
            'Owner': state.uid,
            'Conversation': state.cid,
            'Lifecycle': lifecycle,
        }
    )
    if not lifecycle:
        return subprocess.run(args, env=env, input=payload, text=True, capture_output=True, timeout=80)

    with subprocess.Popen(
        args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
    ) as proc:
        try:
            proc.stdin.write((payload + '\n').encode())
            with DefaultSelector() as selector:
                selector.register(proc.stdout, EVENT_READ)
                if not selector.select(timeout=65):
                    raise TimeoutError('workerd did not reach the lifecycle checkpoint')
                checkpoint = proc.stdout.readline(256).decode('ascii').strip()
            if checkpoint != f'ORDINARY_SYNC_CHECKPOINT={lifecycle}':
                raise RuntimeError(f'workerd did not report the {lifecycle} checkpoint')
            if lifecycle == 'erase':
                wait_for_background()
            _apply_go_checkpoint(state, lifecycle, proxy)
            stdout, stderr = proc.communicate((json.dumps(lifecycle) + '\n').encode(), timeout=15)
            return subprocess.CompletedProcess(
                args, proc.returncode, stdout.decode(errors='replace'), stderr.decode(errors='replace')
            )
        finally:
            if proc.poll() is None:
                proc.kill()


def _go_sync(state, binary, database, key, url, firestore_proxy, wait_for_background):
    with suspend_meter():
        original = state.conversation.get().to_dict() if state.case['name'] == UNREADABLE else None
        _seed_pending_sync_owner(state)
    firestore_proxy.reset()
    process = _run_go_replay(state, binary, database, key, url, firestore_proxy, wait_for_background)
    _add_go_operations(state, firestore_proxy)
    return _observe_go_result(state, process, firestore_proxy, original)


def _add_go_operations(state, firestore_proxy):
    state.add_firestore_operations(**firestore_proxy.counts())
    state.firestore_operation_sources = firestore_proxy.operation_sources()
    state.go_read_sources = firestore_proxy.read_sources.rows()
    for bucket, count in firestore_proxy.home_receipt_trace().items():
        value = {'set_true': True, 'set_false': False, 'deleted': 'deleted'}.get(bucket)
        for _ in range(count):
            state.record_home_dirty_receipt_write(value)


def _observe_go_result(state, process, firestore_proxy, original):
    result = re.search(r'^ORDINARY_SYNC_RESULT=(\w+)$', process.stdout, re.MULTILINE)
    cause = re.search(r'^ORDINARY_SYNC_CAUSE=(\w+)$', process.stdout, re.MULTILINE)
    if process.returncode or result is None:
        details = '\n'.join((process.stdout + process.stderr).splitlines()[-12:])[-2000:]
        raise RuntimeError(f'workerd worker replay failed (exit {process.returncode}): {details}')
    binding = re.search(r'^ORDINARY_SYNC_BINDING=([^,]+),(\d+),(\d+)$', process.stdout, re.MULTILINE)
    if binding is None:
        raise UnexpectedGoOutcome('serving sync replay had no admission binding')
    job_id, revision, epoch = binding.groups()
    with suspend_meter():
        final = state.conversation.get().to_dict()
    row = (final or {}).get(CUSTODY_FIELD) or {}
    if not state.replay_fence and (
        row.get('job_id') != job_id
        or row.get('finalization_revision') != int(revision)
        or row.get(EPOCH_FIELD) != int(epoch)
    ):
        raise UnexpectedGoOutcome('serving sync replay custody differed from its admission binding')
    fanout = row.get('fanout_key', '')
    state.admitted = {
        'job_id': job_id,
        'fanout_key': fanout,
        'own_key': False,
        'engine': 'go',
        'owner_epoch': int(epoch),
        'revision': int(revision),
    }
    state.queue_fanout_key = fanout
    state.go_evidence = {
        'firestore_rpc_failures': firestore_proxy.rpc_failures(),
        'batch_privacy_operation_sources': firestore_proxy.privacy_sources.rows(),
        'job': {
            'state': row.get('status', ''),
            'outcome': result[1],
            'cause': cause[1] if cause else '',
        },
    }
    if state.replay_fence:
        if result[1] != 'fenced' or final is not None or state.provider_calls:
            raise UnexpectedGoOutcome('missing row did not fence without provider work')
        return 'fenced'
    if result[1] != 'success':
        if (
            state.case['name'] == UNREADABLE
            and result[1] == 'failure'
            and cause is not None
            and cause[1] == 'conversation_unreadable'
            and row.get('status') == 'dead_letter'
        ):
            with suspend_meter():
                check_ciphertext(original, final)
            state.go_evidence['ciphertext_kept'] = True
            return result[1]
        raise UnexpectedGoOutcome
    trace = re.search(r'^ORDINARY_SYNC_SPEAKER_TRACE=(.+)$', process.stdout, re.MULTILINE)
    if trace is not None:
        speaker_trace = json.loads(trace[1])
        if speaker_trace['exits']:
            state.speaker_trace = speaker_trace
    status = 'discarded' if final.get('discarded') else final['status']
    if state.replay_erase:
        receipt = re.search(r'^ORDINARY_SYNC_ERASED=(\d+),(\d+)$', process.stdout, re.MULTILINE)
        if status != 'completed' or receipt is None:
            raise UnexpectedGoOutcome('serving erasure had no completed queue receipt')
        # Measure Workerd from the live marker through queue erasure. The
        # reference purge below makes its own authorized Firestore mutations.
        before = state.replay_firestore_before_erasure
        after = firestore_proxy.counts()
        state.go_evidence['post_erasure'] = {
            'writes': sum(after[key] - before[key] for key in ('writes', 'deletes')),
            'provider_calls': len(state.provider_calls) - state.replay_provider_calls_before_erasure,
        }
        erasure = reference_module.erase_reference(state)
        erasure['jobs_for_uid'], erasure['tenants_for_uid'] = map(int, receipt.groups())
        if hasattr(state, 'held_delivery'):
            retained = state.held_delivery.read_outbox()
            if (
                not erasure['user_document_absent']
                or not erasure['conversation_absent']
                or erasure['jobs_for_uid'] != 0
                or erasure['tenants_for_uid'] != 0
                or retained.get('uid')
                or retained.get('conversation_id')
                or retained.get('dispatch')
            ):
                raise UnexpectedGoOutcome('serving wipe retained source or outbox custody')
            state.held_assignment['wipe_confirmed'] = True
        state.effects['erasure'] = erasure
        state.go_evidence['erasure'] = erasure
        with suspend_meter():
            state.client.collection('account_deletions').document(state.uid).delete()
    return status


def _receiver(client):
    def dispatch(body, headers):
        if headers.get('Authorization') != 'Bearer replay-only':
            return 403, {}
        result = _adapt(client, ReferenceRequest.model_validate(body))
        if isinstance(result, JSONResponse):
            return result.status_code, json.loads(result.body)
        return 200, result

    return dispatch


def _observed_notes_output(observation):
    document = observation.get('conversation') or {}
    if not isinstance(document.get('structured'), dict):
        return None
    try:
        return output_fingerprint(Structured.model_validate(unpack(document['structured'])))
    except (ValidationError, TypeError, ValueError):
        return None


def _observe_sync(state, run, leaves, url):

    record_speaker_trace(state, leaves)
    futures = []
    submit = executors.submit_with_context

    def track(executor, fn, *args, **kwargs):
        future = submit(executor, fn, *args, **kwargs)
        futures.append(future)
        return future

    leaves.enter_context(patch.object(callback, 'submit_with_context', track))
    leaves.enter_context(patch.object(ai_profile_refresh, 'submit_with_context', track))

    def wait_for_background():
        for future in futures:
            future.result(timeout=12)

    def run_finalization(target):
        return run(target, wait_for_background)

    leaves.enter_context(patch.object(reference_module, '_run', run_finalization))
    try:
        if state.replay_side == 'python' and state.case['name'] == UNREADABLE:
            # The route drives its own durable outbox. The direct callback
            # harness's BYOK and provider setup does not belong to its meter.
            return run_finalization(state)
        return reference_module.run_reference(state, leaves, url)
    finally:
        wait_for_background()


def run_cases(
    states, side, binary, database, key, worker_backend, server, client, url, *, bridge=None, held_transport=None
):
    with patch.object(analytics, 'datetime', HourlyUsageReplayClock):
        if side == 'go':
            server.reference = _receiver(client)

        def invoke(state, wait_for_background):
            state.replay_side = side
            if side == 'python':
                if state.case['name'] == UNREADABLE:
                    state.python_retry = retry_to_park(state, worker_backend)
                    return state.python_retry['outcome']
                if state.replay_fence:
                    return _run_python_job(state)
                return _python_sync(state)
            privacy_document_path = f"batch_pipeline_privacy/{sha256(state.uid.encode('utf-8')).hexdigest()}"
            with FirestoreProxy(emulator_endpoint(), privacy_document_path, state.home_dirty_receipt_path) as proxy:

                def before_erase():
                    wait_for_background()
                    if bridge:
                        bridge.drain()
                        state.gateway_before_erasure = bridge.case.erasure_counters()

                if held_transport:

                    def checkpoint(event):
                        if event == 'erase':
                            before_erase()
                        _apply_go_checkpoint(state, event, proxy)

                    try:
                        output = r7_held.run_worker(
                            state,
                            binary,
                            database,
                            key,
                            url,
                            proxy,
                            state.held_delivery,
                            wait_for_background,
                            checkpoint,
                            *held_transport,
                        )
                    finally:
                        _add_go_operations(state, proxy)
                    if state.held_assignment.get('byok_serving_refusal'):
                        state.go_evidence['serving_refused'] = True
                        state.go_evidence['batch_privacy_operation_sources'] = proxy.privacy_sources.rows()
                        with suspend_meter():
                            final = state.conversation.get().to_dict()
                        return 'discarded' if final.get('discarded') else final['status']
                    process = subprocess.CompletedProcess([], 0, output, '')
                    return _observe_go_result(state, process, proxy, getattr(state, 'expected_ciphertext', None))
                return _go_sync(state, binary, database, key, url, proxy, before_erase)

        outputs = []
        for state in states:
            _reset_fixture_caches()
            out = {'name': state.case['name'], 'errors': {}}
            outputs.append(out)
            server.state = state
            server.errors.clear()
            state.replay_side = side
            with ExitStack() as leaves:
                gateway_case = bridge.begin_case() if bridge else None
                if gateway_case:
                    state.read_sources = ReadSources()
                    state.replay_token_calls = []
                    documents = state.documents
                    leaves.enter_context(
                        patch.object(
                            state,
                            'documents',
                            lambda: {path: row for path, row in documents().items() if not ledger_path(path)},
                        )
                    )

                def run_paired_lifecycle(target):
                    try:
                        if held_transport:
                            leaves.enter_context(r7_held.fixture_controls(target))
                            target.held_delivery = r7_held.HeldDelivery(
                                target, *r7_held.assign_and_enqueue(target, leaves)
                            )
                            with suspend_meter():
                                target.privacy_after_assignment = target.batch_privacy_snapshot()
                        status = _observe_sync(target, invoke, leaves, url)
                    except Exception as error:
                        if held_transport:
                            print(f"{target.case['name']}: {type(error).__name__}: {error}")
                        raise
                    finally:
                        if gateway_case and not gateway_case.drained:
                            bridge.drain()
                    if side == 'python' and target.replay_erase:
                        if status != 'completed':
                            raise RuntimeError('serving Python replay did not complete before erasure')
                        with suspend_meter():
                            target.capture_before_erasure()
                        target.effects['erasure'] = reference_module.erase_reference(target)
                    return status

                _observe(state, run_paired_lifecycle, out, side)
            if getattr(state, 'diag_missing_module', None):
                out['errors'][side] = f'ModuleNotFoundError: {state.diag_missing_module}'
            if side in out:
                if gateway_case:
                    out[side]['gateway_r7'] = gateway_case.evidence(state.cost()['firestore_operations'])
                    out[side]['gateway_r7']['own_key_fixture'] = bool(state.case.get('own_key'))
                    if hasattr(state, 'gateway_before_erasure'):
                        after = gateway_case.erasure_counters()
                        activity = out[side]['go_evidence']['post_erasure']
                        for counter, before in state.gateway_before_erasure.items():
                            activity[counter] = max(activity[counter], after[counter] - before)
                    out[side]['firestore_read_sources'] = state.read_sources.rows() + getattr(
                        state, 'go_read_sources', []
                    )
                    if held_transport:
                        out[side]['held_assignment'] = getattr(state, 'held_assignment', None)
                        out[side]['replay_entrypoints'] = [r7_held.ENTRYPOINT] if not out['errors'] else []
                        if privacy := out[side].get('batch_pipeline_privacy'):
                            out[side]['privacy_memo_witness'] = {
                                'assignment_phase': memo_rotation(privacy['seed'], state.privacy_after_assignment),
                                'lifecycle_phase': memo_rotation(state.privacy_after_assignment, privacy['final']),
                            }
                    else:
                        out[side]['replay_entrypoints'] = ['go_serving_sync_admission_from_seeded_pending']
                    if state.replay_erase:
                        out[side]['replay_entrypoints'].extend(['go_serving_queue_erase', 'go_fixture_erase_tail'])
                out[side]['ordinary_sync_diagnostic'] = True
                if state.case['name'] == 'kept-with-effects':
                    out[side]['observed_notes_output'] = _observed_notes_output(out[side])
                out[side]['hourly_usage_replay_bucket'] = HOURLY_USAGE_REPLAY_TIME.strftime('%Y-%m-%d-%H')
                if getattr(state, 'python_retry', None):
                    out[side]['python_retry'] = state.python_retry
                calls = getattr(state, 'replay_token_calls', [])
                out[side]['provider_token_calls'] = calls
                prompt = sum(call['input'] for call in calls if not call['embedding'])
                completion = sum(call['output'] for call in calls if not call['embedding'])
                out[side]['cost']['llm_tokens'] = {
                    'prompt': prompt,
                    'completion': completion,
                    'total': prompt + completion,
                }
                out[side]['cost']['embedding_tokens'] = sum(call['input'] for call in calls if call['embedding'])
            if server.errors:
                out['errors'][side] = server.errors[0]
    return outputs
