"""The checked-in prod route table modulate-tail-1210 (from soniox-unsupported-1127, David 2026-11-27).

GPU first everywhere Parakeet serves; fresh English overflows to Modulate past the GPU SLO; other
GPU-capable languages stay on GPU. Languages Parakeet cannot serve start on Soniox, with Modulate as
failover (David 2026-11-27, after a public eval where Soniox beat Velma on every language but English),
except the closed ``modulate_tail`` telemetry bucket (#27833): those 30 languages start on Modulate with
Soniox as failover. The six eval languages (zh, ja, ko, hi, ar, he), languages Modulate does not list and
any language without an exact row keep Soniox first through the ``gpu_unsupported`` class row.
Modulate keeps its daily cap (5000 audio-h, David 2026-11-16) and $0.06 list price. Soniox has no daily
cap: a paging alert on its daily audio hours replaces it, so growth never holds units on a cap. Runs the real parser and the real
selection over the file the runtime overlay serves as BATCH_VENDOR_ROUTE_TABLE. Hermetic.
"""

import functools
import json
from pathlib import Path

import pytest
import yaml

from config import batch_pipeline_vendor_health as health_config
from config import batch_pipeline_vendor_overflow as overflow_config
from config.stt_provider_policy import MODULATE_SUPPORTED_LANGUAGES
from utils.batch_pipeline import route_selection as rs
from utils.batch_pipeline import vendor_route_contracts as c
from utils.batch_pipeline import vendor_route_metrics as vendor_metrics
from utils.batch_pipeline.provider_stt_admission import resolve_route
from utils.observability.reasons import VendorAttemptOutcome, VendorHealthReason, VendorRouteReason as Reason

BACKEND = Path(__file__).resolve().parents[2]
TABLE_PATH = BACKEND / 'deploy' / 'batch-pipeline' / 'vendor_route_table.prod.json'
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
UNSUPPORTED = 'ja'  # deployed Parakeet cannot; Modulate can; an eval language, so Soniox first
TAIL = 'tr'  # deployed Parakeet cannot; in the modulate_tail bucket, so Modulate first
# Soniox quality is required here (public eval 2026-11-27); #27833's closed eval_unsupported bucket.
EVAL_LANGUAGES = frozenset({'zh', 'ja', 'ko', 'hi', 'ar', 'he'})
# #27833's closed modulate_tail bucket: Modulate lists it, deployed Parakeet cannot serve it, not an eval language.
MODULATE_TAIL = frozenset(
    {
        'af', 'az', 'be', 'bn', 'bs', 'ca', 'cy', 'eu', 'fa', 'gl', 'gu', 'id', 'kk', 'kn', 'mk',
        'ml', 'mr', 'ms', 'no', 'pa', 'sq', 'sr', 'sw', 'ta', 'te', 'th', 'tl', 'tr', 'ur', 'vi',
    }
)  # fmt: skip
LANGUAGES = (
    'en', 'de', 'ja', 'zh-TW', 'yue', 'xx', 'multi', 'und', '', None, 'pt-BR', 'EN', 'ar', 'tr', 'vi-VN', 'sr_Latn',
)  # fmt: skip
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
    assert table.table_version == 'modulate-tail-1210'
    assert table.selection == 'ordered'
    assert table.gpu_floor_percent == 0.0
    assert not table.routes['soniox'].failover_only and not table.routes['modulate'].failover_only
    assert [option.route for option in table.row_for('en').options] == ['gpu', 'modulate', 'soniox']
    assert [option.route for option in table.row_for(OTHER_SUPPORTED).options] == ['gpu']
    assert [option.route for option in table.row_for(UNSUPPORTED).options] == ['soniox', 'modulate']
    assert [option.route for option in table.row_for(TAIL).options] == ['modulate', 'soniox']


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
def test_healthy_and_unsaturated_only_unsupported_languages_move(table, language):
    # Blank, 'multi', unknown and GPU languages keep today's route until the ring saturates. Only languages
    # Parakeet cannot serve change: the same provider route, served by Soniox instead of Modulate, except
    # the modulate_tail languages, which keep the builtin route (Modulate) exactly.
    decision = _decide(table, language)
    today = resolve_route(language, byok=False)
    language_class = table.row_for(language).language_class
    if language_class == c.GPU_UNSUPPORTED_CLASS:
        assert (decision.selected, decision.route.stt_route) == ('soniox', 'provider')
        assert (today.stt_route, today.provider_service) == ('provider', 'modulate')
    else:
        assert decision.route == today
        if language_class in MODULATE_TAIL:
            assert (decision.selected, decision.route.stt_route) == ('modulate', 'provider')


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


@pytest.mark.parametrize(
    'language', [*sorted(EVAL_LANGUAGES), 'zh-TW', 'zh_CN', 'ja-JP', 'ko-KR', 'hi-IN', 'ar-EG', 'he-IL', 'yue', 'xx']
)
def test_languages_parakeet_cannot_serve_start_on_soniox(table, language):
    # The eval languages (and their region variants), languages Modulate does not list ('yue') and unknown
    # codes have no exact row: the gpu_unsupported class row keeps Soniox first.
    assert table.row_for(language).language_class == c.GPU_UNSUPPORTED_CLASS
    decision = _decide(table, language)
    assert decision.selected == 'soniox' and decision.failover == ('modulate',)
    assert decision.route.stt_route == 'provider'
    assert decision.reason in {Reason.SOLE_CAPABLE, Reason.ORDERED}


def _soniox_admitted(monkeypatch, admitted=True):
    real = c.provider_is_enabled
    monkeypatch.setattr(c, 'provider_is_enabled', lambda p, s: admitted if p == 'soniox' else real(p, s))


def test_soniox_down_starts_unsupported_languages_on_modulate(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    decision = _decide(table, UNSUPPORTED, down={'soniox'})
    assert (decision.selected, decision.reason) == ('modulate', Reason.ORDERED)


def test_overflow_prefers_modulate_over_soniox(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    _serve(monkeypatch)
    assert rs.overflow_vendors(SUPPORTED) == ('modulate', 'soniox')


def test_all_vendors_down_starts_on_soniox_so_the_stage_holds_the_audio(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    decision = _decide(table, UNSUPPORTED, down={'modulate', 'soniox'})
    assert (decision.selected, decision.reason) == ('soniox', Reason.NO_HEALTHY_ROUTE)


def test_served_through_the_env_value(monkeypatch, table):
    monkeypatch.setenv('BATCH_VENDOR_ROUTE_TABLE', json.dumps(json.loads(TABLE_PATH.read_text())))
    served, outcome = rs.current_table()
    assert served == table
    assert outcome.value == 'configured'


@pytest.mark.parametrize('service', SYNC_SERVICES)
def test_the_runtime_overlay_serves_this_file_on_every_sync_service(service):
    # Durable: the backend train re-applies the overlay, so a deploy never drops the table. Admission
    # (backend-sync) and vendor execution (backend-integration) must read the same table, or the
    # executor's caps and failover list disagree with the route admission chose.
    overlay = yaml.safe_load(OVERLAY_PATH.read_text())
    env = overlay['overlay']['cloud_run']['services'][service]['env']
    served = json.loads(env['BATCH_VENDOR_ROUTE_TABLE']['value'])
    assert served == json.loads(TABLE_PATH.read_text())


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
    # calls run on backend-integration; backend-projection-pump inherits integration's env. A split
    # would stamp with one wait and move with another, or show two slot limits on one gauge.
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
    assert carriers == {f'cloud_run/{service}' for service in (*SYNC_SERVICES, 'backend-projection-pump')}


# --- modulate-tail-1210: Modulate first for the closed modulate_tail bucket only (#27833) ------------------


def _rows_by_order(table):
    return {row.language_class: [option.route for option in row.options] for row in table.rows}


def test_the_eval_sets_match_the_closed_telemetry_buckets():
    # The table, this test and the readback all mean the same languages: #27833's bucket classifier.
    assert EVAL_LANGUAGES == vendor_metrics._EVAL_LANGUAGES
    tail_bucket = {lang for lang in MODULATE_SUPPORTED_LANGUAGES if vendor_metrics._language_bucket(lang) == 'modulate_tail'}
    assert tail_bucket == MODULATE_TAIL
    assert not EVAL_LANGUAGES & MODULATE_TAIL


def test_modulate_first_rows_are_exactly_the_modulate_tail_bucket(table):
    rows = _rows_by_order(table)
    modulate_first = {lang for lang, routes in rows.items() if routes[0] == 'modulate'}
    assert modulate_first == MODULATE_TAIL
    for lang in MODULATE_TAIL:
        assert rows[lang] == ['modulate', 'soniox']
        quality = {option.route: (option.quality_tier, option.quality_source) for option in table.row_for(lang).options}
        assert quality == {'modulate': ('accepted', 'legacy_parity'), 'soniox': ('accepted', 'public_eval_1127')}
    # The only other rows are the ones soniox-unsupported-1127 had, unchanged.
    assert set(rows) - MODULATE_TAIL == {'en', c.GPU_SUPPORTED_CLASS, c.GPU_UNSUPPORTED_CLASS, c.DEFAULT_CLASS}
    assert rows[c.GPU_UNSUPPORTED_CLASS] == ['soniox', 'modulate']


@pytest.mark.parametrize('language', sorted(EVAL_LANGUAGES))
def test_eval_languages_never_get_an_exact_row_and_keep_soniox_first(table, language):
    # Hard quality invariant: Soniox first for zh/ja/ko/hi/ar/he, Modulate only as failover.
    assert language not in _rows_by_order(table)
    row = table.row_for(language)
    assert row.language_class == c.GPU_UNSUPPORTED_CLASS
    assert [option.route for option in row.options] == ['soniox', 'modulate']
    decision = _decide(table, language)
    assert (decision.selected, decision.failover) == ('soniox', ('modulate',))


def test_every_exact_row_but_english_is_a_language_deployed_parakeet_cannot_serve(table):
    # An exact row beats the capability class. If Parakeet learns a tail language, its Modulate-first row
    # would silently take it off the GPU, so this fails first and the table must drop that row.
    exact = [row.language_class for row in table.rows if row.language_class not in c._NAMED_CLASSES]
    assert 'en' in exact
    for lang in exact:
        if lang != 'en':
            assert not c.route_capable(c.GPU, lang), lang
            assert c.route_capable(c.MODULATE, lang) and c.route_capable(c.SONIOX, lang)


@pytest.mark.parametrize('language', [*sorted(MODULATE_TAIL), 'tr-TR', 'vi-VN', 'sr_Latn', 'ur-PK', 'ID'])
def test_tail_languages_start_on_modulate_with_soniox_failover(table, language):
    decision = _decide(table, language)
    assert (decision.selected, decision.reason) == ('modulate', Reason.ORDERED)
    assert decision.failover == ('soniox',)
    assert (decision.route.stt_route, decision.route.provider_service) == ('provider', 'modulate')
    # Same admission reason as today's builtin route: not GPU overflow, so the $50/day overflow alert is unaffected.
    assert decision.route.provider_reason == 'unsupported_language'
    assert decision.table_version == 'modulate-tail-1210'


@pytest.mark.parametrize('reason', [VendorHealthReason.BREAKER_OPEN, VendorHealthReason.DAILY_CAP_REACHED])
def test_tail_language_starts_on_soniox_when_modulate_is_refused(table, monkeypatch, reason):
    # Modulate's breaker or its 5000 audio-h/day cap: the unit starts on Soniox, it is never held for Modulate.
    _soniox_admitted(monkeypatch)

    class Refuses:
        def allows(self, service):
            return (False, reason) if service == 'modulate' else (True, VendorHealthReason.HEALTHY)

    rs.configure_health(Refuses())
    decision = rs.decide(table, TAIL, byok=False, uid=UID)
    assert (decision.selected, decision.reason, decision.failover) == ('soniox', Reason.ORDERED, ())


def test_tail_unit_fails_over_to_soniox_after_a_modulate_attempt(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    _serve(monkeypatch)
    assert rs.failover_vendors(TAIL) == ('modulate', 'soniox')
    assert rs.failover_vendors(TAIL, exclude={'modulate'}) == ('soniox',)
    # And with Soniox down too there is no candidate: the stage holds the unit with its audio.
    _serve(monkeypatch, down={'soniox'})
    assert rs.failover_vendors(TAIL, exclude={'modulate'}) == ()
    # The eval languages keep Modulate as their failover.
    _serve(monkeypatch)
    assert rs.failover_vendors(UNSUPPORTED, exclude={'soniox'}) == ('modulate',)


def test_tail_language_with_every_vendor_down_starts_on_modulate_so_the_stage_holds(table, monkeypatch):
    _soniox_admitted(monkeypatch)
    decision = _decide(table, TAIL, down={'modulate', 'soniox'})
    assert (decision.selected, decision.reason) == ('modulate', Reason.NO_HEALTHY_ROUTE)


def test_kill_switch_serves_the_builtin_route_for_every_unsupported_language(monkeypatch):
    _serve(monkeypatch)
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_ENABLED', 'false')
    served, outcome = rs.current_table()
    assert served is c.BUILTIN_TABLE and outcome.value == 'builtin'


def test_rollback_is_dropping_the_tail_rows(table):
    # soniox-unsupported-1127 is this file without the tail rows: every tail language falls back to Soniox first.
    raw = json.loads(TABLE_PATH.read_text())
    raw['table_version'] = 'soniox-unsupported-1127'
    raw['rows'] = [row for row in raw['rows'] if row['language_class'] not in MODULATE_TAIL]
    rollback = c.RouteTable.from_dict(raw)
    for lang in MODULATE_TAIL:
        assert rollback.row_for(lang).language_class == c.GPU_UNSUPPORTED_CLASS
        assert _decide(rollback, lang).selected == 'soniox'


def test_bucket_labels_and_table_version_stay_closed(table):
    # Per-language rows add no metric label: attribution is the closed bucket and the bounded table version.
    closed = {'en', 'gpu_supported', 'eval_unsupported', 'modulate_tail', 'other'}
    for row in table.rows:
        assert vendor_metrics._language_bucket(row.language_class) in closed
    assert {vendor_metrics._language_bucket(lang) for lang in MODULATE_TAIL} == {'modulate_tail'}
    assert {vendor_metrics._language_bucket(lang) for lang in EVAL_LANGUAGES} == {'eval_unsupported'}
    assert c._TOKEN.fullmatch(table.table_version)


def test_tail_audio_counts_in_the_bucket_and_never_as_overflow(table):
    decision = _decide(table, TAIL)
    overflow_before = vendor_metrics.OVERFLOW_AUDIO.labels(route='modulate')._value.get()
    bucket = vendor_metrics.ATTEMPT_AUDIO_BY_BUCKET.labels(
        provider='modulate', language_bucket='modulate_tail', provider_reason='unsupported_language'
    )
    bucket_before = bucket._value.get()
    vendor_metrics.overflow_attempt(decision.route, 'modulate', 60.0)
    vendor_metrics.attempt('modulate', VendorAttemptOutcome.OK, 60.0, route=decision.route)
    assert vendor_metrics.OVERFLOW_AUDIO.labels(route='modulate')._value.get() == overflow_before
    assert bucket._value.get() == bucket_before + 60.0
