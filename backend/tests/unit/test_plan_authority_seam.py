"""A granted plan is a plan everywhere: the real grant writer against the real plan readers.

A paid plan lives in one of two fields of ``users/{uid}``: ``subscription`` (Stripe, Google Play)
or ``subscription_promo`` (a prepaid or partner grant). A reader that looks at the first alone
calls a prepaid owner free. The scans below fail when code starts reading the stored plan on its
own, or writes a plan without the fields every reader needs.
"""

import ast
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
import re

import pytest

from config import dream_agent, proactivity_v2
from config.subscription_promo import PROMO_FIELD
from database import shopify_prepaid_grants, users as users_db
from models.users import PlanType
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import fair_use
from utils.batch_pipeline import allowance_hold

BACKEND = Path(__file__).resolve().parents[2]
GO = BACKEND.parent / 'backend-go'
UID = 'synthetic-prepaid-owner'
NOW = datetime.now(timezone.utc).replace(microsecond=0)
FREE = {'plan': 'basic', 'status': 'active'}
LAPSED = {'plan': 'plus', 'status': 'active', 'current_period_end': int((NOW - timedelta(days=2)).timestamp())}

# Fields each kind of stored plan needs. Readers take a plan with no end as free.
PLAN_FIELDS = {'plan', 'status', 'current_period_start', 'current_period_end'}
PROMO_FIELDS = {'plan', 'status', 'granted_at', 'expires_at'}

# Modules that read the stored ``subscription`` and a plan without the grant, and why that is right.
# Adding a line here is a claim that a prepaid owner may be treated as free in that module.
PYTHON_STORED_ONLY = {
    'database/batch_pipeline_privacy.py': 'metric label only',
    'database/llm_gateway_accounting.py': 'cost label only',
    'database/llm_usage.py': 'cost label only',
    'llm_gateway/gateway/notes_operation_store.py': 'cost label only',
    'routers/users.py': 'reads the wire response or the Stripe row, entitlement comes from database.users',
    'utils/batch_pipeline/pendant_journal_service.py': 'a refusal leaves the ordinary upload in place',
    'utils/billing_reconciliation.py': 'compares the stored row with Stripe',
    'utils/flag_experiments.py': 'experiment audience',
    'utils/observability/renewal_observations.py': 'Stripe renewals only',
    'utils/other/auto_monthly_pushes.py': 'notice about a Stripe charge',
    'utils/other/silent_device_push.py': 'reminder audience, found by a query on the stored plan',
    'utils/other/skip_day_silence_push.py': 'reminder audience, found by a query on the stored plan',
    'utils/other/trial_decline_deferred_push.py': 'notice about a Stripe charge',
    'utils/processing_backlog_worker.py': 'Stripe event payload',
    'utils/superwall_revenue.py': 'Stripe event payload',
    'utils/support/account.py': 'prints the stored row',
    'utils/support/plan_correction.py': 'edits the stored row',
}
# The same claim for callers of ``get_user_subscription`` and ``get_existing_user_subscription``, which
# return the stored row. ``get_user_valid_subscription`` is the one that applies the grant.
PYTHON_STORED_ROW_CALLERS = {
    'routers/monthly_switch.py': 'changes the Stripe subscription',
    'routers/retention_offer.py': 'changes the Stripe subscription',
    'routers/superwall.py': 'reads the Stripe subscription id',
    'routers/support.py': 'staff view of the stored row',
    'routers/support_ops.py': 'staff view of the stored row',
    'routers/sync.py': 'metric label only',
    'routers/users.py': 'reads the Stripe row beside the valid plan',
    'routers/yearly_switch.py': 'changes the Stripe subscription',
    'services/users/account_deletion.py': 'cancels the Stripe subscription',
    'utils/auto_monthly_runner.py': 'changes the Stripe subscription',
    'utils/backfill_hours_cap.py': 'a miss lifts a daily cap, it never blocks',
    'utils/enrichment/held_backlog.py': 'orders background work; off by default',
    'utils/promotion_redemption.py': 'changes the Stripe subscription',
}
GO_STORED_ONLY = {
    'internal/adapters/gatewaystore/ledger.go': 'cost label only',
    'internal/adapters/listenbatch/fresh_capture.go': 'commercial first week only',
    'internal/adapters/listenbatch/fresh_policy.go': 'Plus warning route only',
    'internal/adapters/paymentstailstore/store.go': 'Stripe and referral row',
    'internal/adapters/reviewstore/changes.go': 'apid leaves the Dream audience at its default, everyone',
    'internal/adapters/speakerstailstore/custody.go': 'journal custody, same rule as Python; not routed',
    'internal/api/entitlements/rules/plan.go': 'parses the stored row; PromoFloor applies the grant',
    'internal/api/payments/rules/plan.go': 'parses the stored row',
}


@pytest.fixture(params=[FREE, LAPSED, None], ids=['free', 'lapsed', 'no-subscription'])
def prepaid(request, monkeypatch):
    """The user document before and after the real writer claims a grant for it."""
    before = {} if request.param is None else {'subscription': dict(request.param)}
    store = StrictFirestore({('users', UID): dict(before)})
    store.rows[(shopify_prepaid_grants.COLLECTION, 'grant')] = {
        'status': 'unclaimed',
        'days': 30,
        'plan': 'unlimited_v2',
        'order_id': 'synthetic-order',
    }
    outcome, ends_at = shopify_prepaid_grants.claim_grant(
        'grant', UID, method='test', now=NOW - timedelta(minutes=1), firestore_client=store
    )
    assert outcome == shopify_prepaid_grants.CLAIMED and ends_at
    monkeypatch.setattr(users_db, 'db', store)
    return before, dict(store.rows[('users', UID)])


def test_the_grant_writer_sets_every_field_readers_need(prepaid):
    assert PROMO_FIELDS <= set(prepaid[1][PROMO_FIELD])
    assert users_db.get_user_valid_subscription(UID, provision=False).plan == PlanType.unlimited_v2


def test_parked_audio_is_offered_again_after_a_grant(prepaid):
    before, after = prepaid
    now = NOW.timestamp()
    assert allowance_hold.generation(after, now) != allowance_hold.generation(before, now)
    assert allowance_hold.authority(after, now) != allowance_hold.authority(before, now)
    assert not allowance_hold.plain_free(after, now)
    # A grant that ended or was revoked is no authority.
    ended = NOW.timestamp() + 60 * 86400
    revoked = {**after, PROMO_FIELD: {**after[PROMO_FIELD], 'status': 'revoked'}}
    assert allowance_hold.authority(after, ended) == allowance_hold.authority(before, ended)
    assert allowance_hold.generation(revoked, now) == allowance_hold.generation(before, now)


def test_speech_limits_follow_the_granted_plan(prepaid):
    assert fair_use.fair_use_caps_for_user(UID) == fair_use.fair_use_caps_for_plan(PlanType.unlimited_v2)


def test_paid_features_admit_the_granted_plan(prepaid, monkeypatch):
    before, after = prepaid
    monkeypatch.setenv('DREAM_AGENT_ELIGIBILITY', 'paid')
    monkeypatch.setenv('DREAM_AGENT_PAID_PERCENT', '100')
    monkeypatch.setattr(dream_agent, 'allowlist_uids', lambda: [])
    assert dream_agent.eligible(UID, after)
    assert proactivity_v2.active_plan(before, NOW) == 'basic'
    assert proactivity_v2.active_plan(after, NOW) == 'unlimited_v2'


STORED_PLAN = re.compile(r"""\.get\(\s*['"]subscription['"]|\[['"]subscription['"]\]""")
PLAN_USE = re.compile(r"""PAID_PLAN_IDS|PAID_PLAN_TYPES|is_paid_plan|FREE_PLANS|\bPlanType\b|['"]plan['"]""")
STORED_ROW_CALL = re.compile(r'\bget_(?:existing_)?user_subscription(?:_and_fields\w*)?\s*[(,]')
GRANT_USE = re.compile(r'subscription_promo|PROMO_FIELD')
NOT_SERVED = {'tests', 'testing', 'scripts', 'node_modules'}


def _sources(root, folders, suffix):
    """(path from ``root``, text) of each production file that mentions a subscription."""
    for folder in folders:
        for path in [folder] if folder.is_file() else folder.rglob(f'*{suffix}'):
            if path.name.endswith(suffix) and not path.name.endswith('_test.go'):
                raw = path.read_bytes()
                if b'ubscription' in raw:
                    yield path.relative_to(root).as_posix(), raw.decode()


@lru_cache(maxsize=1)
def production_python():
    folders = [path for path in BACKEND.iterdir() if path.name not in NOT_SERVED and not path.name.startswith('.')]
    return tuple(_sources(BACKEND, folders, '.py'))


@lru_cache(maxsize=1)
def production_go():
    return tuple(_sources(GO, [GO / 'internal'], '.go'))


def test_every_reader_of_the_stored_plan_also_reads_the_grant():
    python = {
        name
        for name, text in production_python()
        if STORED_PLAN.search(text) and PLAN_USE.search(text) and not GRANT_USE.search(text)
    }
    callers = {
        name for name, text in production_python() if STORED_ROW_CALL.search(text) and not GRANT_USE.search(text)
    }
    go = {
        name
        for name, text in production_go()
        if re.search(r'\["subscription"\]|\(\w+, "subscription"\)|firestore:"subscription"', text)
        and '"plan"' in text
        and 'subscription_promo' not in text
    }
    hint = 'compose subscription_promo (config/subscription_promo.py, Go rules.PromoFloor), or list it with a reason'
    assert python == set(PYTHON_STORED_ONLY), hint
    assert callers == set(PYTHON_STORED_ROW_CALLERS), hint
    assert go == set(GO_STORED_ONLY), hint


def dict_keys(node):
    return {key.value for key in node.keys if isinstance(key, ast.Constant)}


def stored_plan_literals(text):
    """Each ``{'subscription': {...}}`` or grant dict literal that names a paid plan, as (kind, keys, line)."""
    tree = ast.parse(text)
    named = {
        target.id: node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            grant = isinstance(key, ast.Name) and key.id == 'PROMO_FIELD'
            field = PROMO_FIELD if grant else getattr(key, 'value', None)
            if field not in ('subscription', PROMO_FIELD):
                continue
            literal = named.get(value.id) if isinstance(value, ast.Name) else value
            if isinstance(literal, ast.Dict) and 'plan' in dict_keys(literal):
                yield field, dict_keys(literal), node.lineno


def test_every_plan_writer_sets_the_required_fields():
    required = {'subscription': PLAN_FIELDS, PROMO_FIELD: PROMO_FIELDS}
    found, missing = [], []
    for name, text in production_python():
        if "'plan'" not in text or not re.search(r"['\"]subscription['\"]\s*:|PROMO_FIELD|subscription_promo", text):
            continue
        for field, keys, line in stored_plan_literals(text):
            found.append(name)
            if required[field] - keys:
                missing.append((name, line, field, sorted(required[field] - keys)))
    for name, text in production_go():
        for match in re.finditer(r'"(subscription|subscription_promo)":\s*(?:row|map\[string\]any)\{([^{}]*)\}', text):
            keys = set(re.findall(r'"(\w+)":', match[2]))
            if 'plan' in keys:
                found.append(name)
                if required[match[1]] - keys:
                    missing.append((name, text.count('\n', 0, match.start()) + 1, sorted(required[match[1]] - keys)))
    # The scan is only a guard while it still sees the writers there are.
    assert {'database/shopify_prepaid_grants.py', 'internal/adapters/paymentstailstore/store.go'} <= set(found)
    assert not missing


def test_the_writer_scan_catches_an_omission():
    text = "promo = {'plan': 'plus', 'status': 'active'}\nupdate(ref, {PROMO_FIELD: promo})\n"
    [(field, keys, _)] = stored_plan_literals(text)
    assert field == PROMO_FIELD and PROMO_FIELDS - keys == {'granted_at', 'expires_at'}
