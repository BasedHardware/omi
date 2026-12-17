"""PL-1169: the legacy ordered merge must preserve the split recording's order."""

import json
from pathlib import Path

from tests.unit.test_batch_pipeline_stalled_fresh_regression import split_recording
from utils.batch_pipeline.merge import OrderedMerge

CASE = Path(__file__).resolve().parents[3] / 'backend-go/cmd/workerd/testdata/split_recording_parity.json'


def test_pl1169_late_recording_part_advances_under_fresh_arrivals(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'true')
    case = json.loads(CASE.read_text())
    expected = [f'part-{part}' for part in case['capture_order']]
    store = split_recording()
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=8)
    independent = store.rows['jobs', 'later']
    entries = []
    for arrival in range(case['fresh_arrivals']):
        # Each arrival has its own ready result, outside the recording's frozen binding.
        segment = f'fresh-{arrival:02d}'
        store.rows['jobs', segment] = dict(
            independent,
            segment_id=segment,
            capture_at=20 + arrival,
            ready_at=100 + arrival,
            result=dict(independent['result'], segment_id=segment, result_uri=f'gs://results/{segment}'),
        )
        entry = merge.commit_next('heavy', 200 + arrival)
        if entry is not None:
            entries.append(entry)

    recording_entries = [entry for entry in entries if entry['segment_id'] in expected]
    assert [entry['segment_id'] for entry in recording_entries] == expected
    assert [entry['previous_segment_id'] for entry in recording_entries] == [None, *expected[:-1]]
    assert recording_entries[0]['fresh_capture'] is False
    assert all(store.rows['jobs', segment]['merge_pending'] for segment in ('dead', 'held', 'gap'))
