from types import SimpleNamespace
from unittest.mock import Mock

import pytest


from utils.batch_pipeline import archive_followup as follow


def test_wait_report_counts_rows_and_file_references(monkeypatch):
    work = Mock()
    projected = work.order_by.return_value.limit.return_value.select.return_value
    projected.stream.return_value = [
        Mock(to_dict=Mock(return_value={'wait_reason': reason, 'since': since, 'paths': paths}))
        for reason, since, paths in [
            ('record_jobs_missing', 8, ['one', 'two']),
            ('record_jobs_missing', 4, ['three']),
            ('unexpected', 7, ['four', 'one']),
        ]
    ]
    totals = follow.waiting_report(work, 10)
    work.order_by.assert_called_once_with('waiting_since')
    work.order_by.return_value.limit.assert_called_once_with(5_001)
    assert totals['record_jobs_missing'] == [2, 3, 6]
    assert totals['other'] == [1, 1, 3]
    assert totals['audio_coverage_unproven'] == [0, 0, 0]
    follow.publish_report([], totals)
    assert follow.REASON_FILES.labels('record_jobs_missing')._value.get() == 3
    follow.clear_report()
    assert not next(iter(follow.REASON_ROWS.collect())).samples


@pytest.mark.parametrize('size', [5000, 5001])
def test_report_overflow(size):
    work = Mock()
    stream = work.order_by.return_value.limit.return_value.select.return_value.stream
    stream.return_value = [Mock(to_dict=lambda: {'since': 1, 'paths': ['same']})] * size
    totals = follow.waiting_report(work, 10)
    if size == 5000:
        assert totals['other'] == [5000, 1, 9]
    else:
        assert totals is None


def test_failed_reason_scan_preserves_existing_gauges(monkeypatch):
    work = Mock()
    work.order_by.return_value.select.return_value.limit.return_value.stream.return_value = iter([])
    work.where.return_value.count.return_value.get.return_value = [[SimpleNamespace(value=3)]]

    def broken(**kwargs):
        yield Mock(to_dict=lambda: {'since': 1, 'paths': []})
        raise TimeoutError

    work.order_by.return_value.limit.return_value.select.return_value.stream.side_effect = broken
    monkeypatch.setattr(follow, '_next_counts', 600)
    rows, reasons = follow.report(work, 10)
    assert reasons is None
    follow.publish_report(rows, reasons)
    assert follow.WAITING.labels('waiting')._value.get() == 3
    assert follow.OVERDUE.labels('waiting')._value.get() == 3
    assert follow._next_counts == 600
    follow.clear_report()
