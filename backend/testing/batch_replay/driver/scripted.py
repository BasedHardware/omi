"""Explicit protocol actions shared by the replay driver's virtual scripts."""

from dataclasses import replace
import math

from fastapi import HTTPException

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from testing.batch_replay.emit.canonical import instant, seconds
from testing.batch_replay.emit.records import decision
from utils.batch_pipeline.contracts import WorkResult
from utils.batch_pipeline.intake import durable_status


class ScriptActions:
    def __init__(self, replay):
        self.replay = replay
        self.leases = {}
        self.reported = set()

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
        else:
            raise ValueError('unsupported replay script action')

    def lease(self, name):
        worker = self.replay.workers[0]
        leases = worker.pull(self.replay.clock.now)
        if len(leases) != 1:
            raise ValueError('scripted lease unavailable')
        self.leases[name] = worker, leases[0]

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
            replay.compute(worker, lease)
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
    }
    for step in case['script']:
        action = step['do']
        if action == 'pause' and step['at'] != 'before_provider_submit':
            return f"no pause hook at {step['at']}"
        if action == 'privacy' and step['op'] != 'purge':
            return f"no {step['op']} privacy transition in the driver"
        if action not in actions:
            boundary = step.get('at') or step.get('op') or step.get('route') or step.get('action')
            return f"no {action} simulator hook at {boundary}" if boundary else f"no {action} driver action"
    if sum(step['do'] == 'lease' for step in case['script']) > 1:
        return 'replacement lease requires driving expiry on the Postgres queue clock'
    return None


def work_receipt(sid, result):
    return WorkResult(sid, f'sim://result/{sid}', 'success' if result.words else 'silence')
