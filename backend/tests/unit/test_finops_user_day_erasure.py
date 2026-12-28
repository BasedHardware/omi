"""Synthetic user-day loads, real hold transaction bodies, no cloud clients."""

from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import importlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from database import fsr_read_cache, legal_holds
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

BACKEND = Path(__file__).resolve().parents[2]
FINOPS = BACKEND / "scripts" / "finops"
EVENT = "WARNING: event=finops_user_day_erase_skipped"


def marker(doc_id, done, **fields):
    row = dict(
        wipe_status="completed",
        wipe_job_id="synthetic-job",
        wipe_intent_at=done - timedelta(hours=2),
        wipe_auth_deleted_at=done - timedelta(hours=1),
        wipe_completed_at=done,
        post_delete_t7_status="pending",
    )
    doc = SimpleNamespace(
        id=doc_id,
        exists=True,
        create_time=row["wipe_intent_at"],
        update_time=done,
        to_dict=lambda: row | fields,
        reference=Mock(),
    )
    doc.reference.get.return_value = doc
    return doc


class UserDayErasure(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"FINOPS_USER_DAY_ERASE": "1", "FINOPS_AUTH": "cloudrun"}))
        self.enterContext(patch.object(sys, "path", [str(FINOPS), *sys.path]))
        self.erase = importlib.import_module("user_day_erasure")
        self.enterContext(patch.object(fsr_read_cache, "writing", lambda *_: nullcontext()))
        for name in (
            "_acquire_destructive_operation_transaction",
            "_mark_remote_erasure_transaction",
            "_finish_destructive_operation_transaction",
        ):
            self.enterContext(patch.object(legal_holds, name, getattr(legal_holds, name).to_wrap))

        self.now = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.docs = [marker("synthetic-a", self.now)]
        self.db = StrictFirestore()
        self.collection = self.enterContext(patch.object(self.db, "collection"))
        self.stream = self.collection.return_value.where.return_value.limit.return_value.stream
        self.stream.side_effect = lambda: iter(self.docs)
        self.key = self.erase.uid_hash("synthetic-a")
        self.proof = Mock(return_value={self.key: ("synthetic-a", "synthetic-job")})
        self.writer = Mock(project="fixture")
        self.job = Mock(state="DONE", location="US", project="fixture", error_result=None)
        self.writer.query.side_effect = self.submit
        bq = SimpleNamespace(QueryJobConfig=SimpleNamespace, ArrayQueryParameter=lambda *args: args)
        self.a = self.erase.Authority(
            self.now - timedelta(days=100), self.db, legal_holds, Mock(return_value=False), self.proof, bq, self.writer
        )

    def gate(self, uid):
        return self.db.rows[("legal_hold_deletion_gates", uid)]

    def submit(self, sql, *, job_id, **kwargs):
        self.job.job_id = job_id
        return self.job

    def run_pass(self):
        with redirect_stderr(StringIO()) as err:
            self.erase.after_load("fixture", "cost", "US", authority=self.a)
        return err.getvalue()

    def test_off_by_default_and_no_configuration_can_invent_an_authority(self):
        del os.environ["FINOPS_USER_DAY_ERASE"]
        self.assertEqual(self.run_pass(), "")
        self.collection.assert_not_called()
        os.environ["FINOPS_USER_DAY_ERASE"] = "1"
        with redirect_stderr(StringIO()) as err:
            for _ in range(2):
                self.erase.after_load("fixture", "cost", "US")
        self.assertEqual(err.getvalue().count(EVENT), 2)
        policy = json.loads((BACKEND / "deploy/monitoring/finops-user-day-erase-skipped.alert.json").read_text())
        self.assertIn(EVENT.split()[1], policy["conditions"][0]["conditionMatchedLog"]["filter"])
        self.assertTrue(policy["enabled"])

    def test_one_parameterized_capped_job_covers_all_dates_and_holds_every_owner_until_done(self):
        self.docs.extend([marker("synthetic-b", self.now - timedelta(days=30)), marker("held", self.now)])
        other = self.erase.uid_hash("synthetic-b")
        self.proof.return_value[other] = ("synthetic-b", "synthetic-job")
        self.db.rows["legal_holds", "held"] = {"active": True, "issuer": "admin", "schema_version": "legal_hold.v1"}

        def wait(**_):
            for uid in ("synthetic-a", "synthetic-b"):
                self.assertTrue(self.gate(uid)["remote_inflight"])
                self.assertEqual(self.gate(uid)["remote_unit"], self.job.job_id)
                with self.assertRaises(legal_holds.DestructiveOperationInProgress):
                    legal_holds._place_legal_hold_transaction.to_wrap(
                        self.db.transaction(), self.db, uid, "admin", True, datetime.now(timezone.utc)
                    )

        self.job.result.side_effect = wait
        self.assertEqual(self.run_pass(), "")
        self.collection.assert_called_once_with("account_deletions")
        self.writer.query.assert_called_once()
        (sql,), options = self.writer.query.call_args
        self.assertEqual(sql, "DELETE FROM `fixture.cost.unit_cost_user_day` WHERE uid_hash IN UNNEST(@owners)")
        self.assertEqual(options["job_config"].query_parameters, [("owners", "STRING", [self.key, other])])
        self.assertEqual(options["job_config"].maximum_bytes_billed, 2 * 1024**3)
        self.assertIsNone(options["job_retry"])
        self.job.result.assert_called_once()
        self.assertNotIn(("legal_hold_deletion_gates", "held"), self.db.rows)
        for uid in ("synthetic-a", "synthetic-b"):
            self.assertEqual(self.gate(uid)["state"], "completed")
            self.assertFalse(self.gate(uid)["remote_inflight"])

    def test_only_current_unreversed_wipes_after_activation(self):
        eligible = self.erase._eligible
        since = self.now - timedelta(days=60)
        for days in (0, 14, 30, 59):
            self.assertTrue(eligible(marker("a", self.now - timedelta(days=days)), since, self.now))
        old = marker("a", self.now - timedelta(days=61))
        self.assertFalse(eligible(old, since, self.now))
        old = marker("a", self.now)
        old.create_time = since - timedelta(days=1)
        self.assertFalse(eligible(old, since, self.now))
        expired = marker("a", self.now - timedelta(days=90))
        self.assertFalse(eligible(expired, self.a.activated_at, self.now))
        for fields in (
            dict(wipe_status="cancelled"),
            dict(wipe_status="failed"),
            dict(wipe_status="pending_deletion"),
            dict(wipe_intent_at=since - timedelta(days=1)),
            dict(wipe_completed_at=None),
            dict(wipe_completed_at=self.now + timedelta(seconds=1)),
            dict(wipe_auth_deleted_at=None),
            dict(wipe_completed_at=self.now.replace(tzinfo=None)),
            dict(post_delete_rewiped=True),
            dict(wipe_cancelled_at=since),
            dict(wipe_restored_at=since),
            dict(expires_at=self.now),
            dict(post_delete_t7_status="residual_found"),
            dict(post_delete_t0_check={"clean": False}),
            dict(late_agent_vm_cleanup=True),
            dict(wipe_failed_at=since),
            dict(uid="different"),
        ):
            with self.subTest(fields=fields):
                self.assertFalse(eligible(marker("a", self.now, **fields), since, self.now))

    def test_reload_after_weekly_recheck_requires_a_verified_outcome(self):
        check = dict(clean=False, residual=False, probe_errors=[], gateway_ledger_retention="retained_expiring")

        def allowed(**overrides):
            doc = marker(
                "synthetic-a",
                self.now - timedelta(days=14),
                post_delete_t7_status="retained_expiring",
                post_delete_t7_check={**check, **overrides},
            )
            return self.erase._eligible(doc, self.a.activated_at, self.now)

        self.assertTrue(allowed())
        self.assertFalse(allowed(residual=True))
        self.assertFalse(allowed(probe_errors=["timeout"]))
        self.assertFalse(allowed(gateway_ledger_retention="retained_ttl_off"))

    def test_one_marker_is_not_proof_against_an_active_owner(self):
        for answer in (
            None,
            {},
            {self.key: ("active", "synthetic-job")},
            {self.key: ("synthetic-a", "old-job")},
            {self.key: ["active", "synthetic-a"]},
        ):
            self.proof.return_value = answer
            self.assertIn(EVENT, self.run_pass())
        self.writer.query.assert_not_called()

    def test_duplicate_prefix_aborts_even_with_a_false_claim_of_uniqueness(self):
        self.docs.append(marker("synthetic-b", self.now))
        with patch.object(self.erase, "uid_hash", return_value=self.key):
            self.assertIn(EVENT, self.run_pass())
        self.writer.query.assert_not_called()

    def test_partial_marker_or_hold_reads_abort_everything_and_redact_errors(self):
        def interrupted():
            yield self.docs[0]
            raise TimeoutError(f"synthetic-a {self.key}")

        self.stream.side_effect = interrupted
        self.assertEqual(self.run_pass(), f"{EVENT} reason=verification_or_job_failed\n")
        self.stream.side_effect = lambda: iter(self.docs)
        self.docs.append(marker("synthetic-z", self.now))
        self.db.rows["legal_holds", "synthetic-z"] = {"active": False}  # incomplete authority
        self.assertIn(EVENT, self.run_pass())
        self.assertEqual(self.gate("synthetic-a")["state"], "failed")
        self.writer.query.assert_not_called()

    def test_interrupted_second_hold_check_releases_first_gate_without_submitting(self):
        self.docs.append(marker("synthetic-b", self.now))
        self.proof.return_value[self.erase.uid_hash("synthetic-b")] = ("synthetic-b", "synthetic-job")

        original = legal_holds.mark_remote_erasure

        def mark(uid, **kwargs):
            original(uid, **kwargs)
            if kwargs["inflight"] and uid == "synthetic-a":
                self.db.rows["legal_holds", "synthetic-b"] = {"active": False}

        with patch.object(legal_holds, "mark_remote_erasure", mark):
            self.assertIn(EVENT, self.run_pass())
        for uid in ("synthetic-a", "synthetic-b"):
            self.assertEqual(self.gate(uid)["state"], "failed")
            self.assertFalse(self.gate(uid).get("remote_inflight"))
        self.writer.query.assert_not_called()

    def test_oversize_marker_set_aborts_instead_of_erasing_a_subset(self):
        with patch.object(self.erase, "_MAX_MARKERS", 1):
            self.docs.append(marker("synthetic-b", self.now))
            self.assertIn(EVENT, self.run_pass())
        self.writer.query.assert_not_called()
        self.assertFalse(self.db.rows)

    def test_marker_changed_disappeared_or_sign_in_restored_inside_gate(self):
        doc = self.docs[0]
        missing = marker(doc.id, self.now)
        missing.exists = False
        for fresh in (
            missing,
            marker(doc.id, self.now, wipe_status="failed"),
            marker(doc.id, self.now - timedelta(days=1)),
        ):
            doc.reference.get.return_value = fresh
            self.assertIn(EVENT, self.run_pass())
        doc.reference.get.return_value = doc
        for restored in (True, None):
            self.a.sign_in_exists.return_value = restored
            self.assertIn(EVENT, self.run_pass())
        self.writer.query.assert_not_called()
        self.assertFalse(self.gate(doc.id)["remote_inflight"])

    def test_unknown_result_keeps_gate_and_forbids_resubmission(self):
        self.job.state = "RUNNING"
        self.job.result.side_effect = TimeoutError(f"synthetic-a {self.key}")
        for _ in range(2):
            self.assertEqual(self.run_pass(), f"{EVENT} reason=verification_or_job_failed\n")
        self.writer.query.assert_called_once()
        self.assertEqual(self.gate("synthetic-a")["remote_unit"], self.job.job_id)
        self.assertTrue(self.gate("synthetic-a")["remote_inflight"])

    def test_stale_remote_gate_never_logs_an_owner_hash(self):
        self.writer.query.side_effect = TimeoutError("unconfirmed submission")
        self.assertIn(EVENT, self.run_pass())
        gate = self.gate("synthetic-a")
        gate["started_at"] = self.now - timedelta(days=1)
        with self.assertLogs(legal_holds.logger, level="ERROR") as logs:
            self.assertIn(EVENT, self.run_pass())
            self.assertTrue(legal_holds._gate_blocks(gate, self.now))
        self.assertNotIn("owner_hash", str(logs.output))
        self.assertNotIn(self.key[:12], str(logs.output))
        self.assertNotIn("synthetic-a", str(logs.output))
        self.writer.query.assert_called_once()

    def test_confirmed_failure_can_retry_with_fresh_checks(self):
        self.job.result.side_effect = RuntimeError("over byte cap")
        self.assertIn(EVENT, self.run_pass())
        self.assertEqual(self.gate("synthetic-a")["state"], "failed")
        self.job.result.side_effect = None
        self.assertEqual(self.run_pass(), "")
        self.assertEqual(self.proof.call_count, 2)
        self.assertEqual(self.stream.call_count, 2)
        self.assertEqual(self.gate("synthetic-a")["state"], "completed")

    def test_catch_up_and_empty_frontier_each_run_after_load_without_changing_publication(self):
        entry = importlib.import_module("cloudrun_entry")
        loader = importlib.import_module("load_bigquery")
        today = datetime(2026, 10, 6).date()
        present = {(today - timedelta(days=n)).isoformat() for n in range(3, 14)}
        dates = entry.dates_for_run(today, present, "")
        self.assertEqual(dates, ["2026-09-22", "2026-10-04"])
        events = []
        args = ["load", "--derived", ".", "--raw", ".", "--run-id", "fixture"]
        self.enterContext(patch.object(sys, "argv", args))
        self.enterContext(patch.object(loader.load_mercury, "load", return_value={}))

        def submit(*args, **kwargs):
            events.append("erase")
            return self.submit(*args, **kwargs)

        self.writer.query.side_effect = submit
        self.enterContext(
            patch.multiple(
                loader,
                PROJECT="fixture",
                DATASET="cost",
                assert_writer_identity=lambda: "fixture",
                ensure_dataset=lambda: None,
                ensure_table=lambda _: None,
                load_replace=lambda name, *_: events.append(name) or 0,
                load_stripe_fees=Mock(return_value={}),
                load_vendor_balance=Mock(return_value={}),
                load_modulate_modelled=Mock(return_value={}),
                load_spend_daily=Mock(return_value={}),
                load_plan_revenue=Mock(return_value=0),
                build_rows=Mock(),
            )
        )
        tables = {
            name: []
            for name in ("unit_cost_user_day", "unit_cost_daily", "unit_cost_reconciliation", "plan_revenue_daily")
        }
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            for day in dates:
                tables["unit_cost_user_day"] = [] if day == dates[-1] else [{"date": day}]
                loader.build_rows.return_value = tables, [day]
                loader.main(erasure_authority=self.a)
            args.append("--dry-run")
            loader.main(erasure_authority=self.a)
        self.assertEqual(self.proof.call_count, len(dates))
        self.assertEqual(
            events, ["unit_cost_reconciliation", "unit_cost_user_day", "erase", "unit_cost_daily"] * len(dates)
        )
