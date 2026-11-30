from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import gcd
from random import Random
import unittest

from scripts.listen_canary_guard import (
    Arm,
    Evidence,
    Population,
    STAGES,
    SocketCloses,
    Window,
    evaluate,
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
        before = evidence()
        self.assertEqual(evaluate(before).action, 'PASS')
        swapped = replace(before, candidate=before.incumbent, incumbent=before.candidate)
        self.assertEqual(evaluate(swapped).action, 'PASS')

    def test_holds_if_any_floor_or_telemetry_is_missing(self):
        before = evidence()
        low_stt = replace(before.candidate, stt=Population(0, 0))
        low_closes = replace(before.candidate, closes=SocketCloses(24, 120))
        for receipt in (
            replace(before, candidate=low_stt),
            replace(before, candidate=low_closes),
            replace(before, telemetry_complete=False),
            replace(before, stt_window=Window(START + timedelta(minutes=1), END)),
        ):
            self.assertEqual(evaluate(receipt).action, 'HOLD')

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
            stage=STAGES[-1],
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
