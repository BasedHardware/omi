def test_relative_upload_anchor_requires_one_device_run_and_one_time_basis(monkeypatch):
    from utils.sync.clock_run import ESTIMATED_POLICY
    from utils.sync.receipt_provenance import upload_run
    from utils.sync.receipt_clock import POLICY

    paths = ['audio_clkerun1_1700000000.bin', 'audio_clkerun1_1700000002.bin']
    context = {'capture_clock_policy': ESTIMATED_POLICY}
    key = upload_run('file-set', 'device', paths, context)
    assert key and key == upload_run('file-set', 'device', paths[::-1], context)
    assert key != upload_run('other-set', 'device', paths, context)
    assert key != upload_run('file-set', 'other-device', paths, context)
    assert not upload_run('file-set', None, paths, context)
    assert not upload_run('file-set', 'device', paths + ['audio_1700000004.bin'], context)
    assert not upload_run('file-set', 'device', paths, {'capture_clock_policy': POLICY})
    assert not upload_run('file-set', 'device', paths, {**context, 'retained_capture_offsets_by_name': {paths[0]: 2}})
    monkeypatch.setenv('CONVERSATIONS_V3_ABSORB_LATE_SPEECH', 'off')
    assert not upload_run('file-set', 'device', paths, context)
