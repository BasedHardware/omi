# Detect playback gaps independently of saver reports

The workerd sample leader checks published audio every 15 minutes. The
[monitoring runbook](../../runbooks/batch-runtime-ramp.md#standalone-saver-deployment)
describes the index sample limits and alerts for missing marks, expiry and slow writes.
The dashboard shows file throughput and both running and desired saver pods.
No change to [saver claims](../audio-custody-and-playback.md#playback-saver-claims)
or deployment settings. See `TestPlaybackSample` and `test_go_batch_alerts.py`.
