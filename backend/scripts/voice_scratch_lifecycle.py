"""Preview, apply or roll back the chat voice scratch lifecycle rule for Release."""

import argparse
from collections import Counter
import json

import google.auth
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from requests import RequestException

from . import retention_contract


def read_lifecycle(session, url):
    response = session.get(url, params={'fields': 'metageneration,lifecycle'}, timeout=20)
    if response.status_code != 200:
        raise RuntimeError('bucket metadata read failed')
    metadata = response.json()
    generation = metadata['metageneration']
    lifecycle = metadata.get('lifecycle')
    if lifecycle is None:
        lifecycle = {}
    if not isinstance(lifecycle, dict) or not str(generation).isdigit() or int(generation) < 1:
        raise ValueError('invalid bucket lifecycle metadata')
    rules = lifecycle.get('rule', [])
    if not isinstance(rules, list):
        raise ValueError('invalid bucket lifecycle metadata')
    return generation, rules


def update_lifecycle(session, bucket, rule, *, remove, write):
    url = f'https://storage.googleapis.com/storage/v1/b/{bucket}'
    generation, current = read_lifecycle(session, url)
    if remove:
        desired = [existing for existing in current if existing != rule]
    elif rule in current:
        desired = current
    else:
        desired = [*current, rule]
    changed = desired != current
    status = 'preview' if changed else 'no_change'
    if changed and write:
        response = session.patch(
            url,
            params={'ifMetagenerationMatch': generation, 'fields': 'metageneration'},
            json={'lifecycle': {'rule': desired}},
            timeout=20,
        )
        if response.status_code == 412:
            raise RuntimeError('bucket metadata changed concurrently; preview again before retrying')
        if response.status_code != 200:
            raise RuntimeError('bucket lifecycle update failed; read current metadata before retrying')
        generation, observed = read_lifecycle(session, url)
        if Counter(json.dumps(item, sort_keys=True) for item in observed) != Counter(
            json.dumps(item, sort_keys=True) for item in desired
        ):
            raise RuntimeError('bucket lifecycle readback differs from the proposed policy')
        status = 'updated'
    return {
        'status': status,
        'metageneration': generation,
        'rules_before': len(current),
        'rules_proposed': len(desired),
        'scratch_rules_before': current.count(rule),
        'scratch_rules_proposed': desired.count(rule),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bucket', required=True, help='Resolved BUCKET_TEMPORAL_SYNC_LOCAL bucket name')
    parser.add_argument('--remove', action='store_true', help='Roll back the exact scratch rule')
    parser.add_argument('--write', action='store_true', help='Update the policy (default is read-only preview)')
    args = parser.parse_args(argv)
    contract = retention_contract.load()
    bucket_policy = contract['buckets'].get(args.bucket, {})
    if bucket_policy.get('env') != 'BUCKET_TEMPORAL_SYNC_LOCAL':
        parser.error('bucket must be the chat voice target in the retention contract')
    template = retention_contract.CONTRACT_PATH.with_name('voice-scratch-lifecycle.json')
    (rule,) = json.loads(template.read_text())['lifecycle']['rule']
    if rule['action'] != {'type': 'Delete'} or not retention_contract.custom_time_delete_allowed(
        contract, args.bucket, rule['condition']
    ):
        parser.error('scratch rule must match the retention contract')

    scope = 'read_write' if args.write else 'read_only'
    try:
        credentials, _ = google.auth.default(scopes=[f'https://www.googleapis.com/auth/devstorage.{scope}'])
        with AuthorizedSession(credentials) as session:
            result = update_lifecycle(session, args.bucket, rule, remove=args.remove, write=args.write)
    except RuntimeError as error:
        parser.exit(1, f'{error}\n')
    except (GoogleAuthError, RequestException, ValueError, KeyError, TypeError):
        parser.exit(1, 'Could not read or update bucket lifecycle; check current metadata before retrying.\n')
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
