"""The daily limit on extra late-words notes runs, claimed on a real Firestore emulator (SCA-10978).

Run with the other proofs through ``scripts/run-emulator-proofs.sh``. No cloud credentials or production
documents are used.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from config import refactor_modes
from database import late_notes_budget
from database.outbox import Claim, Outcome
from database.outbox_firestore import ENRICHMENT_OUTBOX
from tests.integration.test_enrichment_outbox_contract_emulator import outbox  # noqa: F401
from tests.integration.test_sync_reprocess_emulator import loopback_only_network, store  # noqa: F401
from utils.sync import reprocess

pytestmark = pytest.mark.integration


def test_two_claims_at_once_take_the_last_run_once(outbox, monkeypatch):  # noqa: F811
    client, uid, _tasks = outbox
    now = time.time()
    monkeypatch.setattr(refactor_modes, 'GO_LATE_NOTES_DAILY_LIMIT', 3)
    day = client.collection(late_notes_budget.COLLECTION).document(
        datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d')
    )
    refs = {}
    for conversation_id in ('a', 'b'):
        client.document(f'users/{uid}/conversations/{conversation_id}').set({'created_at': datetime.now(timezone.utc)})
        reprocess.mark(uid, conversation_id, 'en', now=now - 7200)
        key = reprocess.key(uid, conversation_id)
        refs[key] = client.collection(reprocess.COLLECTION).document(key)
        version = refs[key].get().get('version')
        refs[key].update({'summary_seen': True, 'go_late': {'tasks': 'keep', 'extra': True, 'version': version}})
    before = {key: ref.get().to_dict() for key, ref in refs.items()}
    start = threading.Barrier(len(refs))

    def claim(key):
        start.wait(10)
        return ENRICHMENT_OUTBOX.claim_key(key, before[key]['task_token'], 120, now=now)

    try:
        day.set({'count': 2})
        with ThreadPoolExecutor(len(refs)) as pool:
            outcomes = dict(zip(refs, pool.map(claim, refs)))
        assert day.get().get('count') == 3
        (won,) = [key for key, outcome in outcomes.items() if isinstance(outcome, Claim)]
        (waits,) = [key for key, outcome in outcomes.items() if outcome is Outcome.DEFERRED]
        assert refs[won].get().get('claim_attempts') == 1
        row = refs[waits].get().to_dict()
        assert row['due_at'] >= (now // 86400 + 1) * 86400 and row['go_late']['waiting'] is True
        assert not row.get('owner') and not row.get('claim_attempts') and row['version'] == before[waits]['version']
    finally:
        day.delete()
        for ref in refs.values():
            ref.delete()
