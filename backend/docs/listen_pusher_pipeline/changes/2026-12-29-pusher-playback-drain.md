# Finish closing playback updates during Pusher shutdown

A socket can acknowledge its rolling restart before its last audio batch finishes.
Pusher prioritizes closing updates during the socket drain.
At shutdown, waiting close retries run without sleeping.
The coordinator shares the existing four-second background completion window
across the queue. The worker and queue bounds, shutdown timeouts and
[durable markers](../audio-custody-and-playback.md#durable-playback-projection-rebuild-debt)
stay in place.

This supersedes the sentence in [Native close-v2](2026-11-15-native-close-notify.md#optional-playback-work)
about a draining pod leaving the marker as its only debt. An interrupted update
still leaves the marker for later repair.

Compare the drain_finished, drain_dropped and drain_permanent outcomes of
omi_pusher_close_refresh_retries_total with the playback_drain warning at shutdown.
The final scrape can miss the last updates. This ships with Pusher and adds no
switch. Roll back the Pusher image to revert.
See [the shutdown tests](../../../tests/unit/test_pusher_playback_shutdown.py).
