"""Drive the reviewed Listen stages and restore the journaled route on failure."""

from datetime import datetime, timedelta, timezone
from time import monotonic, sleep

from scripts.listen_canary_guard import STAGES, evaluate

PROPAGATION_SECONDS = 120
INGESTION_SECONDS = 150 + 120  # carrier settlement, then scrape ingestion
FINAL_WATCH_SECONDS = 5 * 60  # the shortest evidence window the adapter accepts
POLL_SECONDS = 60


class RolloutError(RuntimeError):
    pass


def active_backend(snapshot, *, allow_listend=False):
    """Accept only a verified single-backend Listen rule."""
    from scripts.listen_canary_routes import INCUMBENT, SECOND_SLOT, listen_rules

    rule = listen_rules(snapshot, snapshot['pathMatchers'], allow_listend=allow_listend)[0]
    backend = rule.get('service')
    if backend not in (INCUMBENT, SECOND_SLOT) or 'weightedBackendServices' in rule.get('routeAction', {}):
        raise RolloutError('Listen route is split or does not match the reviewed rule')
    return backend


def run(ops, admission, *, deadline, rollback_deadline, clock=monotonic, wall_clock=None, wait=sleep):
    """All route writes are adjacent to an admission or a rollback decision.

    The adapter owns the durable journal, route fingerprint and release identity.
    A durable record exists before preparing or routing the candidate.
    """
    wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))

    def check_time():
        if clock() >= deadline:
            raise RolloutError('weighted rollout budget exhausted')

    def pause(seconds):
        until = clock() + seconds
        while clock() < until:
            check_time()
            admission.check_withdrawal()
            wait(min(POLL_SECONDS, until - clock(), deadline - clock()))
        check_time()
        admission.check_withdrawal()

    def shift(previous, following):
        check_time()
        ops.check_capacity(following)
        admission.request(previous, following, deadline)
        check_time()
        ops.shift(previous, following)
        pause(PROPAGATION_SECONDS)
        ops.verify_route(following)

    check_time()
    journal = ops.record_dispatch()
    previous = 0
    try:
        for stage in STAGES:
            # Leave just-prepared pods out of the bake until route propagation has settled.
            check_time()
            ops.prepare(stage.share)
            shift(previous, stage.share)
            previous = stage.share
            start = wall_clock()
            pause(stage.bake_seconds + INGESTION_SECONDS)
            while True:
                ops.verify_route(stage.share)
                end = wall_clock() - timedelta(seconds=INGESTION_SECONDS)
                evidence = ops.evidence(stage, start, end)
                verdict = evaluate(evidence)
                ops.record_verdict(evidence, verdict)
                if verdict.action == 'TRIP':
                    raise RolloutError(verdict.reason)
                if verdict.action == 'PASS':
                    reference = evidence.incumbent
                    break
                pause(POLL_SECONDS)

        check_time()
        ops.prepare(100)
        shift(previous, 100)
        start = wall_clock()
        pause(FINAL_WATCH_SECONDS + INGESTION_SECONDS)
        ops.verify_route(100)
        ops.verify_final(reference, start, wall_clock() - timedelta(seconds=INGESTION_SECONDS))
        # This is the commit point. After drain begins the old arm can no longer
        # serve immediate rollback, so keep the new route on a drain timeout.
        check_time()
        admission.check_withdrawal()
    except Exception:
        ops.rollback(journal, rollback_deadline)
        raise

    try:
        ops.commit(journal)
    except Exception:
        # A lost client response can follow a successful ConfigMap patch.
        if not ops.promotion_committed(journal):
            ops.rollback(journal, rollback_deadline)
            raise
    ops.drain_incumbent(journal, deadline)
