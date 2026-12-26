"""Shadow only. Compare completed passes, never supply a proposal or vote to the agent."""

from collections import Counter as Counts
from datetime import datetime, timezone
import logging
import os
import time

from prometheus_client import Counter, Histogram

from config import refactor_modes
from config.policy.batch import cohort_bucket
from database.review_store import fingerprint
from utils import dream_harness_transport as transport
from utils.agent_capabilities import verifiers

MODE = 'DREAM_EVIDENCE_REUSE_MODE'
PERCENT = 'DREAM_EVIDENCE_REUSE_PERCENT'
# A percentage cohort keeps its own salt; sharing one would move other cohorts' owners.
COHORT = 'dream-evidence-reuse'
logger = logging.getLogger(__name__)
PASSES = Counter('omi_dream_reuse_shadow_total', 'Paired owner runs by evidence coverage', ['result'])
COST = Counter('omi_dream_reuse_shadow_micro_usd_total', 'Live priced replacement value', ['lane', 'result'])
QUALITY = Counter('omi_dream_reuse_shadow_items_total', 'Paired supported proposal differences', ['result', 'item'])
OVERHEAD = Histogram('omi_dream_reuse_shadow_seconds', 'Local comparison work per pass')


def percent():
    """Share of Dream-eligible owners in the shadow; unset admits every owner, malformed admits none."""
    raw = os.getenv(PERCENT, '100').strip()
    if not raw.isascii() or not raw.isdigit() or int(raw) > 100:
        return 0
    return int(raw)


def sampled(uid):
    """Stable per-owner bucket, so widening the percent only ever adds owners."""
    return cohort_bucket(uid, COHORT, formula='modulo') < percent()


def start(uid):
    try:
        if not uid or refactor_modes.mode(MODE, 'shadow') != 'shadow' or not sampled(uid):
            return None
        return Shadow(uid)
    except Exception as exc:
        logger.warning('Dream shadow disabled exc=%s', type(exc).__name__)
    return None


def supported(report):
    """Only default-policy, complete pairs qualify. Every double no has an explicit outcome."""
    totals = report['verifier_outcomes']
    proposals = [row for rows in report['proposed'].values() for row in rows]
    rejected = {row['key'] for row in report['outcomes'] if row['status'] == 'verifier_disagree'}
    keys = {row['key'] for row in proposals}
    if (
        len(keys) != len(proposals)
        or not rejected <= keys
        or len(rejected) != totals.get('disagree', 0)
        or len(keys - rejected) != totals.get('agree', 0) + totals.get('split', 0)
        or totals.get('unverified')
    ):
        return None
    # Policy is downstream of verification. Compare the actual proposed operation.
    return {
        fingerprint({k: v for k, v in row.items() if k != 'policy'}) for row in proposals if row['key'] not in rejected
    }


class Shadow:
    def __init__(self, uid):
        self.uid = uid
        self.previous = None
        self.previous_report = None
        self.snapshot: dict[str, str] | None = None
        self.complete = True
        self.tools = []
        self.main = []
        self.verify = []
        self.inputs = []
        self.message_count = 0
        self.cost = Counts()
        self.elapsed = 0.0

    def prior(self, raw, source):
        # Loaded alongside previous notes. Never put this state into the model seed.
        try:
            self.previous = None
            if raw.get('success') and raw['expires_at'] > datetime.now(timezone.utc):
                self.previous = source.get('reuse_v1')
                self.previous_report = source
        except Exception:
            self.previous = None

    def tool(self, request, result):
        started = time.monotonic()
        try:
            if (
                result.get('errors')
                or result.get('truncated')
                or (result.get('counts') or {}).get('unavailable')
                or result.get('skipped_refs')
                or result.get('cursors')
                or ('results' in result and result.get('complete') is not True)
            ):
                self.complete = False
            # The default window is compared separately. Keep explicit bounds,
            # result membership, order and contents, including empty results.
            self.tools.append(
                fingerprint([request.model_dump(mode='json'), {k: v for k, v in result.items() if k != 'time_window'}])
            )
        except Exception:
            self.complete = False
        finally:
            self.elapsed += time.monotonic() - started

    def observe(self, request, result):
        started = time.monotonic()
        try:
            lane = request['model']
            if lane == transport.MAIN_LANE:
                # The growing assistant transcript is generated output. Compare
                # the fixed instructions/settings and the fresh tool trace instead.
                settings = {k: v for k, v in request.items() if k != 'messages'}
                self.main.append(fingerprint([settings, request['messages'][0]]))
                messages = request['messages']
                self.inputs.append(fingerprint(messages[self.message_count :]))
                self.message_count = len(messages)
                label = 'reasoning'
            elif lane == transport.VERIFY_LANE:
                # Includes role-specific system prompt, exact batch, schema and route.
                self.verify.append(fingerprint(request))
                label = 'verify'
            else:
                self.complete = False
                return
            if getattr(result, 'cost_status', None) == 'priced':
                self.cost[label] += result.cost_micro_usd
        except Exception:
            self.complete = False
        finally:
            self.elapsed += time.monotonic() - started

    def finish(self, session, dirty, support):
        started = time.monotonic()
        try:
            if (
                not self.complete
                or not self.main
                or not session.finish
                or session.rejections
                or session.unavailable
                or session.seed.get('unavailable_targets')
                or session.counters['tool:report_defect']
                or any(not row.get('version') for row in dirty)
                or len(session.staged) > 25
            ):
                return
            fences = {}
            for item in session.staged.values():
                pair = support[item.id]
                if (
                    not verifiers.is_default_policy(verifiers.policy_for(verifiers.item_kind(item)))
                    or len(pair) != 2
                    or any(type(v) is not bool for v in pair)
                    or not item.fences
                ):
                    return
                key = fingerprint(item.payload())
                fences[key] = item.fences
            if bool(fences) != bool(self.verify) or len(self.verify) % 2:
                return
            evidence = fingerprint(
                [
                    self.uid,
                    transport.DREAM_PROVIDER,
                    transport.DREAM_MODEL,
                    self.main,
                    session.seed,
                    vars(session.limits),
                    dirty,
                    session.records,
                    sorted(session.records.targets),
                    self.tools,
                ]
            )
            self.snapshot = {
                'evidence': evidence,
                'inputs': fingerprint(self.inputs),
                'window': fingerprint(session.context_window.describe()),
                'verification': fingerprint([self.verify, fences]),
            }
        except Exception as exc:
            logger.warning('Dream shadow skipped exc=%s', type(exc).__name__)
        finally:
            self.elapsed += time.monotonic() - started

    def record(self, report):
        # Only after lease-fenced settlement. Nothing here can change a live effect.
        try:
            current, previous = self.snapshot, self.previous
            if not current:
                result = 'incomplete'
            elif not previous or previous['evidence'] != current['evidence']:
                result = 'miss'
            else:
                if previous['window'] != current['window']:
                    result = 'window_shift'
                elif previous['inputs'] != current['inputs']:
                    result = 'history_changed'
                else:
                    result = 'exact'
            PASSES.labels(result).inc()
            for lane, micro in self.cost.items():
                outcome = result
                if (
                    lane == 'verify'
                    and previous
                    and current
                    and result in ('exact', 'window_shift', 'history_changed')
                    and previous['verification'] != current['verification']
                ):
                    outcome = 'miss'
                COST.labels(lane, outcome).inc(micro)
            OVERHEAD.observe(self.elapsed)
            if result in ('exact', 'window_shift', 'history_changed'):
                live = supported(report)
                candidate = supported(self.previous_report)
                if live is None or candidate is None:
                    return
                for item, count in (
                    ('live', len(live)),
                    ('candidate', len(candidate)),
                    ('missed', len(live - candidate)),
                    ('stale', len(candidate - live)),
                ):
                    QUALITY.labels(result, item).inc(count)
        except Exception as exc:
            logger.warning('Dream shadow comparison skipped exc=%s', type(exc).__name__)
