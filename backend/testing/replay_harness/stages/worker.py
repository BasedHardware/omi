"""Worker boundary: one admitted unit must reach the ordered result log exactly once.

A stop names the durable state the unit was left in (``worker:uncommitted:<state>``)
or the product exception that refused an event, such as a handback conflict.
"""

from testing.replay_harness.report import StageResult
from testing.replay_harness.stages.batch_unit import JOB_STATES, batch_unit, token, validated_events

COMMIT = ['admit', 'pull', 'complete', 'commit']
EVENTS = (
    'admit',
    'pull',
    'expire',
    'retry',
    'fail',
    'complete',
    'complete_first',
    'commit',
    'seed_handback',
    'seed_competing_receipt',
    'handback',
)


class WorkerDriver:
    async def run(self, case, environment):
        events = validated_events(case.corpus.get('worker', {}), EVENTS, COMMIT)
        unit = batch_unit(case, environment)
        error = await unit.run('worker', events)
        job = unit.job()
        state = token(job.get('state'), JOB_STATES)
        details = {
            'events': list(unit.receipts),
            'job_state': state,
            'attempts': job.get('attempt', 0),
            'units': unit.rows('jobs'),
            'log_rows': unit.rows('results'),
        }
        if error:
            return StageResult('worker', 'stopped', **error, details=details)
        if state != 'committed':
            return StageResult('worker', 'stopped', reason=f'worker:uncommitted:{state}', details=details)
        if details['units'] != 1 or details['log_rows'] != 1:
            return StageResult('worker', 'stopped', reason='worker:duplicate_unit', details=details)
        return StageResult('worker', 'pass', details=details)
