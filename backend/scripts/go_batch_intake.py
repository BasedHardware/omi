#!/usr/bin/env python3
"""Open or pause external Go intake (rollout_cohorts/go-batch-intake). Dry run by default.

Compare-and-set: the write succeeds only if the document is exactly as this run read it
(same update time, or still absent). Prints the document before and after. Nothing here
changes a percent, a pin or any custody.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from google.api_core import exceptions as gax
from google.cloud import firestore

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.rollout_cohorts import COLLECTION
from database.firestore_target import resolve_database_id
from database.rollout_cohorts import (
    GO_BATCH_INCIDENT,
    GO_BATCH_INTAKE_DOCUMENT,
    RAMP_DOC_ID,
    go_batch_intake_open,
    normalize_ramp_document,
)

PROJECT = 'based-hardware'
# Every service that serves uploads. An older revision on any of them parks enrolled owners at percent 0.
# backend-sync-backfill is not listed: it served 0 requests on 2026-12-22 and is being retired (SCA-9923).
CLOUD_RUN_SERVICES = ('backend', 'backend-integration', 'backend-sync')
GKE_SERVICES = ('apid', 'backend-listen')
UPLOAD_SERVICES = tuple(sorted(CLOUD_RUN_SERVICES + GKE_SERVICES))
# Reviewed entry that opens intake. It is separate from the percent-increase entry (`... go-batch-bucket-percent
# revision=...`) and from the HOLD line. The last non-empty line of incident-29267.txt must match it exactly.
# One opening only: it names the ramp revision and the UTC date it is good for, and the script records its hash in the
# document, so the same line cannot reopen intake after a pause.
OPEN_ENTRY_RE = re.compile(
    r'#29267 prod go-batch-intake OPEN actor=(?P<actor>[A-Za-z0-9][A-Za-z0-9_.:@|-]{0,63})'
    r' ramp-revision=(?P<revision>[1-9][0-9]{0,9}) date=(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})'
    r' reason=(?P<reason>[^\n]{5,120})'
)
_SHA_RE = re.compile(r'[0-9a-f]{12,40}')
_ACTOR_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:@|-]{0,63}')
_REASON_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.:,#/@|()-]{4,119}')


def incident_allows_open(actor: str, revision: int, today: str) -> str | None:
    """Fail closed: the reviewed OPEN entry by this actor, for this ramp revision and UTC date, as the last
    non-empty line. Returns that line, or None."""
    try:
        text = GO_BATCH_INCIDENT.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None
    lines = [line for line in text.split('\n') if line.strip()]
    if not text.endswith('\n') or not lines or any(not line.startswith('#') for line in lines[:-1]):
        return None
    entry = OPEN_ENTRY_RE.fullmatch(lines[-1])
    if entry is None or entry.group('actor') != actor:
        return None
    if int(entry.group('revision')) != revision or entry.group('date') != today:
        return None
    return lines[-1]


def contains_change(sha: str, repo: Path | None = None) -> bool:
    """True when the commit contains this script, i.e. includes the pause change (not an older build)."""
    root = repo or Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(
            ['git', '-C', str(root), 'cat-file', '-e', f'{sha}:backend/scripts/go_batch_intake.py'],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def serving_has(sha: str, service: str) -> bool:
    """True only when serving_has.py proves every serving revision of SERVICE contains SHA (ro-prod)."""
    command = [sys.executable, str(Path(__file__).with_name('serving_has.py')), sha, service]
    if service in GKE_SERVICES:
        command.append('--gke')
    try:
        return subprocess.run(command, capture_output=True, timeout=300, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


USED = 'Refused: this OPEN entry already opened intake once. Replace the line with a new review.'


def _show(doc) -> str:
    return json.dumps(doc, sort_keys=True, default=str)


def main(
    argv=None,
    *,
    client_factory=None,
    now=None,
    allows=incident_allows_open,
    verify=serving_has,
    includes=contains_change,
    ramp_revision=None,
) -> int:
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
        old = [name for name, sha in sorted(confirmed.items()) if not includes(sha)]
        if old:
            print('Refused: these SHAs do not contain the intake pause change:', ', '.join(old), file=sys.stderr)
            return 2
        stale = [name for name, sha in sorted(confirmed.items()) if not verify(sha, name)]
        if stale:
            print(
                'Refused: serving_has does not prove these services serve the given SHA:',
                ', '.join(stale),
                file=sys.stderr,
            )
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
    if args.apply and not have_tier and client_factory is None:
        print('Select the prod-operator GCP tier before applying.', file=sys.stderr)
        return 2
    try:
        database = resolve_database_id(PROJECT)
        print('target:', PROJECT, database)
        client = (client_factory or firestore.Client)(project=PROJECT, database=database)
        ref = client.collection(COLLECTION).document(GO_BATCH_INTAKE_DOCUMENT)
        snapshot = ref.get(timeout=5.0, retry=None)
        before = (snapshot.to_dict() or {}) if snapshot.exists else None
        print('before:', _show(before), '| currently', 'OPEN' if go_batch_intake_open(before) else 'PAUSED')
        if args.state == 'open':
            read_revision = ramp_revision or (
                lambda c: normalize_ramp_document(c.collection(COLLECTION).document(RAMP_DOC_ID).get().to_dict())[
                    'revision'
                ]
            )
            revision = read_revision(client)
            entry = allows(args.actor, revision, stamp[:10])
            if not entry:
                print(
                    'Refused: backend/config/incident-29267.txt does not end in a reviewed "#29267 prod go-batch-intake '
                    f'OPEN actor={args.actor} ramp-revision={revision} date={stamp[:10]} reason=<reason>" entry '
                    '(this actor, the live ramp revision, today UTC).',
                    file=sys.stderr,
                )
                return 2
            entry_id = hashlib.sha256(str(entry).encode()).hexdigest()
            # The used-entry record lives in its own document: pausing, editing or deleting the intake control
            # never makes an entry reusable.
            opening = client.collection(COLLECTION).document(f'go-batch-intake-opening-{entry_id[:40]}')
            if opening.get(timeout=5.0, retry=None).exists:
                print(USED, file=sys.stderr)
                return 2
            after['ramp_revision'] = revision
        print('after :', _show(after))
        if not args.apply:
            print('Dry run: nothing written. Re-run with --apply.')
            return 0
        if args.state == 'open':
            try:
                opening.create(
                    {'entry_sha256': entry_id, 'actor': args.actor, 'ramp_revision': revision, 'opened_at': stamp},
                    timeout=5.0,
                    retry=None,
                )
            except gax.AlreadyExists:
                print(USED, file=sys.stderr)
                return 2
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
