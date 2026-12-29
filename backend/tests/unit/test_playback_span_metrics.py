"""The standalone repair uses its own registry rather than the process defaults."""

from scripts import record_projection_rebuild_job as job


def test_consumer_scrape_exposes_packing_failures(monkeypatch):
    monkeypatch.setattr(job.batch_pipeline_projection_rebuild, 'enabled', lambda: True)
    monkeypatch.setattr(job.record_seal_repair, 'require_runtime', lambda: None)
    monkeypatch.setattr(job.projection, 'billed_reads', lambda: 0)
    monkeypatch.setattr(job.projection, 'run_job', lambda **kw: {'outcome': 'ok', 'gauges': {}})
    monkeypatch.setattr(job.time, 'sleep', lambda _: None)
    registries = []
    monkeypatch.setattr(job, 'start_http_server', lambda port, registry: registries.append(registry))
    assert job.main('consume') == 0
    assert registries[0].get_sample_value('omi_playback_span_roundtrip_failures_total') is not None
    assert registries[0].get_sample_value('omi_go_batch_session_audio_damaged_total') is not None
