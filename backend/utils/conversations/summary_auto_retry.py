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
from database.guarded_scan import GuardedScan, Outcome, ScanPass
from models.finalization_owner import python_owns_finalization
from utils.async_tasks import gather_safe
from utils.conversations import media_disclosure, speaker_budget, transcribing_hold
from utils.conversations.layer import read_product
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.llm.usage_tracker import meter_tokens
from utils.observability import recovery
from utils.observability.reasons import ReasonFamily, SummaryAutoRetryOutcome, reason_label
from utils.other.request_deadline import REPROCESS_REQUEST_BUDGET_SECONDS, reset_request_deadline, set_request_deadline

logger = logging.getLogger(__name__)

# 96 passes a day x 6 retries covers the 500/day global cap; 3 at a time keeps one pass
# within two reprocess budgets (2 x 165 s), well inside the 600 s attempt deadline.
PAGE_SIZE = 25
PER_PASS = 6
CONCURRENCY = 3
# A claim that raises leaves its row due. A pass reads past such rows (SCA-7909): while a page was full,
# fewer than PAGE_SIZE rows left the queue and fewer than PER_PASS were claimed, it reads the next page,
# up to MAX_PAGES. A pass whose rows settle reads one page, as before.
MAX_PAGES = 4
CLAIM_SCAN: GuardedScan[Any] = GuardedScan('summary_auto_retry', page_size=PAGE_SIZE, max_pages=MAX_PAGES)

OUTCOMES = frozenset(outcome.value for outcome in SummaryAutoRetryOutcome)
SUMMARY_AUTO_RETRY_TOTAL = Counter(
    'omi_summary_auto_retry_total', 'Automatic summary retry sweep rows by closed outcome', ['outcome']
)
for _outcome in SummaryAutoRetryOutcome:
    SUMMARY_AUTO_RETRY_TOTAL.labels(
        outcome=reason_label(ReasonFamily.SUMMARY_AUTO_RETRY, _outcome, SummaryAutoRetryOutcome)
    )
SUMMARY_AUTO_RETRY_LLM_TOKENS_TOTAL = Counter(
    'omi_summary_auto_retry_llm_tokens_total',
    'LLM tokens metered inside automatic summary retries (rate card x tokens = spend)',
    ['model', 'kind'],
)

# run_claimed_retry(uid, attention_item_id, operation, background_tasks, *, first_party_only, automatic) -> None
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


def _scan_key(snapshot: Any) -> tuple[Any, str]:
    return (snapshot.to_dict() or {}).get(arm.DUE), snapshot.reference.path


def _claim_one(uid: str, conversation_id: str) -> tuple[str, dict[str, Any] | None, str | None]:
    if account_deletion_blocks_user_work(uid, fresh=True):
        return queue.claim(uid, conversation_id, None, None, 'skipped_account')
    product = read_product(conversations_db.get_conversation, uid, conversation_id)
    reason = product_skip_reason(product)
    if product and not reason:
        # Before the daily budget is spent. A state that cannot be read raises, so the row stays due.
        card = media_disclosure.read_card(uid, conversation_id, product, owner=True, strict_date=True)
        if card.releasing:
            raise media_disclosure.CardUnreadable
        if card.view is None or card.holds_deleted:
            reason = 'skipped_privacy'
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
        with meter_tokens() as meter, speaker_budget.path('auto_retry'):
            try:
                runner(uid, item_id, operation, tasks, first_party_only=True, automatic=True)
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


def _claim_pass(now: datetime, tally: Tally[str], claimed: list) -> ScanPass | None:
    """Claim serially through the guarded scan; the kill switch is read per pass and off reads nothing."""
    if not arm.enabled():
        return None

    def handle(snapshot: Any) -> Outcome:
        try:
            uid = snapshot.reference.parent.parent.id
            outcome, operation, item_id = _claim_one(uid, snapshot.id)
        except Exception as error:  # Counted here and by the scan, which moves on to the next row.
            logger.warning('event=summary_auto_retry_claim outcome=error exception_type=%s', type(error).__name__)
            tally['error'] += 1
            raise
        tally[outcome] += 1
        if outcome == 'claimed' and operation is not None:
            claimed.append((uid, item_id, operation))
        # Every other outcome clears or moves the due clock, or found it already moved. A globally capped
        # row stays due and is offered first next pass; the cap also stops this one.
        return Outcome.HELD if outcome == 'capped_global' else Outcome.PROGRESSED

    return CLAIM_SCAN.run(
        lambda after, size: queue.due_page(now, size, after=after),
        handle,
        _scan_key,
        stop=lambda: tally['capped_global'] > 0 or len(claimed) >= PER_PASS,
    )


async def run_pass(runner: Runner, *, now: datetime | None = None) -> dict[str, int]:
    """One bounded sweep pass; returns closed outcome counts (no user data)."""
    now = now or datetime.now(timezone.utc)
    tally: Tally[str] = Tally()
    claimed: list[tuple[str, str | None, dict[str, Any]]] = []
    try:
        scan = await run_blocking(db_executor, _claim_pass, now, tally, claimed)
    except Exception:
        recovery.record('summary_auto_retry', 0, 1)
        SUMMARY_AUTO_RETRY_TOTAL.labels(outcome='error').inc()
        raise
    if scan is None:
        return {'disabled': 1}
    tally['candidates'] = scan.read
    results = await gather_safe(
        *(run_blocking(postprocess_executor, _run_one, uid, item_id, op, runner) for uid, item_id, op in claimed),
        label='summary_auto_retry',
        max_concurrency=CONCURRENCY,
    )
    for (uid, _, _), result in zip(claimed, results, strict=True):
        if not result.ok or result.value is None:
            tally['failed'] += 1
            continue
        outcome, tasks, meter = result.value
        tally[outcome] += 1
        _record_tokens(meter)
        try:
            for task in tasks.tasks:
                if await run_blocking(db_executor, account_deletion_blocks_user_work, uid, fresh=True):
                    break
                await task()
        except Exception as error:
            logger.warning('event=summary_auto_retry_effects outcome=error exception_type=%s', type(error).__name__)
    recovery.record('summary_auto_retry', tally['succeeded'], tally['failed'] + tally['error'])
    for outcome, count in tally.items():
        if outcome in OUTCOMES:
            SUMMARY_AUTO_RETRY_TOTAL.labels(
                outcome=reason_label(ReasonFamily.SUMMARY_AUTO_RETRY, outcome, SummaryAutoRetryOutcome)
            ).inc(count)
    logger.info('event=summary_auto_retry_pass %s', ' '.join(f'{key}={value}' for key, value in sorted(tally.items())))
    return dict(tally)
