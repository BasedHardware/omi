"""SCA-10304: keep-source canary telemetry is closed-label, unsampled and admission-faithful."""

import hashlib
import json
from pathlib import Path
import random
import re
import string

import pytest
import yaml

from config.sync_finalize import (
    ADMISSIONS,
    COHORTS,
    CUSTODY_KEEP_EXCLUDED_OWNERS_ENV,
    CUSTODY_KEEPS_SOURCE_OWNERS_ENV,
    custody_keep_admission,
    custody_keep_cohort,
    sync_bridge_custody_keeps_source,
)
from utils.sync import custody_keep_metrics as keep_metrics

ENV = CUSTODY_KEEPS_SOURCE_OWNERS_ENV
TAG_U = hashlib.sha256(b'u').hexdigest()[:12]  # owner 'u' sits in hash bucket 46


@pytest.fixture(autouse=True)
def nobody_excluded(monkeypatch):
    monkeypatch.setenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, 'count:0')


def _signal(cohort, signal):
    return keep_metrics.OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL.labels(cohort=cohort, signal=signal)._value.get()


@pytest.mark.parametrize(
    'value, expected',
    [
        (f'{TAG_U},pct:47', 'fixed_tag'),  # fixed wins the overlap with the bucket
        (f'*,pct:47,{TAG_U}', 'fixed_tag'),  # and with the wildcard
        ('pct:47', 'percent'),
        ('other,pct:47', 'percent'),
        ('*,pct:47', 'percent'),  # the bucket stays separable under *
        ('*', 'wildcard'),
        ('*,pct:46', 'wildcard'),
        ('pct:46', None),  # refusal: bucket 46 is not below 46
        ('pct:5,144988748e30', None),
        ('u', None),  # a raw uid is not a tag
        ('', None),
        (None, None),
    ],
)
def test_admission_names_the_entry_that_admits(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, value)
    assert custody_keep_admission('u') == expected
    assert sync_bridge_custody_keeps_source('u') is (expected is not None)
    assert custody_keep_cohort('u') == (expected or 'other')


OTHER_TAG = hashlib.sha256(b'someone-else').hexdigest()[:12]


@pytest.mark.parametrize('setting', [TAG_U, 'pct:100', '*', f'*,pct:100,{TAG_U}'])
@pytest.mark.parametrize('excluded', [f'count:1,{TAG_U}', f' COUNT:2 , {OTHER_TAG}, {TAG_U.upper()}\n'])
def test_an_excluded_owner_is_never_admitted(monkeypatch, setting, excluded):
    monkeypatch.setenv(ENV, setting)
    assert sync_bridge_custody_keeps_source('u')
    monkeypatch.setenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, excluded)
    assert custody_keep_admission('u') is None
    assert custody_keep_cohort('u') == 'other'
    assert not sync_bridge_custody_keeps_source('u')


def test_the_exclusion_list_touches_nobody_else(monkeypatch):
    monkeypatch.setenv(ENV, 'pct:50')
    owners = [f'owner-{i}' for i in range(400)]
    before = {owner for owner in owners if sync_bridge_custody_keeps_source(owner)}
    listed = sorted(before)[:50] + sorted(set(owners) - before)[:50]
    tags = [hashlib.sha256(owner.encode()).hexdigest()[:12] for owner in listed]
    monkeypatch.setenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, ','.join([f'count:{len(tags)}', *tags]))
    assert {owner for owner in owners if sync_bridge_custody_keeps_source(owner)} == before - set(listed)


@pytest.mark.parametrize(
    'excluded',
    [
        None,  # not bound
        '',
        '   ',
        OTHER_TAG,  # no count
        'count:0,',
        f'count:2,{OTHER_TAG}',  # cut off after the first tag
        f'count:2,{OTHER_TAG},{TAG_U[:7]}',  # cut inside a tag
        f'count:1,{OTHER_TAG},{TAG_U}',
        f'count:2,{OTHER_TAG},',
        f'count:2,{OTHER_TAG},{OTHER_TAG}',  # one tag twice hides a missing one
        f'count:1,{OTHER_TAG},{OTHER_TAG}',
        'count:1,someone-else',  # a raw id is not a tag
        'count:-1',
        'count:x',
        f'{OTHER_TAG},count:1',
        '*',
    ],
)
@pytest.mark.parametrize('setting', [TAG_U, 'pct:100', '*'])
def test_without_a_complete_exclusion_list_nobody_is_admitted(monkeypatch, setting, excluded):
    monkeypatch.setenv(ENV, setting)
    if excluded is None:
        monkeypatch.delenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV)
    else:
        monkeypatch.setenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, excluded)
    assert custody_keep_admission('u') is None


@pytest.mark.parametrize('value', ['*', f'{TAG_U}', 'pct:100', ''])
def test_missing_uid_is_never_admitted(monkeypatch, value):
    monkeypatch.setenv(ENV, value)
    assert custody_keep_admission('') is None
    assert custody_keep_cohort('') == 'other'
    assert not sync_bridge_custody_keeps_source('')


def test_admission_preserves_the_keep_decision_for_any_setting(monkeypatch):
    """The label is only a name: admitted iff the pre-change rule admitted."""

    def legacy(uid):
        listed = {tag.strip().lower() for tag in (ENV_VALUE or '').split(',')}
        listed.discard('')
        if not uid:
            return False
        if '*' in listed:
            return True
        digest = hashlib.sha256(str(uid).encode()).hexdigest()

        def bucket(entry):
            raw = entry[len('pct:') :].strip()
            if not raw.isascii() or not raw.isdigit():
                return False
            raw = raw.lstrip('0') or '0'
            return len(raw) <= 3 and int(raw) <= 100 and int(digest[:8], 16) % 100 < int(raw)

        return digest[:12] in listed or any(bucket(e) for e in listed if e.startswith('pct:'))

    rng = random.Random(10304)
    uids = [f'owner-{i}' for i in range(300)] + ['u', '']
    tags = [hashlib.sha256(uid.encode()).hexdigest()[:12] for uid in uids[:20]]
    pool = ['*', 'pct:5', 'pct:0', 'pct:100', 'pct:x', 'pct:', 'junk', ' PCT:50 ', *tags]
    for _ in range(60):
        ENV_VALUE = ','.join(rng.sample(pool, rng.randint(0, 4)))
        monkeypatch.setenv(ENV, ENV_VALUE)
        for uid in uids:
            assert sync_bridge_custody_keeps_source(uid) is legacy(uid), (ENV_VALUE, uid)
            assert custody_keep_cohort(uid) in COHORTS


def test_labels_are_closed_and_bounded(monkeypatch):
    rng = random.Random(4)
    for _ in range(200):
        monkeypatch.setenv(ENV, ''.join(rng.choice(string.printable) for _ in range(rng.randint(0, 40))))
        assert custody_keep_cohort(''.join(rng.choice(string.ascii_letters) for _ in range(8))) in COHORTS
    assert ADMISSIONS == ('fixed_tag', 'percent', 'wildcard')
    assert COHORTS == ('fixed_tag', 'percent', 'wildcard', 'other')
    assert tuple(keep_metrics.OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL._labelnames) == ('reason', 'admission')
    assert tuple(keep_metrics.OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL._labelnames) == ('cohort', 'signal')
    for counter, ceiling in (
        (keep_metrics.OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL, len(ADMISSIONS)),
        (keep_metrics.OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL, len(COHORTS) * len(keep_metrics.CUSTODY_COHORT_SIGNALS)),
    ):
        (family,) = counter.collect()
        series = {tuple(sorted(s.labels.items())) for s in family.samples if s.name.endswith('_total')}
        assert len(series) == ceiling  # pre-registered: missing data reads 0, not absent


def test_cohort_signal_counts_membership_and_ignores_unknown_signals(monkeypatch):
    monkeypatch.setenv(ENV, 'pct:47')
    before = {c: _signal(c, 'summary_first') for c in COHORTS}
    keep_metrics.record_custody_cohort_signal('u', 'summary_first')
    keep_metrics.record_custody_cohort_signal('', 'summary_first')  # missing uid -> other
    keep_metrics.record_custody_cohort_signal('u', 'uid-u')  # not a closed signal: dropped
    after = {c: _signal(c, 'summary_first') for c in COHORTS}
    assert {c: after[c] - before[c] for c in COHORTS} == {'fixed_tag': 0, 'percent': 1, 'wildcard': 0, 'other': 1}
    (family,) = keep_metrics.OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL.collect()
    assert all(s.labels['signal'] in keep_metrics.CUSTODY_COHORT_SIGNALS for s in family.samples)


def test_only_closed_aggregate_series_receive_the_canary_events(monkeypatch):
    # Synthetic owner inside the first five buckets. No conversation key enters telemetry.
    owner = next(str(i) for i in range(1000) if int(hashlib.sha256(str(i).encode()).hexdigest()[:8], 16) % 100 < 5)
    tag = hashlib.sha256(owner.encode()).hexdigest()[:12]
    counts = {
        label: keep_metrics.OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL.labels(reason='v3_custody', admission=label)
        for label in ADMISSIONS
    }
    before = {label: counter._value.get() for label, counter in counts.items()}
    for config, events in [('pct:5', 500), (f'{tag},pct:5', 1), ('*', 1), ('pct:0', 1), ('pct:bad', 1), ('', 1)]:
        monkeypatch.setenv(ENV, config)
        admission = custody_keep_admission(owner)
        if admission is not None:
            for _ in range(events):
                keep_metrics.record_custody_keep(admission)
    assert {k: counter._value.get() - before[k] for k, counter in counts.items()} == {
        'fixed_tag': 1,
        'percent': 500,
        'wildcard': 1,
    }


def test_unrecognized_admission_cannot_create_a_series():
    lost = keep_metrics.OMI_SYNC_CUSTODY_TELEMETRY_ERRORS_TOTAL
    before = lost._value.get()
    keep_metrics.record_custody_keep('unexpected')
    assert lost._value.get() == before + 1
    (family,) = keep_metrics.OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL.collect()
    assert {s.labels['admission'] for s in family.samples} == set(ADMISSIONS)


def test_cohort_signal_never_fails_the_caller(monkeypatch):
    def boom(_uid):
        raise RuntimeError('fixture')

    monkeypatch.setattr(keep_metrics, 'custody_keep_cohort', boom)
    lost = keep_metrics.OMI_SYNC_CUSTODY_TELEMETRY_ERRORS_TOTAL
    before = lost._value.get()
    keep_metrics.record_custody_cohort_signal('u', 'summary_first')
    assert lost._value.get() == before + 1


def test_registry_failure_emits_only_a_static_warning(monkeypatch, caplog):
    def boom():
        raise RuntimeError('sensitive exception detail')

    monkeypatch.setattr(keep_metrics.OMI_SYNC_CUSTODY_TELEMETRY_ERRORS_TOTAL, 'inc', boom)
    keep_metrics.record_custody_keep('unexpected')
    assert caplog.messages == ['event=sync_custody_telemetry outcome=unknown']


BACKEND = Path(__file__).resolve().parents[2]
NAMES = (
    'omi_sync_bridge_kept_source_total',
    'omi_sync_custody_cohort_signals_total',
    'omi_sync_custody_telemetry_errors_total',
)


def _keep_regexes(node):
    if isinstance(node, dict):
        if node.get('action') == 'keep' and isinstance(node.get('regex'), str):
            yield node['regex']
        for value in node.values():
            yield from _keep_regexes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _keep_regexes(value)


@pytest.mark.parametrize(
    'profile',
    [
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
        'cloud_run_gmp_backend_integration.yaml',
    ],
)
def test_cloud_run_profiles_keep_all_counters_wherever_they_keep_the_bridge_counters(profile):
    docs = list(yaml.safe_load_all((BACKEND / 'deploy' / profile).read_text()))
    keeping = [r for doc in docs for r in _keep_regexes(doc) if re.fullmatch(r, 'omi_sync_bridge_retraction_total')]
    assert keeping, f'{profile} no longer keeps the bridge counters; update this test'
    for regex in keeping:
        for name in NAMES:
            assert re.fullmatch(regex, name), (profile, name)


@pytest.mark.parametrize(
    'values', ['charts/pusher/prod_omi_pusher_values.yaml', 'charts/backend-listen/prod_omi_backend_listen_values.yaml']
)
def test_gke_allowlists_name_all_counters(values):
    text = (BACKEND / values).read_text()
    for name in NAMES:
        assert f'- {name.removesuffix("_total")}\n' in text, (values, name)


def test_all_counters_are_declared_in_the_inventory():
    inventory = json.loads((BACKEND / 'charts/monitoring/metric-inventory.prod.json').read_text())
    assert set(NAMES) <= set(inventory['declared_metrics'])
