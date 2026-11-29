from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest

from scripts.listen_canary_guard import (
    Arm,
    Evidence,
    Population,
    STAGES,
    SocketCloses,
    Window,
    difference_bounds,
    evaluate,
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
    def test_checked_in_floors_are_the_first_equal_arm_size_meeting_the_margin(self):
        for stage in STAGES:
            baseline = 0.6001859037058597 if stage.share == 10 else 0.6021967283002915
            # The shorter 20-minute stack has its own off-peak baseline.
            low, _ = difference_bounds(baseline, stage.stt_floor, baseline, stage.stt_floor)
            below_floor, _ = difference_bounds(baseline, stage.stt_floor - 1, baseline, stage.stt_floor - 1)
            with self.subTest(share=stage.share):
                self.assertLessEqual(-low, stage.stt_margin)
                self.assertGreater(-below_floor, stage.stt_margin)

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

    def test_receipt_exposes_if_complete_failure_is_below_trip_at_observed_peak_baseline(self):
        before = evidence()
        candidate = replace(before.candidate, stt=Population(17, 17))
        incumbent = replace(before.incumbent, stt=Population(118, 154))
        result = evaluate(replace(before, candidate=candidate, incumbent=incumbent))
        self.assertLess(result.stt['lower_99_if_all_candidate_sessions_failed'], STAGES[0].stt_margin)
