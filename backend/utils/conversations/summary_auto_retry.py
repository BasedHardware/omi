"""Automatic summary retry sweep (SCA-6950).

One bounded pass per Scheduler tick: read armed rows by their due clock, claim each
through the shared generation-fenced retry claim, then run the claimed retries through
the same runner the attention Retry uses. Claims are serial and cheap; retries run a
few at a time, each under the reprocess request budget. Caps and the per-input attempt
marker live in ``database.summary_auto_retry``; arming lives in its writers.
"""

from __future__ import annotations

import logging
from collections import Counter as Tally
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import BackgroundTasks
from prometheus_client import Counter

from config import historical_tier
from database import conversations as conversations_db
from database import processing_attention as attention
from database import summary_auto_retry as queue
from database import summary_auto_retry_arm as arm
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversations_v3_processing import processing_hash
from models.finalization_owner import python_owns_finalization
from utils.async_tasks import gather_safe
from utils.conversations import transcribing_hold
from utils.conversations.layer import read_product
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.llm.usage_tracker import meter_tokens
from utils.other.request_deadline import REPROCESS_REQUEST_BUDGET_SECONDS, reset_request_deadline, set_request_deadline

logger = logging.getLogger(__name__)

# 96 passes a day x 6 retries covers the 500/day global cap; 3 at a time keeps one pass
# within two reprocess budgets (2 x 165 s), well inside the 600 s attempt deadline.
PAGE_SIZE = 25
PER_PASS = 6
CONCURRENCY = 3

OUTCOMES = (
    'claimed',
    'succeeded',
    'failed',
    'capped_global',
    'capped_owner',
    'deferred_busy',
    'deferred_changed',
    'skipped_already_attempted',
    'skipped_account',
    'skipped_aged',
    'skipped_byok',
    'skipped_claim_rejected',
    'skipped_historical',
    'skipped_missing',
    'skipped_no_speech',
    'skipped_not_due',
    'skipped_not_owned',
    'skipped_not_retryable',
    'skipped_privacy',
    'skipped_resolved',
    'skipped_terminal',
    'skipped_transcription_pending',
    'error',
)
SUMMARY_AUTO_RETRY_TOTAL = Counter(
    'omi_summary_auto_retry_total', 'Automatic summary retry sweep rows by closed outcome', ['outcome']
)
for _outcome in OUTCOMES:
    SUMMARY_AUTO_RETRY_TOTAL.labels(outcome=_outcome)
SUMMARY_AUTO_RETRY_LLM_TOKENS_TOTAL = Counter(
    'omi_summary_auto_retry_llm_tokens_total',
    'LLM tokens metered inside automatic summary retries (rate card x tokens = spend)',
    ['model', 'kind'],
)

# run_claimed_retry(uid, attention_item_id, operation, background_tasks, *, first_party_only) -> None
Runner = Callable[..., None]


def product_skip_reason(product: dict[str, Any] | None) -> str | None:
    """Decrypted-row checks: the same refusals reprocess applies, plus no live/hidden revival."""
    if not product or conversations_db.is_soft_deleted(product):
        return 'skipped_missing'
    if (
        any(product.get(key) for key in ('discarded', 'is_locked', 'deferred', 'client_processing'))
        or product.get('terminal_no_derived_effects')
        or product.get('processing_state') == 'local_pending'
        or not python_owns_finalization(product)
    ):
        return 'skipped_not_owned'
    if product.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}:
        return 'skipped_privacy'
    if historical_tier.is_historical(product):
        return 'skipped_historical'
    if transcribing_hold.retry_pending(product):
        return 'skipped_transcription_pending'  # Summary retry cannot transcribe; no STT here.
    if not product.get('transcript_segments'):
        return 'skipped_no_speech'
    return None


def attempt_key(product: dict[str, Any]) -> str:
    """One automatic attempt per input: finalization generation plus transcript content."""
    return attention.generation(product) + '|' + processing_hash(product)


def _due_candidates(now: datetime) -> list[Any] | None:
    """The kill switch is read per pass; off reads nothing."""
    return queue.due_page(now, PAGE_SIZE) if arm.enabled() else None


def _claim_one(uid: str, conversation_id: str) -> tuple[str, dict[str, Any] | None, str | None]:
    if account_deletion_blocks_user_work(uid, fresh=True):
        return queue.claim(uid, conversation_id, None, None, 'skipped_account')
    product = read_product(conversations_db.get_conversation, uid, conversation_id)
    reason = product_skip_reason(product)
    generation = attention.generation(product) if product else None
    key = attempt_key(product) if product and not reason else None
    return queue.claim(uid, conversation_id, generation, key, reason)


def _run_one(
    uid: str, item_id: str | None, operation: dict[str, Any], runner: Runner
) -> tuple[str, BackgroundTasks, list]:
    tasks = BackgroundTasks()
    # Claims can wait behind earlier retries in the pass: re-check deletion right before
    # conversation content can reach the model (the v3 notes path also fences admission).
    if account_deletion_blocks_user_work(uid, fresh=True):
        attention.finish(uid, operation, 'failed', item_id)
        return 'skipped_account', tasks, []
    deadline = set_request_deadline(REPROCESS_REQUEST_BUDGET_SECONDS)
    try:
        with meter_tokens() as meter:
            try:
                runner(uid, item_id, operation, tasks, first_party_only=True)
            except Exception as error:  # The runner already finished the claim as failed.
                logger.warning('event=summary_auto_retry_run outcome=failed exception_type=%s', type(error).__name__)
                return 'failed', tasks, list(meter)
            outcome = 'succeeded' if operation.get('state') == 'succeeded' else 'failed'
    finally:
        reset_request_deadline(deadline)
    if outcome == 'succeeded':
        try:
            queue.forget(uid, operation['conversation_id'])
        except Exception as error:  # Cleanup only; the next arm or the 7-day age check settles it.
            logger.warning('event=summary_auto_retry_forget outcome=error exception_type=%s', type(error).__name__)
    return outcome, tasks, list(meter)


def _record_tokens(meter: list) -> None:
    for model, input_tokens, output_tokens in meter:
        label = (model or 'unknown')[:64]
        SUMMARY_AUTO_RETRY_LLM_TOKENS_TOTAL.labels(model=label, kind='input').inc(max(0, input_tokens))
        SUMMARY_AUTO_RETRY_LLM_TOKENS_TOTAL.labels(model=label, kind='output').inc(max(0, output_tokens))


async def run_pass(runner: Runner, *, now: datetime | None = None) -> dict[str, int]:
    """One bounded sweep pass; returns closed outcome counts (no user data)."""
    now = now or datetime.now(timezone.utc)
    candidates = await run_blocking(db_executor, _due_candidates, now)
    if candidates is None:
        return {'disabled': 1}
    tally: Tally[str] = Tally()
    tally['candidates'] = len(candidates)
    claimed: list[tuple[str, str | None, dict[str, Any]]] = []
    for snapshot in candidates:
        uid = snapshot.reference.parent.parent.id
        try:
            outcome, operation, item_id = await run_blocking(db_executor, _claim_one, uid, snapshot.id)
        except Exception as error:
            logger.warning('event=summary_auto_retry_claim outcome=error exception_type=%s', type(error).__name__)
            outcome, operation, item_id = 'error', None, None
        tally[outcome] += 1
        if outcome == 'claimed' and operation is not None:
            claimed.append((uid, item_id, operation))
        if outcome == 'capped_global' or len(claimed) >= PER_PASS:
            break
    results = await gather_safe(
        *(run_blocking(postprocess_executor, _run_one, uid, item_id, op, runner) for uid, item_id, op in claimed),
        label='summary_auto_retry',
        max_concurrency=CONCURRENCY,
    )
    for result in results:
        if not result.ok or result.value is None:
            tally['failed'] += 1
            continue
        outcome, tasks, meter = result.value
        tally[outcome] += 1
        _record_tokens(meter)
        try:
            await tasks()  # Speaker learning and other post-retry effects, inside this request.
        except Exception as error:
            logger.warning('event=summary_auto_retry_effects outcome=error exception_type=%s', type(error).__name__)
    for outcome, count in tally.items():
        if outcome in OUTCOMES:
            SUMMARY_AUTO_RETRY_TOTAL.labels(outcome=outcome).inc(count)
    logger.info('event=summary_auto_retry_pass %s', ' '.join(f'{key}={value}' for key, value in sorted(tally.items())))
    return dict(tally)
