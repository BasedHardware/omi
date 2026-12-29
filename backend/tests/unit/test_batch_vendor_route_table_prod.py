"""The checked-in prod route table he-soniox-1225 (from ja-modulate-1218).

GPU first everywhere Parakeet serves; fresh English overflows to Modulate past the GPU SLO; other
GPU-capable languages stay on GPU. CJK, code-switched and Hebrew audio (und, zh, ko, yue, vi, th, he) starts on
Soniox; Japanese and every other language Parakeet cannot serve start on Modulate (~$0.05/h with
diarization against Soniox ~$0.10/h, plus free custom terms), each with the other vendor as failover.
BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED=false serves the previous table (every such language on Soniox).
Modulate keeps its daily cap (5000 audio-h, David 2026-11-16) and $0.06 list price. Soniox has no daily
cap: a paging alert on its daily audio hours replaces it, so growth never holds units on a cap. Runs the real parser and the real
selection over the file the runtime overlay serves as BATCH_VENDOR_ROUTE_TABLE. Hermetic.
"""

import functools
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from config import batch_pipeline_vendor_health as health_config
from config import batch_pipeline_vendor_overflow as overflow_config
from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from utils.batch_pipeline import (
    go_session,
    go_session_intake,
    intake,
    intake_support,
    record_provider,
    recovery_disposition,
)
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline import route_selection as rs
from utils.batch_pipeline import vendor_route_contracts as c
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt import _default_failover_routes
from utils.batch_pipeline.provider_stt_admission import SttRoute, resolve_route
from utils.observability.reasons import VendorHealthReason, VendorRouteReason as Reason
from utils.sync.legacy_dark import LegacySyncMode

BACKEND = Path(__file__).resolve().parents[2]
TABLE_PATH = BACKEND / 'deploy' / 'batch-pipeline' / 'vendor_route_table.prod.json'
PREVIOUS_PATH = BACKEND / 'deploy' / 'batch-pipeline' / 'vendor_route_table.soniox-unsupported-1127.json'
OVERLAY_PATH = BACKEND / 'deploy' / 'runtime_env' / 'prod.overlay.yaml'
SYNC_SERVICES = ('backend-sync', 'backend-sync-backfill', 'backend-integration')
MANIFEST_PATH = BACKEND / 'deploy' / 'runtime_env.yaml'
OVERFLOW_SETTINGS = ('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS', 'BATCH_VENDOR_HEALTH_THRESHOLDS')
# Concurrent requests each vendor allows our account (their consoles, read 2026-12-01): Modulate's batch
# model 500, Soniox 50 transcriptions. A slot bound at or above these is refused by the vendor, not by us.
VENDOR_CONCURRENCY_CAPS = {'modulate': 500, 'soniox': 50}
# The overlay may use at most this share of a vendor's own concurrency cap, so a burst or a slow hour on
# the vendor's side has room before the vendor refuses us.
VENDOR_CAP_HEADROOM_SHARE = 0.5
# Why 64 and 20 are pinned although config/batch_pipeline_vendor_health.py records trouble on 2026-11-30
# near 35-45 calls in flight (Modulate) and near 7 (Soniox). Those points were read during an unbounded
# admission-time ramp: Modulate's breaker then used a flat 30 s latency bound (it now grows with audio
# length), and Soniox's refusals came in three one-minute bursts of 244-284 new jobs, i.e. at its
# requests-a-minute limit, not at 7 in flight. A slot is held from mint to settle (about 14 s), so 64 and
# 20 slots are about 285 Modulate calls and 80 Soniox jobs a minute; production served 243-283 Modulate
# calls a minute (25 and 30 Nov) and 100-140 Soniox jobs a minute (24 and 25 Nov) without a refusal. The
# real vendors were not exercised at 64 and 20 in flight; a change of either number must restate this.
OVERLAY_SLOT_BOUNDS = {'modulate': 64, 'soniox': 20}
SUPPORTED = 'en'  # deployed Parakeet serves it, and it is the one overflow language
OTHER_SUPPORTED = 'de'  # Parakeet serves it; English-only overflow keeps it on GPU
UNSUPPORTED = 'ar'  # deployed Parakeet cannot; starts on Modulate
CJK = 'zh'  # deployed Parakeet cannot; starts on Soniox
# Soniox for CJK, code-switched and Hebrew audio; Japanese starts on Modulate (SCA-3656, 2026-12-18).
# ``multi``/unknown reaches vendor selection as ``und``.
SONIOX_FIRST = ('und', 'zh', 'ko', 'yue', 'vi', 'th', 'he')
MODULATE_FIRST = ('ja', 'ar', 'hi', 'tr', 'id', 'ca', 'gl', 'eu', 'cy', 'af', 'sq', 'bs', 'sw', 'xx')
LANGUAGES = ('en', 'de', 'ja', 'zh-TW', 'yue', 'xx', 'multi', 'und', '', None, 'pt-BR', 'EN', 'ar')
UID = 'synthetic-owner-1'


class Health:
    def __init__(self, down=()):
        self.down = set(down)

    def allows(self, service):
        if service in self.down:
            return False, VendorHealthReason.BREAKER_OPEN
        return True, VendorHealthReason.HEALTHY


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in c.FLAGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(rs, '_tables', rs._TableCache())
    monkeypatch.setattr(rs, '_health', c.AlwaysHealthy())


@pytest.fixture
def table():
    return c.RouteTable.from_dict(json.loads(TABLE_PATH.read_text()))


def _decide(table, language, *, down=()):
    rs.configure_health(Health(down=down))
    return rs.decide(table, language, byok=False, uid=UID)


def _serve(monkeypatch, *, down=()):
    """Serve the file as the configured table (the overflow helpers read the served table)."""
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE', TABLE_PATH.read_text())
    rs.configure_health(Health(down=down))


def test_the_file_is_the_standing_english_overflow_table(table):
    assert table.table_version == 'he-soniox-1225'
    assert table.selection == 'ordered'
    assert table.gpu_floor_percent == 0.0
    assert not table.routes['soniox'].failover_only and not table.routes['modulate'].failover_only
    assert [option.route for option in table.row_for('en').options] == ['gpu', 'modulate', 'soniox']
    assert [option.route for option in table.row_for(OTHER_SUPPORTED).options] == ['gpu']
    assert [option.route for option in table.row_for(UNSUPPORTED).options] == ['modulate', 'soniox']
    assert [option.route for option in table.row_for('ja').options] == ['modulate', 'soniox']
    for language in SONIOX_FIRST:
        assert [option.route for option in table.row_for(language).options] == ['soniox', 'modulate'], language


def test_the_split_changes_only_the_order_of_languages_parakeet_cannot_serve(table):
    # Kill-switch target: the previous file is today's table, and the split moves no GPU language.
    previous = c.RouteTable.from_dict(json.loads(PREVIOUS_PATH.read_text()))
    assert previous.table_version == 'soniox-unsupported-1127'
    assert previous.routes == table.routes
    split = {row.language_class for row in table.rows} - {row.language_class for row in previous.rows}
    assert split == set(SONIOX_FIRST)
    assert not any(c.route_capable(c.GPU, language) for language in split)
    # Japanese now uses the same Modulate-first row as other languages Parakeet cannot serve,
    # while the kill-switch table keeps Soniox-first.
    assert [option.route for option in table.row_for('ja').options] == ['modulate', 'soniox']
    assert [option.route for option in previous.row_for('ja').options] == ['soniox', 'modulate']


def test_modulate_spend_is_bounded_per_day_and_priced_at_list(table):
    # lead2 2026-11-04 (Luna P1 on #24637): a runaway-only bound. gpu_unsupported needs ~900
    # audio-h/day; David 2026-11-16 raised 3000 -> 5000 when RECENT English joined overflow during
    # the L4 stockout, leaving ~4000 audio-h/day of overflow before anything holds (~$300/day
    # worst case). A trip holds units with their audio; it never drops them. $ is table-driven at
    # the $0.06/audio-h list rate; the $50/day overflow-spend alert is the episode bound.
    modulate = table.routes['modulate']
    assert modulate.daily_audio_hours_cap == 5000.0
    assert modulate.price_usd_per_audio_hour == 0.06
    assert modulate.monthly_budget_usd is None
    assert table.routes['gpu'].daily_audio_hours_cap is None
    # Soniox starts unsupported-language units with no cap (David 2026-11-27): a paging alert on its daily
    # audio hours (omi-batch-soniox-daily-hours) is the bound, so user growth never holds units on a cap.
    soniox = table.routes['soniox']
    assert soniox.daily_audio_hours_cap is None and soniox.monthly_budget_usd is None
    assert soniox.price_usd_per_audio_hour == 0.12


@pytest.mark.parametrize('language', LANGUAGES)
def test_healthy_and_unsaturated_only_cjk_and_code_switched_languages_move(table, language):
    # Blank, 'multi' and GPU languages keep the builtin route until the ring saturates. Of the languages
    # Parakeet cannot serve, CJK and code-switched ones take Soniox; the rest keep Modulate, as builtin.
    decision = _decide(table, language)
    today = resolve_route(language, byok=False)
    if table.row_for(language).language_class in SONIOX_FIRST:
        assert (decision.selected, decision.route.stt_route) == ('soniox', 'provider')
        assert (today.stt_route, today.provider_service) == ('provider', 'modulate')
    elif table.row_for(language).language_class == c.GPU_UNSUPPORTED_CLASS:
        assert (decision.selected, decision.route.stt_route) == ('modulate', 'provider')
        assert decision.route.provider_service == today.provider_service == 'modulate'
    else:
        assert decision.route == today


def test_english_starts_on_gpu_and_may_overflow_later(table, monkeypatch):
    _serve(monkeypatch)
    decision = _decide(table, SUPPORTED)
    assert (decision.selected, decision.reason) == ('gpu', Reason.ORDERED)
    assert decision.route.stt_route == 'parakeet'
    assert rs.overflow_language(decision, SUPPORTED) == 'en'


@pytest.mark.parametrize('language', [OTHER_SUPPORTED, 'pt-BR', 'multi'])
def test_other_gpu_languages_stay_on_gpu_and_never_overflow(table, monkeypatch, language):
    _serve(monkeypatch)
    decision = _decide(table, language)
    assert decision.selected == 'gpu'
    assert decision.route == resolve_route(language, byok=False)
    assert rs.overflow_language(decision, language) is None


def test_overflow_takes_soniox_when_modulate_is_down(table, monkeypatch):
    # Soniox is a primary in the English row too, so a waiting English unit with Modulate down moves
    # to Soniox instead of waiting (needs both outages at once; Soniox's in-flight slots bound it).
    _soniox_admitted(monkeypatch)
    _serve(monkeypatch, down={'modulate'})
    assert rs.overflow_vendors(SUPPORTED) == ('soniox',)


@pytest.mark.parametrize('language', [*SONIOX_FIRST, 'zh-TW', 'ko_KR', 'he-IL'])
def test_cjk_and_code_switched_languages_start_on_soniox(table, language):
    decision = _decide(table, language)
    assert decision.selected == 'soniox' and decision.failover == ('modulate',)
    assert decision.route.stt_route == 'provider'
    assert decision.reason in {Reason.SOLE_CAPABLE, Reason.ORDERED}


@pytest.mark.parametrize('language', MODULATE_FIRST)
def test_other_languages_parakeet_cannot_serve_start_on_modulate(table, language):
    # The provider stage's strict-VAD speech floor (BATCH_VENDOR_MIN_SPEECH_SECONDS) gates every vendor call.
    assert table.row_for(language).language_class == c.GPU_UNSUPPORTED_CLASS
    decision = _decide(table, language)
    assert decision.selected == 'modulate' and decision.failover == ('soniox',)
    assert decision.route.stt_route == 'provider' and decision.route.provider_service == 'modulate'
    assert decision.reason == Reason.ORDERED


def _soniox_admitted(monkeypatch, admitted=True):
    real = c.provider_is_enabled
    monkeypatch.setattr(c, 'provider_is_enabled', lambda p, s: admitted if p == 'soniox' else real(p, s))


def test_soniox_down_starts_cjk_on_modulate(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    decision = _decide(table, CJK, down={'soniox'})
    assert (decision.selected, decision.reason) == ('modulate', Reason.ORDERED)


def test_modulate_down_starts_other_unsupported_languages_on_soniox(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    decision = _decide(table, UNSUPPORTED, down={'modulate'})
    assert (decision.selected, decision.reason) == ('soniox', Reason.ORDERED)


def test_overflow_prefers_modulate_over_soniox(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    _serve(monkeypatch)
    assert rs.overflow_vendors(SUPPORTED) == ('modulate', 'soniox')


@pytest.mark.parametrize('language,first', [(CJK, 'soniox'), (UNSUPPORTED, 'modulate')])
def test_all_vendors_down_starts_on_the_first_vendor_so_the_stage_holds_the_audio(table, monkeypatch, language, first):
    _soniox_admitted(monkeypatch)
    decision = _decide(table, language, down={'modulate', 'soniox'})
    assert (decision.selected, decision.reason) == (first, Reason.NO_HEALTHY_ROUTE)


def test_served_through_the_env_value(monkeypatch, table):
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE', json.dumps(json.loads(TABLE_PATH.read_text())))
    served, outcome = rs.current_table()
    assert served == table
    assert outcome.value == 'configured'


@pytest.mark.parametrize('switch', [None, 'true', 'false'])
def test_the_kill_switch_serves_the_previous_table(monkeypatch, table, switch):
    _serve(monkeypatch)
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE_PREVIOUS', PREVIOUS_PATH.read_text())
    if switch is not None:
        monkeypatch.setenv('BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED', switch)
    served, _outcome = rs.current_table()
    expected = 'soniox-unsupported-1127' if switch == 'false' else 'he-soniox-1225'
    assert served.table_version == expected
    # Off restores today's routing: every language Parakeet cannot serve starts on Soniox again.
    decision = _decide(served, UNSUPPORTED)
    assert decision.selected == ('soniox' if switch == 'false' else 'modulate')


def test_the_kill_switch_without_a_previous_table_keeps_the_table(monkeypatch, table):
    _serve(monkeypatch)
    monkeypatch.setenv('BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED', 'false')
    assert rs.current_table()[0] == table


@pytest.mark.parametrize('service', SYNC_SERVICES)
def test_the_runtime_overlay_serves_this_file_on_every_sync_service(service):
    # Durable: the backend train re-applies the overlay, so a deploy never drops the table. Admission
    # (backend-sync) and vendor execution (backend-integration) must read the same table, or the
    # executor's caps and failover list disagree with the route admission chose.
    overlay = yaml.safe_load(OVERLAY_PATH.read_text())
    env = overlay['overlay']['cloud_run']['services'][service]['env']
    served = json.loads(env['BATCH_VENDOR_ROUTE_TABLE']['value'])
    assert served == json.loads(TABLE_PATH.read_text())
    assert json.loads(env['BATCH_VENDOR_ROUTE_TABLE_PREVIOUS']['value']) == json.loads(PREVIOUS_PATH.read_text())
    assert env['BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED'] == {'value': 'true', 'category': 'ops_kill'}
    assert env['BATCH_VENDOR_PAID_SONIOX_FIRST_ENABLED'] == {'value': 'true', 'category': 'ops_kill'}


# --- overflow wait and vendor slots served in production (2026-12-01) -------------------------------


@functools.lru_cache(maxsize=None)
def _load_yaml(path):
    # One parse per file per run, with libyaml when PyYAML has it: the composed manifest is about
    # 360 KB and the pure-Python loader took over a second of CPU on it in CI.
    return yaml.load(path.read_text(), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader))


def _overlay_env(service):
    return _load_yaml(OVERLAY_PATH)['overlay']['cloud_run']['services'][service]['env']


@pytest.mark.parametrize('service', SYNC_SERVICES)
def test_the_overlay_serves_a_ten_minute_wait_the_reader_accepts(service, monkeypatch):
    # The reader keeps its 1200 s default for anything malformed or outside 60..21600, so pin the value
    # through the reader: admission stamps the due time with it and the pump moves by it.
    value = _overlay_env(service)['BATCH_VENDOR_OVERFLOW_ENTER_SECONDS']['value']
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS', value)
    assert overflow_config.thresholds() == (600.0, 300.0)
    assert overflow_config.SECONDS_MIN <= float(value) <= overflow_config.SECONDS_MAX


@pytest.mark.parametrize('service', SYNC_SERVICES)
def test_the_overlay_slot_bounds_parse_and_keep_half_of_each_vendor_cap_free(service):
    value = _overlay_env(service)['BATCH_VENDOR_HEALTH_THRESHOLDS']['value']
    settings = health_config.parse_settings(json.loads(value))  # raises ThresholdsInvalid when unusable
    # The serving ladder returns the same settings; a fresh ladder, so no other test sees this text.
    assert health_config._Ladder().resolve(value) == settings
    limits = {v: health_config.in_flight_limit(v, settings.for_vendor(v)) for v in VENDOR_CONCURRENCY_CAPS}
    assert limits == OVERLAY_SLOT_BOUNDS
    for vendor, cap in VENDOR_CONCURRENCY_CAPS.items():
        assert health_config.DEFAULT_MAX_IN_FLIGHT[vendor] <= limits[vendor] <= cap * VENDOR_CAP_HEADROOM_SHARE, vendor
    # Slots only: every breaker threshold stays at its default and no runway balance is entered.
    assert settings.default == health_config.Thresholds() and not settings.runway
    for vendor in VENDOR_CONCURRENCY_CAPS:
        assert json.loads(value)['vendors'][vendor] == {'max_in_flight': limits[vendor]}


def test_every_reader_serves_the_same_overflow_values_and_no_other_service_carries_them():
    # Admission (backend-sync, backend-sync-backfill) stamps the due time; the pump and the vendor
    # calls run on backend-integration. A split would stamp with one wait and move with another, or show two slot limits on one gauge.
    envs = [_overlay_env(service) for service in SYNC_SERVICES]
    for name in OVERFLOW_SETTINGS:
        assert len({json.dumps(env[name], sort_keys=True) for env in envs}) == 1, name
        assert envs[0][name]['category'] == 'config'
    prod = _load_yaml(MANIFEST_PATH)['environments']['prod']
    carriers = {
        f'{platform}/{service}'
        for platform in ('cloud_run', 'gke')
        for group in ('services', 'jobs')
        for service, spec in ((prod[platform].get(group) or {}) if platform == 'cloud_run' else prod[platform]).items()
        if isinstance(spec, dict) and set(OVERFLOW_SETTINGS) & set(spec.get('env') or {})
    }
    assert carriers == {f'cloud_run/{service}' for service in SYNC_SERVICES}


# --- the vendor each admission path really picks from the served file --------------------------------


def _policy(provider_reason='none', batch_percent=100.0):
    return BatchUnitPolicy(batch_enabled=True, batch_percent=batch_percent, provider_reason=provider_reason)


def _upload_service(language, tier=rs.VendorTier.UNKNOWN):
    route, provider, _ = intake_support.select_intake_route(
        language,
        uid=UID,
        byok=False,
        policy=_policy(),
        mode=LegacySyncMode.DARK,
        vendor_table=True,
        store=None,
        priority=int(Priority.FRESH),
        sync_predecessor=False,
        tier=tier,
    )
    assert provider
    return route.provider_service


def _record_route(
    monkeypatch, language, *, policy=None, partial=False, tier=rs.VendorTier.UNKNOWN, finish_route=None, direct=False
):
    """Admit one native recording unit; the route its job row and its policy are stamped with."""
    stamped = {}

    def admit(*args, policy, enqueue, **kwargs):
        stamped['policy'] = policy
        return {'outcome': 'batch'}

    def provider_enqueue(route, outbox, wakes, *, native_record, rescue_after=None):
        assert rescue_after == (60 if direct else None)
        assert native_record
        stamped['route'] = route

    monkeypatch.setattr(record_provider, 'admit', admit)
    monkeypatch.setattr(record_provider, 'provider_enqueue', provider_enqueue)
    binding = ProjectionBinding(
        UID,
        'job',
        'content',
        ('unit',),
        native_record=True,
        record_origin=True,
        partial_record=partial,
        language=language,
        target_conversation_id='recording',
    )
    item = WorkItem('unit', UID, 1000, 'gs://synthetic/audio', 180, Priority.FRESH)
    record_provider.admit_record_units(
        object(),
        [item],
        binding,
        1200,
        policy=policy or _policy(),
        provider_outbox_factory=object,
        tier=tier,
        finish_route=finish_route,
        direct=direct,
    )
    route = stamped['route']
    assert stamped['policy'].provider_service == route.provider_service
    assert stamped['policy'].provider_reason == route.provider_reason
    return route


@pytest.fixture
def full_ramp(monkeypatch):
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_PERCENT', '100')


@pytest.mark.parametrize('language', ['he', 'he-IL'])
def test_hebrew_uploads_and_native_recordings_start_on_soniox_with_modulate_behind(monkeypatch, full_ramp, language):
    _serve(monkeypatch)
    assert _upload_service(language) == 'soniox'
    for partial in (False, True):
        route = _record_route(monkeypatch, language, partial=partial)
        assert (route.stt_route, route.provider_service, route.language) == ('provider', 'soniox', 'he')
    # The stage reads the same row when a sent unit fails.
    assert _default_failover_routes('he') == ('soniox', 'modulate')


def test_hebrew_native_recordings_start_on_modulate_when_soniox_is_down(monkeypatch, full_ramp):
    _serve(monkeypatch, down={'soniox'})
    assert _upload_service('he') == 'modulate'
    assert _record_route(monkeypatch, 'he').provider_service == 'modulate'


def test_hebrew_native_recordings_follow_the_table_and_its_kill_switch(monkeypatch, full_ramp):
    # Unset table, routing switched off, or an owner outside the cohort: Modulate, as before.
    assert _record_route(monkeypatch, 'he').provider_service == 'modulate'
    _serve(monkeypatch)
    assert _record_route(monkeypatch, 'he', policy=_policy(batch_percent=0.0)).provider_service == 'modulate'
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_ENABLED', 'false')
    assert _record_route(monkeypatch, 'he').provider_service == 'modulate'


def test_hebrew_native_recordings_keep_the_byok_funding_decision(monkeypatch, full_ramp):
    _serve(monkeypatch)
    route = _record_route(monkeypatch, 'he', policy=_policy('byok'))
    assert (route.provider_service, route.provider_reason) == ('soniox', 'byok')


@pytest.mark.parametrize('language', ['ja', 'ar', 'no', 'id', 'tr', 'hi', 'zh', 'ko', 'vi', 'th'])
def test_other_native_recordings_keep_starting_on_modulate(monkeypatch, full_ramp, language):
    _serve(monkeypatch)
    assert _record_route(monkeypatch, language) == resolve_route(language, byok=False)


@pytest.mark.parametrize('status', ['active', 'trialing', 'inactive'])
@pytest.mark.parametrize(
    'language', ['ja-JP', 'hi', 'ar', 'tr', 'ko', 'zh', 'yue', 'vi', 'th', 'he', 'id', 'ta', 'te', 'bn', 'ur', 'und']
)
def test_paid_period_routes_upload_and_full_and_partial_native(monkeypatch, full_ramp, language, status):
    _serve(monkeypatch)
    tier = rs.vendor_tier({'plan': 'unlimited_v2', 'status': status, 'current_period_end': time.time() + 3600})
    assert tier is rs.VendorTier.PAID_TRIAL
    assert _upload_service(language, tier) == 'soniox'
    for partial in (False, True):
        route = _record_route(monkeypatch, language, tier=tier, partial=partial, policy=_policy('byok'))
        assert (route.provider_service, route.provider_reason) == ('soniox', 'byok')
    assert rs.failover_vendors(language, {'soniox'}) == ('modulate',)


@pytest.mark.parametrize(
    'subscription',
    [
        None,
        {},
        {'plan': 'future', 'status': 'active', 'current_period_end': 4102444800},
        {'plan': 'plus', 'status': 'trialing', 'current_period_end': 1},
        {'plan': 'plus', 'status': 'active'},
        {'plan': 'plus', 'current_period_end': 4102444800},
        {'plan': 'plus', 'status': 'active', 'current_period_end': float('inf')},
        {'plan': 'plus', 'status': 'active', 'current_period_end': 'bad'},
        {'plan': 'plus', 'status': 'past_due', 'current_period_end': 4102444800},
    ],
)
def test_unknown_or_lapsed_subscription_keeps_base_routes(monkeypatch, full_ramp, subscription):
    _serve(monkeypatch)
    tier = rs.vendor_tier(subscription)
    assert tier is rs.VendorTier.UNKNOWN
    assert _upload_service('ja', tier) == 'modulate'
    assert _upload_service('ko', tier) == 'soniox'
    assert _record_route(monkeypatch, 'ko', tier=tier).provider_service == 'modulate'


def test_free_and_killed_routes_and_bounded_logs(monkeypatch, full_ramp, caplog):
    _serve(monkeypatch)
    caplog.set_level(logging.INFO, logger=rs.__name__)
    tier = rs.vendor_tier({'plan': 'basic', 'status': 'active'})
    assert tier is rs.VendorTier.FREE
    assert _upload_service('ja', rs.VendorTier.PAID_TRIAL) == 'soniox'
    for owner in [tier, rs.VendorTier.PAID_TRIAL]:
        if owner is rs.VendorTier.PAID_TRIAL:
            monkeypatch.setenv('BATCH_VENDOR_PAID_SONIOX_FIRST_ENABLED', 'false')
        assert _upload_service('ja', owner) == 'modulate'
        assert _upload_service('zh', owner) == 'soniox'
        assert _record_route(monkeypatch, 'zh', tier=owner).provider_service == 'modulate'
        assert _record_route(monkeypatch, 'he', tier=owner).provider_service == 'soniox'
    assert 'source=upload tier=paid_trial language_class=gpu_unsupported provider=soniox' in caplog.text
    assert 'source=native tier=free language_class=gpu_unsupported provider=modulate' in caplog.text
    assert UID not in caplog.text


def test_direct_finish_keeps_soniox_for_stage_health_check(monkeypatch, full_ramp):
    _serve(monkeypatch, down={'soniox'})
    finish = SttRoute('provider', 'none', 'soniox', 'ja')
    route = _record_route(monkeypatch, 'ja', tier=rs.VendorTier.PAID_TRIAL, finish_route=finish, direct=True)
    assert route == finish


def test_paid_preference_respects_health_finish_and_gpu(monkeypatch, full_ramp):
    tier = rs.VendorTier.PAID_TRIAL
    _serve(monkeypatch, down={'soniox'})
    assert _upload_service('ja', tier) == 'modulate'
    assert _record_route(monkeypatch, 'ko', tier=tier).provider_service == 'modulate'
    fallback = Mock()
    monkeypatch.setattr(record_provider, 'record_fallback', fallback)
    finish = SttRoute('provider', 'none', 'soniox', 'ja')
    assert _record_route(monkeypatch, 'ja', tier=tier, finish_route=finish).provider_service == 'modulate'
    fallback.assert_called_once_with(
        component='stt_selection', from_mode='soniox', to_mode='modulate', reason='unavailable', outcome='degraded'
    )
    _serve(monkeypatch)
    assert _record_route(monkeypatch, 'ja', tier=tier, finish_route=finish).provider_service == 'soniox'
    assert fallback.call_count == 1
    for code in ['en', 'de', 'multi', 'auto', '']:
        assert not record_provider.paid_vendor_language(code, tier)
    assert (
        rs.select_route('en', uid=UID, byok=False, batch_percent=100, vendor_eligible=True, tier=tier).selected == 'gpu'
    )
    assert _record_route(monkeypatch, 'ja', tier=tier, policy=_policy(batch_percent=0)).provider_service == 'modulate'
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_ENABLED', 'false')
    assert _upload_service('ja', tier) == 'modulate'
    assert _record_route(monkeypatch, 'ko', tier=tier).provider_service == 'modulate'


@pytest.mark.asyncio
@pytest.mark.parametrize('plan,expected', [('plus', 'soniox'), ('basic', 'modulate')])
async def test_go_upload_serializes_authorized_owner_route(monkeypatch, full_ramp, plan, expected):
    _serve(monkeypatch)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda *a, **kw: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: True)
    monkeypatch.setattr(recovery_disposition, 'inspect_audio', lambda *args: (b'', 1.0, []))
    routes = []

    def workerd(method, path, uid, body, **kwargs):
        envelope = json.loads(body)
        routes.append(envelope['chunks'][0]['route'])
        return {'version': 1, 'disposition': 'accepted', 'upload_id': 'bp_go_' + envelope['chunk_keys'][0]}

    monkeypatch.setattr(go_session, '_call', workerd)
    subscription = {'plan': plan, 'status': 'active', 'current_period_end': time.time() + 3600}
    response = await go_session_intake.admit_session_upload(
        UID,
        ['one.bin'],
        lambda max_seconds: iter([audio_unit(100, bytes(32000))]),
        EnginePin('go', 1),
        SimpleNamespace(generation=0),
        WorkItem('unit', UID, 100, 'gs://synthetic/audio', 1, Priority.FRESH),
        _policy(),
        'ja',
        'omi',
        None,
        False,
        'fresh',
        None,
        intake_context=None,
        store=None,
        vendor_table=True,
        unsupported=False,
        record_owned=False,
        user={'subscription': subscription},
    )
    assert response.status_code == 202
    assert routes == [expected]
    assert (
        intake._guarded_unit_route('ja', UID, _policy(), True, rs.vendor_tier(subscription)).provider_service
        == expected
    )


def test_paid_preference_never_promotes_failover_only_or_disabled_soniox(monkeypatch, full_ramp):
    _serve(monkeypatch)
    table = json.loads(TABLE_PATH.read_text())
    table['routes']['soniox']['failover_only'] = True
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE', json.dumps(table))
    assert _upload_service('ja', rs.VendorTier.PAID_TRIAL) == 'modulate'
    _serve(monkeypatch)
    monkeypatch.setattr(c, 'provider_is_enabled', lambda name, surface: name != 'soniox')
    assert _record_route(monkeypatch, 'ja', tier=rs.VendorTier.PAID_TRIAL).provider_service == 'modulate'
