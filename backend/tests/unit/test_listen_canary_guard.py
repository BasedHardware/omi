from dataclasses import replace
from datetime import datetime, timedelta, timezone
from random import Random
import unittest

from scripts.listen_canary_guard import (
    Arm,
    Evidence,
    Population,
    STAGES,
    SocketCloses,
    Window,
    binomial_upper_tail,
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
            for baseline, floor in ((0.01, 1), (0.10, 2), (0.60, 10), (0.77, 18), (0.90, 44)):
                with self.subTest(share=stage.share, baseline=baseline):
                    self.assertEqual(stt_sample_floor(baseline), floor)
                    candidate = replace(before.candidate, stt=Population(floor, floor))
                    incumbent = replace(before.incumbent, stt=Population(round(100 * baseline), 100))
                    receipt = replace(before, stage=stage, candidate=candidate, incumbent=incumbent)
                    self.assertEqual(evaluate(receipt).action, 'TRIP')
                    self.assertGreater(binomial_upper_tail(floor - 1, floor - 1, baseline), 0.01)
                    short = replace(candidate, stt=Population(floor - 1, floor - 1))
                    self.assertEqual(evaluate(replace(receipt, candidate=short)).action, 'HOLD')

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

    def test_at_most_one_percent_of_simulated_same_rate_windows_trip(self):
        before = evidence()
        for baseline, count in ((0.60, 10), (0.77, 18), (0.77, 28), (0.77, 56), (0.90, 44)):
            incumbent = replace(before.incumbent, stt=Population(round(100 * baseline), 100))
            trip_at = {
                bad
                for bad in range(count + 1)
                if evaluate(
                    replace(
                        before, incumbent=incumbent, candidate=replace(before.candidate, stt=Population(bad, count))
                    )
                ).action
                == 'TRIP'
            }
            random = Random(5567)
            trips = sum(sum(random.random() < baseline for _ in range(count)) in trip_at for _ in range(20_000))
            with self.subTest(baseline=baseline, count=count):
                self.assertTrue(trip_at)
                self.assertLessEqual(trips, 200)

    def test_all_failed_incumbent_has_no_comparator_headroom(self):
        before = evidence()
        incumbent = replace(before.incumbent, stt=Population(100, 100))
        verdict = evaluate(replace(before, incumbent=incumbent))
        self.assertEqual(verdict.action, 'HOLD')
        self.assertIsNone(verdict.stt['minimum_per_arm'])
