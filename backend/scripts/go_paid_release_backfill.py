#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Release parked Go chunks owed to owners who are already paid (F6 backfill).

Each uid takes the webhook's own path, ``go_paid_release.after_paid_save``, keyed
``paid-release:backfill:<uid>``: the same paid check, intent, workerd route and pacing.
An owner workerd would not read as paid is refused. The default is a dry run: workerd
answers what the release would do and rolls it back, and no intent is recorded.

Released chunks sort ahead of live audio while they drain, so ``--apply`` takes one owner
at a time: it waits out each owner's paced release before starting the next.

    python -m scripts.go_paid_release_backfill --uid A --uid B
    python -m scripts.go_paid_release_backfill --uid A --uid B --apply

Prints one JSON line per uid. Exits 1 unless workerd answered for every uid.
"""

import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.go_batch import session_log_configured
from config.rollout_cohorts import valid_uid
from database import users as users_db
from utils.batch_pipeline import go_paid_release, go_session
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable

# The background attempt is bounded by workerd's 5 s call; this only guards a stuck pool.
WAIT_SECONDS = 60
# workerd's sessionstore.PaidReleaseRate: seconds of audio released per wall-clock second.
PAID_RELEASE_RATE = 4.0
_ANSWERED = {'released', 'would_release', 'nothing_held', 'erased'}


def _answer(reply, *, dry_run: bool) -> dict:
    if reply is None:
        return {'outcome': 'erased'}
    if reply['state'] == 'unpaid':
        return {'outcome': 'refused_not_paid_by_workerd'}
    released = reply['state'] == 'processing'
    outcome = ('would_release' if dry_run else 'released') if released else 'nothing_held'
    return {
        'outcome': outcome,
        'state': reply['state'],
        'chunks': reply['chunks'],
        'seconds': reply['seconds'],
        'paced_seconds': reply['seconds'] / PAID_RELEASE_RATE,
    }


def backfill(uid: str, *, apply: bool) -> dict:
    source = f'backfill:{uid}'
    result = {'uid': uid, 'key': go_paid_release.release_key(source), 'apply': apply}
    if not valid_uid(uid):
        return result | {'outcome': 'refused_invalid_uid'}
    subscription = users_db.get_existing_user_subscription(uid)
    if not go_paid_release.paid_for_workerd(subscription, time.time()):
        return result | {'outcome': 'refused_not_paid'}
    if not apply:
        try:
            reply = go_session.release_paid_held(
                uid, result['key'], timeout=go_paid_release.INLINE_TIMEOUT_SECONDS, dry_run=True
            )
        except GoAdmissionUnavailable as error:
            return result | {'outcome': 'unavailable', 'reason': getattr(error, 'reason', None)}
        return result | _answer(reply, dry_run=True)
    attempt = go_paid_release.after_paid_save(uid, source, None, subscription)
    if attempt is None:
        return result | {'outcome': 'not_queued'}
    failure, reply = attempt.result(timeout=WAIT_SECONDS)
    if failure is not None:
        # The intent stays armed; the backend reconciler retries it.
        return result | {'outcome': failure, 'retry': 'reconciler'}
    return result | _answer(reply, dry_run=False)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--uid', action='append', required=True, help='Owner uid; repeat for several.')
    parser.add_argument('--apply', action='store_true', help='Release for real. Without it, a dry run.')
    args = parser.parse_args(argv)
    if not session_log_configured():
        print(json.dumps({'outcome': 'refused_workerd_not_configured'}))
        return 1
    ok = True
    uids = list(dict.fromkeys(args.uid))
    for index, uid in enumerate(uids):
        try:
            result = backfill(uid, apply=args.apply)
        except Exception as error:  # noqa: BLE001 - report the uid and keep going
            result = {'uid': uid, 'apply': args.apply, 'outcome': 'error', 'error': type(error).__name__}
        ok = ok and result['outcome'] in _ANSWERED
        print(json.dumps(result), flush=True)
        if result['outcome'] == 'released' and index < len(uids) - 1:
            time.sleep(result['paced_seconds'])
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
