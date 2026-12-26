#!/usr/bin/env python3
"""Real-Firestore check of the server-assigned experiments (run under the emulator).

    firebase emulators:exec --only firestore --project demo-omi-flags \\
      "backend/.venv/bin/python backend/scripts/flag_experiments_emulator_test.py"

Covers what a fake cannot: a hyphenated key under ``users/{uid}.flag_experiments``, the
first-writer-wins claim, a deleted profile that stays deleted, and the rule read from the flag
store's own documents.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import flag_experiments as arms  # noqa: E402
from database import omi_flags as store  # noqa: E402
from utils import flag_experiments, omi_flags  # noqa: E402

KEYS = ('emulator-exp-a', 'emulator-exp-b')
NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def _rule(experiment: dict) -> dict:
    return {
        'active': True,
        'rollout_percentage': 100.0,
        'surfaces': ['backend'],
        'allow_uids': [],
        'deny_uids': [],
        'payload': json.dumps({'experiment': experiment}),
    }


def main() -> int:
    assert os.getenv('FIRESTORE_EMULATOR_HOST'), 'run under the Firestore emulator'
    os.environ['OMI_FLAGS_FIRESTORE_PROJECT'] = 'demo-omi-flags'
    os.environ.setdefault('GOOGLE_CLOUD_PROJECT', 'demo-omi-flags')
    flags = store.flags_client()
    for key in KEYS:
        store.write_rule(flags, key, _rule({}), actor='emulator', reason='seed')
    users = arms.get_firestore_client().collection('users')
    uids = [f'emulator-account-{n}' for n in range(40)]
    for uid in uids:
        users.document(uid).set({'subscription': {'plan': 'free'}, 'time_zone': 'UTC'})

    exposures: list[tuple[str, str, str]] = []

    def expose(uid: str, key: str, record: dict) -> bool:
        exposures.append((uid, key, record['arm']))
        return True

    def ask(uid: str) -> dict[str, str]:
        omi_flags._cache.reset()
        found = flag_experiments.assignments(uid, KEYS, platform='android', build='1801', now=NOW, expose=expose)
        return {a.key: a.arm for a in found}

    first = {uid: ask(uid) for uid in uids}
    assert all(set(found) == set(KEYS) for found in first.values()), first
    # One account is in both experiments, and the two splits differ.
    pairs = {(found[KEYS[0]], found[KEYS[1]]) for found in first.values()}
    assert len(pairs) == 4, pairs
    assert len(exposures) == len(set(exposures)) == 2 * len(uids)

    stored = users.document(uids[0]).get().to_dict()
    record = stored[arms.USER_FIELD][KEYS[0]]
    assert record['arm'] == first[uids[0]][KEYS[0]] and record['platform'] == 'android' and record['build'] == 1801
    assert record['assigned_at'] == NOW and record['exposed_at'] == NOW
    assert stored['subscription'] == {'plan': 'free'} and stored['time_zone'] == 'UTC', stored

    # A later split moves nobody who has an arm, and sends nothing again.
    for key in KEYS:
        store.write_rule(flags, key, _rule({'arms': {'control': 1, 'test': 999}}), actor='emulator', reason='split')
    assert {uid: ask(uid) for uid in uids} == first
    assert len(exposures) == 2 * len(uids)
    users.document('emulator-late').set({})
    assert ask('emulator-late') == {key: 'test' for key in KEYS}

    # The first writer wins; a second claim returns the stored record.
    users.document('emulator-race').set({})
    won = arms.claim_arm('emulator-race', KEYS[0], 'control', platform='ios', build=7, now=NOW)
    lost = arms.claim_arm('emulator-race', KEYS[0], 'test', platform='android', build=9, now=NOW)
    assert won == lost and lost['arm'] == 'control' and lost['platform'] == 'ios', (won, lost)

    # A profile that is gone is not assigned, marked or recreated.
    assert arms.read_user('emulator-gone') is None
    assert arms.claim_arm('emulator-gone', KEYS[0], 'test', platform=None, build=None, now=NOW) is None
    arms.mark_exposed('emulator-gone', KEYS[0], NOW)
    assert ask('emulator-gone') == {}
    assert not users.document('emulator-gone').get().exists
    print('flag experiments emulator check: OK')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
