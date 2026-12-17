from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from math import gcd
from random import Random
import unittest

from scripts.listen_canary_guard import (
    Arm,
    Evidence,
    Population,
    STAGES,
    SocketCloses,
    Stage,
    Window,
    evaluate,
    parse_evidence,
    stt_sample_floor,
)

START = datetime(2026, 11, 29, 13, tzinfo=timezone.utc)
END = START + timedelta(minutes=30)


def evidence() -> Evidence:
    return Evidence(
        STAGES[0],
        Window(START, END),
        Window(END - timedelta(minutes=5), END),
        Arm('candidate', Population(12, 20), SocketCloses(25, 120)),
        Arm('incumbent', Population(120, 200), SocketCloses(225, 1080)),
        capacity_healthy=True,
        telemetry_complete=True,
    )


def promotion_evidence() -> Evidence:
    before = evidence()
    healthy = Population(0, 2_000)
    return replace(
        before,
        candidate=replace(before.candidate, stt=healthy, stream_errors=healthy, reconnects=healthy),
        incumbent=replace(before.incumbent, stt=healthy, stream_errors=healthy, reconnects=healthy),
    )


class TestListenCanaryGuard(unittest.TestCase):
    def test_total_failure_trips_at_the_first_sample_floor_at_every_stage(self):
        before = evidence()
        for stage in STAGES:
            for baseline in (0.60, 0.77, 0.90):
                with self.subTest(share=stage.share, baseline=baseline):
                    floor = stt_sample_floor(baseline, stage.share)
                    self.assertIsNotNone(floor)
                    divisor = gcd(stage.share, 100 - stage.share)
                    candidate_units = stage.share // divisor
                    incumbent_units = (100 - stage.share) // divisor
                    candidate_total = floor * candidate_units
                    incumbent_total = floor * incumbent_units
                    candidate = replace(before.candidate, stt=Population(candidate_total, candidate_total))
                    incumbent = replace(
                        before.incumbent,
                        stt=Population(round(baseline * incumbent_total), incumbent_total),
                    )
                    receipt = replace(before, stage=stage, candidate=candidate, incumbent=incumbent)
                    self.assertEqual(evaluate(receipt).action, 'TRIP')
                    short_candidate_total = (floor - 1) * candidate_units
                    short_incumbent_total = (floor - 1) * incumbent_units
                    short = replace(candidate, stt=Population(short_candidate_total, short_candidate_total))
                    short_incumbent = replace(
                        incumbent,
                        stt=Population(round(baseline * short_incumbent_total), short_incumbent_total),
                    )
                    self.assertEqual(
                        evaluate(replace(receipt, candidate=short, incumbent=short_incumbent)).action,
                        'HOLD',
                    )

    def test_equal_close_rates_at_different_exposure_pass(self):
        before = promotion_evidence()
        self.assertEqual(evaluate(before).action, 'PASS')
        swapped = replace(before, candidate=before.incumbent, incumbent=before.candidate)
        self.assertEqual(evaluate(swapped).action, 'PASS')

    def test_holds_if_any_floor_or_telemetry_is_missing(self):
        before = promotion_evidence()
        low_stt = replace(before.candidate, stt=Population(0, 0))
        low_closes = replace(before.candidate, closes=SocketCloses(24, 120))
        for receipt in (
            replace(before, candidate=low_stt),
            replace(before, candidate=low_closes),
            replace(before, telemetry_complete=False),
            replace(before, stt_window=Window(END - timedelta(minutes=9), END)),
        ):
            self.assertEqual(evaluate(receipt).action, 'HOLD')

    def test_reviewed_25_percent_stt_regression_is_reported_without_a_gross_trip(self):
        before = promotion_evidence()
        receipt = replace(
            before,
            stage=Stage(25, 20 * 60),
            stt_window=Window(END - timedelta(minutes=20), END),
            candidate=replace(before.candidate, stt=Population(9, 28)),
            incumbent=replace(before.incumbent, stt=Population(200, 1_000)),
        )
        result = evaluate(receipt)
        self.assertEqual(result.action, 'PASS')
        self.assertGreater(result.stt['two_arm_upper_tail'], result.stt['trip_alpha'])
        self.assertGreater(result.stt['upper_99'], 0.005)

    def test_equal_stt_rates_pass_at_or_above_the_gross_floor_in_every_stage(self):
        before = promotion_evidence()
        for stage in STAGES:
            with self.subTest(share=stage.share):
                floor = stt_sample_floor(0.60, stage.share)
                self.assertIsNotNone(floor)
                total = ((floor + 4) // 5) * 5
                healthy = Population(3 * total // 5, total)
                receipt = replace(
                    before,
                    stage=stage,
                    candidate=replace(before.candidate, stt=healthy),
                    incumbent=replace(before.incumbent, stt=healthy),
                )
                self.assertEqual(evaluate(receipt).action, 'PASS')

    def test_each_promotion_signal_requires_1000_observations_in_both_arms(self):
        before = promotion_evidence()
        for arm_name in ('candidate', 'incumbent'):
            for signal in ('stream_errors', 'reconnects'):
                with self.subTest(arm=arm_name, signal=signal):
                    arm = replace(getattr(before, arm_name), **{signal: Population(0, 999)})
                    receipt = replace(before, **{arm_name: arm})
                    self.assertEqual(evaluate(receipt).reason, 'insufficient eligible observations for promotion')

    def test_each_promotion_signal_requires_an_upper_bound_within_its_margin(self):
        before = promotion_evidence()
        for signal, margin in (('stream_errors', 0.005), ('reconnects', 0.01)):
            with self.subTest(signal=signal):
                counts = Population(100 if signal == 'reconnects' else 20, 2_000)
                receipt = replace(
                    before,
                    candidate=replace(before.candidate, **{signal: counts}),
                    incumbent=replace(before.incumbent, **{signal: counts}),
                )
                result = evaluate(receipt)
                self.assertEqual(result.action, 'HOLD')
                self.assertEqual(result.promotion[signal]['margin'], margin)
                self.assertGreater(result.promotion[signal]['upper_99'], margin)

    def test_promotion_can_pass_at_the_floor_with_a_clear_improvement(self):
        before = promotion_evidence()
        healthy = Population(0, 1_000)
        baseline = Population(20, 1_000)
        receipt = replace(
            before,
            candidate=replace(before.candidate, stt=healthy, stream_errors=healthy, reconnects=healthy),
            incumbent=replace(before.incumbent, stt=baseline, stream_errors=baseline, reconnects=baseline),
        )
        self.assertEqual(evaluate(receipt).action, 'PASS')

    def test_receipt_parses_new_populations_and_holds_without_them(self):
        before = promotion_evidence()
        receipt = asdict(before)
        receipt['share'] = before.stage.share
        receipt = json.loads(json.dumps(receipt, default=datetime.isoformat))
        self.assertEqual(evaluate(parse_evidence(receipt)).action, 'PASS')
        for signal in ('stream_errors', 'reconnects'):
            del receipt['candidate'][signal]
            del receipt['incumbent'][signal]
        self.assertEqual(evaluate(parse_evidence(receipt)).action, 'HOLD')

    def test_trips_on_health_and_each_gross_signal(self):
        before = evidence()
        high_closes = replace(before.candidate, closes=SocketCloses(76, 120))
        high_stt = replace(before.candidate, stt=Population(180, 200))
        healthy_stt = replace(before.incumbent, stt=Population(20, 200))
        for receipt, reason in (
            (replace(before, capacity_healthy=False), 'unhealthy capacity'),
            (replace(before, candidate=high_closes), 'socket-close ceiling exceeded'),
            (replace(before, candidate=high_stt, incumbent=healthy_stt), 'gross STT regression'),
        ):
            result = evaluate(receipt)
            self.assertEqual((result.action, result.reason), ('TRIP', reason))

    def test_control_sampling_noise_does_not_trip_at_the_reviewed_90_percent_case(self):
        before = evidence()
        receipt = replace(
            before,
            stage=Stage(90, 20 * 60),
            candidate=replace(before.candidate, stt=Population(125, 162)),
            incumbent=replace(before.incumbent, stt=Population(12, 18)),
        )
        self.assertNotEqual(evaluate(receipt).action, 'TRIP')

    def test_at_most_one_and_a_half_percent_of_routed_same_rate_windows_trip(self):
        before = evidence()
        baseline = 0.77
        for stage in STAGES:
            floor = stt_sample_floor(baseline, stage.share)
            self.assertIsNotNone(floor)
            divisor = gcd(stage.share, 100 - stage.share)
            candidate_total = floor * (stage.share // divisor)
            incumbent_total = floor * ((100 - stage.share) // divisor)
            random = Random(5567 + stage.share)
            trips = 0
            for _ in range(10_000):
                candidate_bad = sum(random.random() < baseline for _ in range(candidate_total))
                incumbent_bad = sum(random.random() < baseline for _ in range(incumbent_total))
                receipt = replace(
                    before,
                    stage=stage,
                    candidate=replace(before.candidate, stt=Population(candidate_bad, candidate_total)),
                    incumbent=replace(before.incumbent, stt=Population(incumbent_bad, incumbent_total)),
                )
                trips += evaluate(receipt).action == 'TRIP'
            with self.subTest(share=stage.share, floor=floor):
                self.assertLessEqual(trips, 150)

    def test_all_failed_incumbent_has_no_comparator_headroom(self):
        before = evidence()
        incumbent = replace(before.incumbent, stt=Population(100, 100))
        verdict = evaluate(replace(before, incumbent=incumbent))
        self.assertEqual(verdict.action, 'HOLD')
        self.assertIsNone(verdict.stt['minimum_per_arm'])
