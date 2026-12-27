"""Unit tests for the finops unit-cost allocator's pure functions.

These cover the arithmetic that decides how many dollars land on a user, not the pulls.
They are deliberately hermetic: no GCP, no Firestore, no network.
"""

import importlib.util
import json
import pathlib

import pytest

_FINOPS = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "finops"
_SPEC = importlib.util.spec_from_file_location("finops_assemble", _FINOPS / "assemble_unit_cost.py")
alloc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(alloc)
_AUTH_SPEC = importlib.util.spec_from_file_location("finops_gcpauth", _FINOPS / "gcpauth.py")
gcpauth = importlib.util.module_from_spec(_AUTH_SPEC)
_AUTH_SPEC.loader.exec_module(gcpauth)


def test_writer_is_finops_sa_not_human_or_readonly_bot():
    assert gcpauth.WRITER_ACCOUNT == "finops-writer@based-hardware.iam.gserviceaccount.com"
    assert gcpauth.READONLY_ACCOUNT == "read-only-bot-account@based-hardware.iam.gserviceaccount.com"
    assert "david@" not in gcpauth.WRITER_ACCOUNT
    assert gcpauth.WRITER_ACCOUNT != gcpauth.READONLY_ACCOUNT


def _write_key(tmp_path, email):
    p = tmp_path / "writer-key.json"
    p.write_text(json.dumps({"type": "service_account", "client_email": email}))
    return str(p)


def test_writer_key_email_verifies_the_key_itself(tmp_path, monkeypatch):
    """ADC presents the key file, so client_email is the authoritative identity check."""
    monkeypatch.setattr(gcpauth, "WRITER_KEY", _write_key(tmp_path, gcpauth.WRITER_ACCOUNT))
    assert gcpauth.writer_key_email() == gcpauth.WRITER_ACCOUNT


def test_writer_key_email_refuses_a_key_for_another_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(
        gcpauth, "WRITER_KEY", _write_key(tmp_path, "someone-else@based-hardware.iam.gserviceaccount.com")
    )
    with pytest.raises(SystemExit, match="someone-else"):
        gcpauth.writer_key_email()


def test_writer_gcloud_activates_the_key_when_config_account_is_unset(monkeypatch):
    """A fresh WRITER_GCLOUD has no account; GOOGLE_APPLICATION_CREDENTIALS does not
    authenticate the gcloud CLI, so the key must be activated before the account check."""
    calls = []

    def fake_sh(cmd, timeout=180):
        calls.append(cmd)
        if "get-value" in cmd:
            return gcpauth.WRITER_ACCOUNT if any("activate-service-account" in c for c in calls) else ""
        assert "activate-service-account" in cmd and gcpauth.WRITER_KEY in cmd
        return ""

    monkeypatch.setattr(gcpauth, "_sh", fake_sh)
    gcpauth.activate_writer_gcloud()
    assert any("activate-service-account" in c for c in calls)


def test_writer_gcloud_refuses_when_activation_does_not_pin_the_writer(monkeypatch):
    def fake_sh(cmd, timeout=180):
        return "owner@scalingforever.com"

    monkeypatch.setattr(gcpauth, "_sh", fake_sh)
    with pytest.raises(SystemExit, match="owner@scalingforever.com"):
        gcpauth.activate_writer_gcloud()


# ---------------------------------------------------------------- fnum / is_one_time
@pytest.mark.parametrize(
    "value,expected",
    [("1.5", 1.5), ("", 0.0), (None, 0.0), ("not a number", 0.0), (3, 3.0), ("-2", -2.0)],
)
def test_fnum_never_raises(value, expected):
    assert alloc.fnum(value) == expected


def test_one_time_components_are_recognised_by_prefix():
    assert alloc.is_one_time("one_time_storage_lifecycle")
    assert not alloc.is_one_time("storage_audio")
    assert not alloc.is_one_time("firestore_reads")


# ---------------------------------------------------------------- cohort classification
@pytest.mark.parametrize(
    "desktop,mobile,web,expected",
    [
        ("2026-09-03", "2026-09-02", "", "dual"),
        ("2026-09-03", "", "", "desktop_only"),
        ("", "2026-09-03", "", "mobile_only"),
        ("", "", "2026-09-03", "web_only"),
        ("2026-08-20", "2026-08-21", "2026-08-22", "inactive_7d"),
        ("", "", "", "inactive_7d"),
        # boundary: the window start itself counts as inside the window
        ("2026-09-01", "", "", "desktop_only"),
        ("2026-08-31", "", "", "inactive_7d"),
        # desktop+web without mobile is still desktop_only: web never promotes to dual
        ("2026-09-02", "", "2026-09-02", "desktop_only"),
    ],
)
def test_classify_cohort(desktop, mobile, web, expected):
    assert alloc.classify_cohort(desktop, mobile, web, "2026-09-01") == expected


# ---------------------------------------------------------------- day pools
COMPONENTS = {
    "firestore_reads": 400.0,
    "cloud_run_other": 100.0,
    "asr_gpu_fleet": 150.0,
    "storage_audio": 50.0,
    "listen_pipeline_compute": 25.0,
    "vertex_paygo": 40.0,
    "embeddings": 30.0,
    "cloud_run_desktop_backend": 20.0,
    "vertex_pt_reservation": 300.0,
    "bigquery": 9.0,
    "one_time_storage_lifecycle": 13818.0,
}


def test_day_pools_group_components_as_documented():
    p = alloc.day_pools(COMPONENTS, residual_openai=30.0, residual_anthropic=5.0, vad_sent_hours=1000.0)
    assert p["shared_gcp"] == 500.0  # firestore_reads + cloud_run_other
    assert p["audio_pipeline_gcp"] == 225.0  # asr + audio bucket + listen/pusher pools
    assert p["desktop_pools"] == 50.0  # embeddings + desktop-backend
    assert p["vertex_paygo"] == 40.0
    assert p["vertex_pt_fixed"] == 300.0
    assert p["llm_direct_residual"] == 35.0


def test_day_pools_exclude_one_time_and_overhead():
    """A one-off charge must never reach a pool, and BigQuery overhead is not shared cost."""
    p = alloc.day_pools(COMPONENTS, 0.0, 0.0, 0.0)
    assert all(13818.0 not in (v,) for v in p.values())
    assert p["shared_gcp"] == 500.0  # bigquery ($9) is not in SHARED


def test_day_pools_one_time_is_not_silently_swallowed_by_shared():
    with_one_time = alloc.day_pools(COMPONENTS, 0.0, 0.0, 0.0)
    without = alloc.day_pools({k: v for k, v in COMPONENTS.items() if not alloc.is_one_time(k)}, 0.0, 0.0, 0.0)
    assert with_one_time == without


def test_stt_pool_is_hours_times_rate_with_a_high_case():
    p = alloc.day_pools({}, 0.0, 0.0, vad_sent_hours=1000.0, rate_per_min=0.0043)
    assert p["stt_vendor_low"] == pytest.approx(1000 * 60 * 0.0043)
    assert p["stt_vendor_high"] == pytest.approx(p["stt_vendor_low"] * alloc.STT_VENDOR_HIGH_MULTIPLIER)


# ---------------------------------------------------------------- per-user allocation
POOLS = {
    "shared_gcp": 1000.0,
    "audio_pipeline_gcp": 200.0,
    "vertex_paygo": 40.0,
    "desktop_pools": 50.0,
    "llm_direct_residual": 30.0,
    "vertex_pt_fixed": 300.0,
    "stt_vendor_low": 100.0,
    "stt_vendor_high": 180.0,
}
TOTALS = {"openai": 100.0, "gemini": 20.0, "desktop": 10.0, "tx_sec": 3600.0, "attempts": 1000}


def _fact(**kw):
    base = {"llm_openai": 0.0, "llm_gemini": 0.0, "fc_desktop": 0.0, "tx_sec": 0.0, "attempts": 0}
    base.update(kw)
    return base


def test_allocate_user_day_uses_each_driver():
    r = alloc.allocate_user_day(
        _fact(llm_openai=25.0, llm_gemini=5.0, fc_desktop=2.0, tx_sec=900.0, attempts=250), POOLS, TOTALS, n_users=10
    )
    assert r["llm_openai_measured"] == 25.0  # measured, passed through
    assert r["llm_direct_residual"] == pytest.approx(30.0 * 0.25)
    assert r["vertex_paygo"] == pytest.approx(40.0 * 0.25)
    assert r["audio_pipeline_gcp"] == pytest.approx(200.0 * 0.25)
    assert r["desktop_pools"] == pytest.approx(50.0 * 0.20)
    assert r["shared_headcount"] == pytest.approx(100.0)  # 1000 / 10 users
    assert r["vertex_pt_fixed"] == pytest.approx(300.0 * 0.25)
    assert r["stt_vendor_low"] == pytest.approx(100.0 * 0.25)


def test_gemini_list_price_is_a_memo_not_a_cost():
    """Gemini is served by the PT reservation; its ledger list price must not enter any total."""
    r = alloc.allocate_user_day(_fact(llm_gemini=5.0), POOLS, TOTALS, n_users=10)
    assert r["llm_gemini_list_memo"] == 5.0
    assert r["variable_total"] == pytest.approx(r["shared_headcount"] + r["vertex_paygo"])
    assert r["llm_gemini_list_memo"] not in (r["variable_total"], r["fully_loaded"], r["gross_total"])


def test_aggregate_components_compose_as_documented():
    r = alloc.allocate_user_day(
        _fact(llm_openai=25.0, llm_gemini=5.0, fc_desktop=2.0, tx_sec=900.0, attempts=250), POOLS, TOTALS, n_users=10
    )
    assert r["variable_total"] == pytest.approx(
        r["llm_openai_measured"]
        + r["llm_direct_residual"]
        + r["vertex_paygo"]
        + r["audio_pipeline_gcp"]
        + r["desktop_pools"]
        + r["shared_headcount"]
    )
    assert r["fully_loaded"] == pytest.approx(r["variable_total"] + r["vertex_pt_fixed"])
    assert r["gross_total"] == pytest.approx(r["fully_loaded"] + r["stt_vendor_low"])
    assert r["variable_total_activity"] == pytest.approx(
        r["variable_total"] - r["shared_headcount"] + r["shared_activity"]
    )


def test_activity_weighting_is_half_headcount_quarter_attempts_quarter_transcription():
    r = alloc.allocate_user_day(_fact(tx_sec=1800.0, attempts=500), POOLS, TOTALS, n_users=10)
    assert r["shared_activity"] == pytest.approx(1000.0 * (0.5 / 10 + 0.25 * 0.5 + 0.25 * 0.5))


def test_zero_drivers_never_divide_by_zero():
    empty = {"openai": 0.0, "gemini": 0.0, "desktop": 0.0, "tx_sec": 0.0, "attempts": 0}
    r = alloc.allocate_user_day(_fact(), POOLS, empty, n_users=0)
    assert r["shared_headcount"] == 0.0
    assert r["variable_total"] == 0.0
    assert r["gross_total"] == 0.0


def test_allocation_is_conservative_across_users():
    """Every pool must be fully spent across the day's users and never over-spent."""
    facts = [
        _fact(llm_openai=60.0, llm_gemini=12.0, fc_desktop=6.0, tx_sec=2000.0, attempts=600),
        _fact(llm_openai=40.0, llm_gemini=8.0, fc_desktop=4.0, tx_sec=1600.0, attempts=400),
    ]
    rows = [alloc.allocate_user_day(f, POOLS, TOTALS, n_users=len(facts)) for f in facts]
    for component, pool_key in (
        ("audio_pipeline_gcp", "audio_pipeline_gcp"),
        ("vertex_paygo", "vertex_paygo"),
        ("desktop_pools", "desktop_pools"),
        ("llm_direct_residual", "llm_direct_residual"),
        ("vertex_pt_fixed", "vertex_pt_fixed"),
        ("stt_vendor_low", "stt_vendor_low"),
    ):
        assert sum(r[component] for r in rows) == pytest.approx(POOLS[pool_key])
    assert sum(r["shared_headcount"] for r in rows) == pytest.approx(POOLS["shared_gcp"])
    assert sum(r["shared_activity"] for r in rows) == pytest.approx(POOLS["shared_gcp"])


# ---------------------------------------------------------------- reconciliation
def test_reconcile_day_closes_on_a_complete_allocation():
    facts = [_fact(llm_openai=100.0, llm_gemini=20.0, fc_desktop=10.0, tx_sec=3600.0, attempts=1000)]
    rows = [alloc.allocate_user_day(f, POOLS, TOTALS, n_users=1) for f in facts]
    allocated = {c: sum(r[c] for r in rows) for c in alloc.COMPS}
    recon = alloc.reconcile_day(
        "2026-09-07",
        POOLS,
        allocated,
        COMPONENTS,
        gcp_export_net=sum(COMPONENTS.values()),
        openai_invoice=130.0,
        anthropic_invoice=0.0,
        settled=True,
    )
    by_pool = {r["pool"]: r for r in recon}
    for pool in (
        "shared_gcp",
        "audio_pipeline_gcp",
        "vertex_paygo",
        "desktop_pools",
        "vertex_pt_fixed",
        "stt_vendor_low",
        "gcp_total_export",
    ):
        assert abs(by_pool[pool]["delta_pct"]) < 0.5, pool


def test_reconcile_day_reports_one_time_separately_and_flags_a_lossy_classifier():
    recon = alloc.reconcile_day(
        "2026-09-07",
        POOLS,
        {},
        COMPONENTS,
        gcp_export_net=sum(COMPONENTS.values()) + 500.0,
        openai_invoice=0.0,
        anthropic_invoice=0.0,
        settled=False,
    )
    by_pool = {r["pool"]: r for r in recon}
    assert by_pool["one_time"]["pool_usd"] == 13818.0
    assert by_pool["one_time"]["allocated_usd"] == 13818.0
    assert abs(by_pool["gcp_total_export"]["delta_pct"]) > 0.5  # 500 unclassified dollars must show
    assert by_pool["one_time"]["inputs_settled"] is False


def test_every_component_has_a_declared_method():
    assert set(alloc.COMPS) == set(alloc.METHOD)
    assert set(alloc.METHOD.values()) <= {"measured", "driver-allocated", "headcount", "fixed", "modelled"}


# ---------------------------------------------------------------- roll-up
def test_rollup_divides_totals_by_the_window_length():
    rows = []
    for date in ("2026-09-01", "2026-09-02"):
        for uid in ("aaaa", "bbbb"):
            r = {"date": date, "uid_hash": uid, "cohort": "dual", "plan": "plus", "attempts": 10, "tx_sec": 3600.0}
            r.update({c: 1.0 for c in alloc.COMPS})
            rows.append(r)
    out = alloc.rollup(rows, lambda r: r["plan"], n_days=2)
    assert len(out) == 1
    assert out[0]["user_days"] == 4
    assert out[0]["mean_users_per_day"] == 2.0
    assert out[0]["variable_total_per_day"] == 2.0  # 4 user-days x $1 over 2 days
    assert out[0]["variable_total_per_user_day"] == 1.0


def test_long_rows_count_a_dual_user_in_both_platform_unions():
    rows = []
    for cohort in ("dual", "mobile_only"):
        r = {"date": "2026-09-01", "uid_hash": cohort, "cohort": cohort, "plan": "basic", "attempts": 0, "tx_sec": 0.0}
        r.update({c: 1.0 for c in alloc.COMPS})
        rows.append(r)

    def union(r):
        segs = [s for s, members in alloc.PLATFORM_UNION_MEMBERS.items() if r["cohort"] in members]
        return segs or ["other_union"]

    out = alloc.long_rows(rows, lambda r: r["date"], [("platform_union", union), ("total", lambda r: "all")])
    seg = {(r["segment_type"], r["segment"], r["component"]): r for r in out}
    assert seg[("platform_union", "desktop_incl_dual", "variable_total")]["users"] == 1
    assert seg[("platform_union", "mobile_incl_dual", "variable_total")]["users"] == 2
    assert seg[("total", "all", "variable_total")]["usd"] == 2.0
    assert seg[("total", "all", "variable_total")]["usd_per_user_day"] == 1.0


def test_long_rows_carry_the_method_for_every_component():
    r = {"date": "2026-09-01", "uid_hash": "aaaa", "cohort": "dual", "plan": "plus", "attempts": 0, "tx_sec": 0.0}
    r.update({c: 1.0 for c in alloc.COMPS})
    out = alloc.long_rows([r], lambda x: x["date"], [("total", lambda x: "all")])
    assert {x["component"] for x in out} == set(alloc.COMPS)
    assert all(x["method"] == alloc.METHOD[x["component"]] for x in out)


# ---------------------------------------------------------------- cohort window
def test_cohort_window_is_a_trailing_window_ending_on_the_usage_day():
    """The same usage day must get the same cohort window alone or inside a backfill."""
    assert alloc.cohort_window_start_for("2026-09-07", 7) == "2026-09-01"
    assert alloc.cohort_window_start_for("2026-09-01", 7) == "2026-08-26"
    assert alloc.cohort_window_start_for("2026-09-07", 1) == "2026-09-07"


def test_cohort_window_can_be_pinned_to_reproduce_an_older_report():
    assert alloc.cohort_window_start_for("2026-09-07", 7, fixed="2026-08-31") == "2026-08-31"
    assert alloc.cohort_window_start_for("2026-09-01", 7, fixed="2026-08-31") == "2026-08-31"


# ---------------------------------------------------------------- system buckets
def test_system_bucket_keeps_measured_llm_and_takes_no_shared_pool():
    """A no-uid ledger bucket pays its measured LLM and driver shares, never the shared split."""
    users = [_fact(llm_openai=60.0, tx_sec=2400.0, attempts=300), _fact(llm_openai=30.0, tx_sec=1200.0, attempts=100)]
    system = _fact(llm_openai=10.0, attempts=1_000_000)
    totals = {
        "openai": 100.0,
        "gemini": 0.0,
        "desktop": 0.0,
        "tx_sec": 3600.0,
        "attempts": 400,  # users only
        "shared_tx_sec": 3600.0,
    }
    rows = [alloc.allocate_user_day(f, POOLS, totals, n_users=2) for f in users]
    sys_row = alloc.allocate_user_day(system, POOLS, totals, n_users=2, system=True)
    assert sys_row["shared_headcount"] == 0.0
    assert sys_row["shared_activity"] == 0.0
    assert sys_row["llm_openai_measured"] == 10.0
    assert sys_row["llm_direct_residual"] == pytest.approx(POOLS["llm_direct_residual"] * 0.10)
    # The users' shares still spend the whole shared pool, on both bases.
    assert sum(r["shared_headcount"] for r in rows) == pytest.approx(POOLS["shared_gcp"])
    assert sum(r["shared_activity"] for r in rows) == pytest.approx(POOLS["shared_gcp"])
    assert sum(r["llm_direct_residual"] for r in rows + [sys_row]) == pytest.approx(POOLS["llm_direct_residual"])


@pytest.mark.parametrize(
    ("attempts", "seconds", "first_share"),
    [(0, 1200, 7 / 12), (400, 0, 7 / 12), (0, 0, 1 / 2)],
)
def test_shared_activity_reconciles_when_a_driver_has_no_usage(attempts, seconds, first_share):
    totals = {**TOTALS, "attempts": attempts, "tx_sec": seconds, "shared_tx_sec": seconds}
    users = [
        _fact(attempts=attempts * 3 // 4, tx_sec=seconds * 3 / 4),
        _fact(attempts=attempts // 4, tx_sec=seconds / 4),
    ]
    rows = [alloc.allocate_user_day(fact, POOLS, totals, n_users=2) for fact in users]
    system = alloc.allocate_user_day(_fact(attempts=1_000_000), POOLS, totals, n_users=2, system=True)
    assert rows[0]["shared_activity"] == pytest.approx(first_share * POOLS["shared_gcp"])
    assert sum(row["shared_activity"] for row in rows) == pytest.approx(POOLS["shared_gcp"])
    assert system["shared_activity"] == 0


def test_system_uid_list_is_named_and_matches_the_ledger_sentinel():
    assert alloc.SYSTEM_UID_HASHES == frozenset({"anonymous"})
    ledger = (_FINOPS / "pull_ledger.py").read_text()
    assert 'else "anonymous"' in ledger  # pull_ledger's no-uid bucket is the listed sentinel


# ---------------------------------------------------------------- trial status
def _ts(day, hour=0):
    import datetime as dt

    d = dt.date.fromisoformat(day)
    return int(dt.datetime(d.year, d.month, d.day, hour, tzinfo=dt.timezone.utc).timestamp())


@pytest.mark.parametrize(
    "window,expected",
    [
        ((_ts("2026-12-01"), _ts("2026-12-08"), None), True),  # starts exactly at day start
        ((_ts("2026-11-28", 15), _ts("2026-12-03", 9), None), True),  # ends later the same day: still a trial day
        ((_ts("2026-12-03", 6), _ts("2026-12-10"), None), False),  # starts mid-day: counted from the next day
        ((_ts("2026-11-20"), _ts("2026-12-03"), None), False),  # ended exactly at day start
        ((_ts("2026-11-28"), _ts("2026-12-05"), _ts("2026-12-02", 12)), False),  # ended (canceled now) before
    ],
)
def test_trial_is_the_status_at_utc_day_start(window, expected):
    assert alloc.trial_at_day_start({"u1": [window]}, "u1", "2026-12-03") is expected
    assert alloc.trial_at_day_start({"u1": [window]}, "u2", "2026-12-03") is False


def test_trial_is_null_without_the_stripe_artifact(tmp_path):
    assert alloc.load_trial_windows(tmp_path) is None
    (tmp_path / alloc.TRIAL_WINDOWS_FILE).write_text(json.dumps({"status": "skipped"}))
    assert alloc.load_trial_windows(tmp_path) is None
    assert alloc.trial_at_day_start(None, "u1", "2026-12-03") is None


# ---------------------------------------------------------------- assemble end to end
DAY = "2026-12-03"
PAID, TRIAL, FREE = "a1" * 8, "b2" * 8, "c3" * 8


def _write_raw(raw, with_trials=True):
    import csv as _csv

    raw.mkdir()
    (raw / "gcp_components_daily.json").write_text(
        json.dumps([{"usage_day": DAY, "component": k, "net": v} for k, v in COMPONENTS.items()])
    )
    (raw / "gcp_day_resource_top.json").write_text("[]")
    (raw / "gcp_day_service_sku.json").write_text("[]")
    (raw / "openai_cost_daily.json").write_text(
        json.dumps(
            {
                "data": [
                    {
                        "end_time_iso": "2026-12-04T00:00:00Z",
                        "results": [{"amount": {"value": 130.0}, "line_item": "x"}],
                    }
                ]
            }
        )
    )
    (raw / "anthropic_cost_daily.json").write_text(json.dumps({"data": []}))
    with open(raw / "users_active_30d.csv", "w", newline="") as fh:
        w = _csv.writer(fh)
        w.writerow(["uid_hash", "plan", "last_active_at_desktop", "last_active_at_mobile", "last_active_at_web"])
        w.writerow([PAID, "unlimited_v2", DAY, "", ""])
        w.writerow([TRIAL, "unlimited_v2", "", DAY, ""])
        w.writerow([FREE, "basic", "", DAY, ""])
    ledger_cols = ["date", "uid_hash", "attempts", "cost_micro_usd_sum", "cost_openai", "cost_gemini"]
    ledger_cols += ["cost_other_provider", "fc_desktop", "attempts_unpriced", "subscription_tier", "plan_id"]
    with open(raw / "ledger_user_daily.csv", "w", newline="") as fh:
        w = _csv.writer(fh)
        w.writerow(ledger_cols)
        for uid, attempts, openai_micro, tier in (
            (PAID, 300, 40_000_000, "unlimited_v2"),
            (TRIAL, 200, 30_000_000, "unlimited_v2"),
            (FREE, 100, 20_000_000, "basic"),
            ("anonymous", 900_000, 400_000, "unattributed"),
        ):
            w.writerow([DAY, uid, attempts, openai_micro, openai_micro, 0, 0, 0, 0, tier, ""])
    with open(raw / "stt_usage_daily.csv", "w", newline="") as fh:
        w = _csv.writer(fh)
        w.writerow(["date", "uid_hash", "transcription_seconds"])
        for uid, sec in ((PAID, 1800), (TRIAL, 1200), (FREE, 600)):
            w.writerow([DAY, uid, sec])
    if with_trials:
        window = {"uid_hash": TRIAL, "trial_start": _ts("2026-11-30"), "trial_end": _ts("2026-12-07"), "ended_at": None}
        (raw / alloc.TRIAL_WINDOWS_FILE).write_text(
            json.dumps({"status": "ready", "rows": [window], "unmapped_trial_subs": 0})
        )


def test_assemble_routes_the_no_uid_bucket_to_system_and_conserves_every_pool(tmp_path):
    _write_raw(tmp_path / "raw")
    res = alloc.assemble(tmp_path / "raw", tmp_path / "out", DAY, DAY)
    rows = {r["uid_hash"]: r for r in res["rows"]}
    system = rows["anonymous"]
    assert (system["plan"], system["cohort"]) == ("system", "system")
    assert system["shared_headcount"] == 0.0 and system["shared_activity"] == 0.0
    assert system["llm_openai_measured"] == pytest.approx(0.4)
    assert res["day_summary"][DAY]["cost_active_users"] == 3
    assert res["day_summary"][DAY]["system_attempts"] == 900_000
    # Without the system bucket's 900k attempts the users split the attempts quarter among themselves.
    assert rows[PAID]["shared_activity"] == pytest.approx(
        alloc.day_pools(COMPONENTS, 0, 0, 0)["shared_gcp"] * (0.5 / 3 + 0.25 * 300 / 600 + 0.25 * 1800 / 3600)
    )
    recon = {r["pool"]: r for r in res["recon"]}
    for pool in ("shared_gcp", "shared_gcp_activity", "audio_pipeline_gcp", "llm_openai", "gcp_total_export"):
        assert abs(recon[pool]["delta_pct"]) < 1e-6, pool
    total = {r["component"]: r["usd"] for r in res["long"] if r["segment_type"] == "total"}
    plans = collections_sum(res["long"], "plan")
    for component in ("variable_total", "variable_total_activity", "shared_activity"):
        assert plans[component] == pytest.approx(total[component], abs=1e-5)


def collections_sum(longs, segment_type):
    out = {}
    for r in longs:
        if r["segment_type"] == segment_type:
            out[r["component"]] = out.get(r["component"], 0.0) + r["usd"]
    return out


def test_assemble_propagates_measured_trial_status_to_user_days_and_plan_trial(tmp_path):
    import csv as _csv
    import importlib.util as _iu
    import sys as _sys

    _write_raw(tmp_path / "raw")
    res = alloc.assemble(tmp_path / "raw", tmp_path / "out", DAY, DAY)
    trial = {r["uid_hash"]: r["trial"] for r in res["rows"]}
    assert trial == {PAID: False, TRIAL: True, FREE: False, "anonymous": False}
    segs = {r["segment"] for r in res["long"] if r["segment_type"] == "plan_trial"}
    assert segs == {"unlimited_v2", "unlimited_v2_trial", "basic", "system"}
    plan_trial = collections_sum(res["long"], "plan_trial")
    total = {r["component"]: r["usd"] for r in res["long"] if r["segment_type"] == "total"}
    assert plan_trial["variable_total_activity"] == pytest.approx(total["variable_total_activity"], abs=1e-5)
    assert res["day_summary"][DAY]["trial_user_days"] == 1
    written = {r["uid_hash"]: r["trial"] for r in _csv.DictReader(open(tmp_path / "out" / "user_day_allocated.csv"))}
    assert written[TRIAL] == "True" and written[PAID] == "False"

    if str(_FINOPS) not in _sys.path:
        _sys.path.insert(0, str(_FINOPS))
    spec = _iu.spec_from_file_location("finops_load_bigquery_trial", _FINOPS / "load_bigquery.py")
    loader = _iu.module_from_spec(spec)
    spec.loader.exec_module(loader)
    assert ("trial", "BOOL") in loader.SCHEMAS["unit_cost_user_day"]
    tables, _ = loader.build_rows(tmp_path / "out", tmp_path / "raw", "run", "t", None, DAY)
    loaded = {r["uid_hash"]: r["trial"] for r in tables["unit_cost_user_day"]}
    assert loaded[TRIAL] is True and loaded[PAID] is False


def test_assemble_without_trial_artifact_leaves_trial_null_and_no_plan_trial_rows(tmp_path):
    _write_raw(tmp_path / "raw", with_trials=False)
    res = alloc.assemble(tmp_path / "raw", tmp_path / "out", DAY, DAY)
    assert {r["trial"] for r in res["rows"]} == {None}
    assert not [r for r in res["long"] if r["segment_type"] == "plan_trial"]
    assert res["day_summary"][DAY]["trial_user_days"] is None
