"""Explicit protocol actions shared by the replay driver's virtual scripts."""

from dataclasses import replace
import math
from unittest.mock import patch

from fastapi import HTTPException
from google.api_core.exceptions import ServiceUnavailable

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from testing.batch_replay.emit.canonical import instant, seconds
from testing.batch_replay.emit.records import decision
from utils.batch_pipeline.contracts import WorkResult
from utils.batch_pipeline.intake import durable_status


class ReplayInterruption(Exception):
    """An injected lost worker or admission response."""


class ScriptActions:
    def __init__(self, replay):
        self.replay = replay
        self.leases = {}
        self.reported = set()
        self.crash_at = None
        self.fault_at = None
        self.pending_projection = None
        self.usage_replay = None

    def run(self, step, index):
        action = step['do']
        if action == 'poll':
            self.poll(step, index)
        elif action == 'lease':
            self.lease(step['who'])
        elif action == 'heartbeat':
            self.heartbeat(step['who'])
        elif action == 'complete':
            self.complete(step['who'], step.get('override'))
        elif action == 'fail':
            self.fail(step['who'])
        elif action == 'crash':
            self.crash_at = step['at']
        elif action == 'fault':
            self.fault_at = step['at']
        else:
            raise ValueError('unsupported replay script action')

    def admission(self, call):
        replay = self.replay
        at = self.crash_at
        if at not in {'before_admission_commit', 'after_admission_commit'}:
            return call()

        self.crash_at = None
        run = replay.tap.run

        def interrupt(body, **kwargs):
            if at == 'after_admission_commit':
                run(body, **kwargs)
                raise ReplayInterruption

            def rolled_back(transaction):
                body(transaction)
                raise ReplayInterruption

            return run(rolled_back, **kwargs)

        with patch.object(replay.tap, 'run', interrupt):
            return call()

    def merge(self, owner, now):
        replay = self.replay
        if self.fault_at != 'merge_transaction':
            return replay.merge.commit_next(owner, now), False
        self.fault_at = None
        run = replay.tap.run

        class ApplicationFailure(ValueError):
            pass

        def fail_transaction(body, **kwargs):
            def fail(tx):
                body(tx)
                raise ApplicationFailure('synthetic application failure')

            return run(fail, **kwargs)

        with patch.object(replay.tap, 'run', fail_transaction):
            try:
                replay.merge.commit_next(owner, now)
            except ApplicationFailure:
                return None, True
        raise AssertionError('application failure did not escape merge transaction')

    def project(self, entry, project):
        if self.fault_at == 'projection_result_read':
            self.fault_at = None
            self.pending_projection = entry
            # Fail the actual read, before assignment or accounting.
            replay = self.replay
            sid = entry['segment_id']

            class UnavailableOnce(dict):
                def __getitem__(self, key):
                    if key == sid:
                        raise ServiceUnavailable('synthetic result read failure')
                    return super().__getitem__(key)

            with patch.object(replay, 'results', UnavailableOnce(replay.results)):
                try:
                    project(replay, entry)
                except ServiceUnavailable:
                    return
            raise AssertionError('result read did not reach the injected failure')
        project(self.replay, entry)

    def crash_compute(self, lease):
        if self.crash_at not in {'after_lease', 'before_provider_submit'}:
            return False
        self.crash_at = None
        self.replay.expired_claims.add(lease.item.segment_id)
        return True

    def fail(self, name):
        replay = self.replay
        worker, lease = self.leases[name]
        accepted = worker.fail(lease.item.segment_id, lease.token, replay.clock.now)
        if accepted:
            replay.expired_claims.add(lease.item.segment_id)

    def lease(self, name):
        worker = self.replay.workers[0]
        self.replay.recover_scripted_claims(wait=True)
        leases = worker.pull(self.replay.clock.now)
        if len(leases) != 1:
            raise ValueError('scripted lease unavailable')
        self.leases[name] = worker, leases[0]
        self.replay.expired_claims.add(leases[0].item.segment_id)

    def heartbeat(self, name):
        replay = self.replay
        worker, lease = self.leases[name]
        item = lease.item
        now = replay.clock.now
        if worker.heartbeat(item.segment_id, lease.token, now):
            renewed = replay.store.rows['jobs', item.segment_id]['lease_until']
            replay.publish(
                'lease',
                'unit',
                item.segment_id,
                item.owner_id,
                'renewed',
                issued={'lease': lease.token},
                duration={'lease_s': seconds(renewed - now)},
                instant={'issued_at': instant(now), 'expires_at': instant(renewed)},
            )
        else:
            replay.publish('lease', 'unit', item.segment_id, item.owner_id, 'refused', issued={'lease': lease.token})

    def complete(self, name, override):
        replay = self.replay
        worker, lease = self.leases[name]
        if name not in self.reported:
            if override:
                raise ValueError('cannot override an unreported receipt')
            row = replay.store.rows.get(('jobs', lease.item.segment_id), {})
            if row.get('token') == lease.token and row.get('lease_until', 0) > replay.clock.now:
                replay.compute(worker, lease)
            else:
                work = WorkResult(lease.item.segment_id, f'sim://result/{lease.item.segment_id}', 'success')
                if worker.complete(work, lease.token, replay.clock.now):
                    raise ValueError('expired completion unexpectedly accepted')
                replay.publish(
                    'complete',
                    'unit',
                    lease.item.segment_id,
                    lease.item.owner_id,
                    'refused_stale',
                    issued={'lease': lease.token},
                )
            self.reported.add(name)
            return
        item = lease.item
        work = work_receipt(item.segment_id, replay.results[item.segment_id])
        token = lease.token
        if override == 'uri':
            work = replace(work, result_uri=work.result_uri + '-mutated')
        elif override == 'outcome':
            work = replace(work, outcome='silence' if work.outcome == 'success' else 'success')
        elif override == 'token':
            token = replay.token()
        elif override:
            raise ValueError('unknown completion override')
        accepted = worker.complete(work, token, replay.clock.now)
        replay.publish(
            'complete',
            'unit',
            item.segment_id,
            item.owner_id,
            'replay_same' if accepted else 'refused_stale',
            issued={'lease': lease.token} if override != 'token' else {},
        )

    def poll(self, step, index):
        replay = self.replay
        binding = replay.bindings.get(step['upload'])
        if binding is None:
            raise ValueError('poll requires a recorded upload handle')
        uid = replay.owners[step['owner']]['id'] if 'owner' in step else binding.owner_id
        result = None
        try:
            result = durable_status(replay.tap, uid, binding.job_id, poll=True)
            status = {'queued': 'pending'}.get(result['status'], result['status']) if result else 'not_found'
        except HTTPException as err:
            if err.status_code != 403:
                raise
            status = 'unavailable'
        except BatchPrivacyBlocked:
            status = 'erased'
        terminal = status in {'completed', 'failed', 'erased', 'not_found', 'unavailable'}
        row = decision(
            'status_view',
            'upload',
            binding.content_id,
            uid,
            status,
            shared={'status': status, 'poll_class': 'terminal' if terminal else 'retry', 'checkpoint': str(index)},
            issued={'job': result['job_id']} if not terminal or status in {'completed', 'failed'} else {},
        )
        row['key']['seq'] = (1 << 32) + index
        replay.emitter.publish([row])


def admission_duration(upload, audio):
    duration = float(upload.get('duration_override', audio['seconds']))
    return duration if math.isfinite(duration) and 0 < duration <= 7200 else 0


def case_limitation(case):
    if case['clock']['mode'] != 'virtual':
        return 'Python simulator requires virtual time'
    for upload in case['uploads']:
        if upload['mode'] != 'sync_v2':
            return f"{upload['mode']} admission has no simulator entry point"
        if len(upload['audio']) != 1:
            return 'multipart source audio has no simulator intake envelope'
    ranges = [tuple(upload['source_range']) for upload in case['uploads'] if 'source_range' in upload]
    if len(ranges) != len(set(ranges)):
        return 'equivalent source reuse needs authenticated source markers and an alias receipt'
    actions = {
        'upload',
        'drain',
        'pump',
        'pause',
        'resume',
        'privacy',
        'entitlement',
        'checkpoint',
        'advance',
        'poll',
        'lease',
        'heartbeat',
        'complete',
        'fail',
        'crash',
        'fault',
    }
    for step in case['script']:
        action = step['do']
        if action == 'crash' and step['at'] not in {
            'before_admission_commit',
            'after_admission_commit',
            'after_lease',
            'after_usage_commit',
            'before_provider_submit',
        }:
            return f"no crash simulator hook at {step['at']}"
        if action == 'fault' and (step['at'], step['error']) not in {
            ('projection_result_read', 'unavailable_once'),
            ('merge_transaction', 'value_error'),
        }:
            return f"no fault simulator hook at {step['at']}"
        if action == 'pause' and step['at'] not in {'before_provider_submit', 'after_pull_claim'}:
            return f"no pause hook at {step['at']}"
        if action == 'privacy' and step['op'] not in {'purge', 'delete_conversation'}:
            return f"no {step['op']} privacy transition in the driver"
        if action not in actions:
            boundary = step.get('at') or step.get('op') or step.get('route') or step.get('action')
            return f"no {action} simulator hook at {boundary}" if boundary else f"no {action} driver action"
    return None


def work_receipt(sid, result):
    return WorkResult(sid, f'sim://result/{sid}', 'success' if result.words else 'silence')
