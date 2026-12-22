#!/usr/bin/env python3
"""Open or pause external Go intake (rollout_cohorts/go-batch-intake). Dry run by default.

Compare-and-set: the write succeeds only if the document is exactly as this run read it
(same update time, or still absent). Prints the document before and after. Nothing here
changes a percent, a pin or any custody.
"""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys

from google.api_core import exceptions as gax
from google.cloud import firestore

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.rollout_cohorts import COLLECTION
from database.rollout_cohorts import GO_BATCH_INTAKE_DOCUMENT, go_batch_intake_open

PROJECT = 'based-hardware'
# Every service that serves uploads. An older revision on any of them parks enrolled owners at percent 0.
UPLOAD_SERVICES = ('apid', 'backend', 'backend-integration', 'backend-listen', 'backend-sync', 'backend-sync-backfill')
_SHA_RE = re.compile(r'[0-9a-f]{12,40}')
_ACTOR_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:@|-]{0,63}')
_REASON_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.:,#/@|()-]{4,119}')


def _show(doc) -> str:
    return json.dumps(doc, sort_keys=True, default=str)


def main(argv=None, *, client_factory=None, now=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', choices=('open', 'paused'), required=True)
    parser.add_argument('--actor', required=True)
    parser.add_argument('--reason', required=True, help='ticket or incident reference plus a short reason')
    parser.add_argument(
        '--confirmed-revisions',
        help='required with --state open: SERVICE=SHA for each of ' + ', '.join(UPLOAD_SERVICES) + ', comma separated. '
        'Each SHA must be the source revision proven by serving_has.py at ro-prod (SERVING_HAS yes), '
        'so no older revision serves uploads.',
    )
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    confirmed = {}
    if args.state == 'open':
        try:
            confirmed = dict(item.split('=', 1) for item in (args.confirmed_revisions or '').split(',') if item)
        except ValueError:
            confirmed = {}
        if sorted(confirmed) != sorted(UPLOAD_SERVICES) or not all(_SHA_RE.fullmatch(v) for v in confirmed.values()):
            print('Opening needs --confirmed-revisions SERVICE=SHA for every upload service.', file=sys.stderr)
            return 2
    if not _ACTOR_RE.fullmatch(args.actor) or not _REASON_RE.fullmatch(args.reason):
        print('Invalid --actor or --reason.', file=sys.stderr)
        return 2
    stamp = (now or (lambda: dt.datetime.now(dt.timezone.utc)))().replace(microsecond=0).isoformat()
    after = {
        'schema_version': 1,
        'environment': 'prod',
        'open': args.state == 'open',
        'updated_at': stamp.replace('+00:00', 'Z'),
        'updated_by': args.actor,
        'reason': args.reason,
        **({'confirmed_revisions': confirmed} if confirmed else {}),
    }
    have_tier = os.getenv('GCP_AGENT_TIER') == 'prod-operator' and bool(os.getenv('GOOGLE_APPLICATION_CREDENTIALS'))
    if not have_tier and client_factory is None:
        if args.apply:
            print('Select the prod-operator GCP tier before applying.', file=sys.stderr)
            return 2
        print('Dry run: no credentials, so the current document was not read.')
        print('after :', _show(after))
        return 0
    try:
        client = (client_factory or firestore.Client)(project=PROJECT)
        ref = client.collection(COLLECTION).document(GO_BATCH_INTAKE_DOCUMENT)
        snapshot = ref.get(timeout=5.0, retry=None)
        before = (snapshot.to_dict() or {}) if snapshot.exists else None
        print('before:', _show(before), '| currently', 'OPEN' if go_batch_intake_open(before) else 'PAUSED')
        print('after :', _show(after))
        if not args.apply:
            print('Dry run: nothing written. Re-run with --apply.')
            return 0
        option = (
            client.write_option(last_update_time=snapshot.update_time)
            if snapshot.exists
            else client.write_option(exists=False)
        )
        if snapshot.exists:
            ref.update(after, option=option)
        else:
            ref.create(after, timeout=5.0, retry=None)
        confirmed = ref.get(timeout=5.0, retry=None).to_dict()
        print('after (read back):', _show(confirmed))
        print('Allow about 30 seconds for process caches. Verify a Go upload outcome before reporting.')
    except (gax.FailedPrecondition, gax.AlreadyExists):
        print(
            'Compare-and-set lost: the document changed since it was read. Re-run to see the new state.',
            file=sys.stderr,
        )
        return 3
    except Exception:
        print('Write failed; no SDK error is logged. Re-run the idempotent command.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
