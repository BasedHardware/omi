from fastapi.responses import JSONResponse
from prometheus_client import Counter


from utils.sync import upload_response_attribution as attribution


def test_rollover_outcomes_are_bounded_and_count_only_the_original_answer(monkeypatch):
    counter = Counter('omi_record_wal_handoff_rollover_total', 'test', ('route', 'outcome'), registry=None)
    monkeypatch.setattr(attribution, 'ROLLOVER', counter)
    for route in ('/v2/sync-local-files', '/v2/capture-receipts/upload'):
        for s1, unsigned in ((False, False), (True, False), (True, True)):
            for refusal in (*attribution._ROLLOVER_REFUSALS, 's1_replayed', 'user-supplied', 'replayed'):
                response = JSONResponse({}, status_code=409)
                attribution.mark_rollover(response, refusal, s1=s1, unsigned=unsigned)
                attribution._observe_rollover(route, response, '409', 'session_mismatch')
            answer = JSONResponse({'status': 'completed'}, status_code=202)
            attribution.mark_rollover(answer, 'replayed', s1=s1, unsigned=unsigned)
            for status in (202, 503):
                replacement = JSONResponse({'status': 'completed'}, status_code=status)
                attribution._observe_rollover(route, replacement, str(status), '-')
            attribution._observe_rollover(route, answer, '202', '-')
    values = {
        (sample.labels['route'], sample.labels['outcome']): sample.value
        for metric in counter.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
    }
    assert len(values) == 162
    for route in ('sync', 'receipt'):
        for prefix in ('', 's1_', 'unsigned_'):
            assert values[route, prefix + 'replayed'] == 1
            assert values[route, prefix + 'unknown'] == 3
            assert all(values[route, prefix + reason] == 1 for reason in attribution._ROLLOVER_REFUSALS)
