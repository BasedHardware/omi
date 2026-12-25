# A connection to Modulate that does not open is left after ten seconds

`modulate_prerecorded_from_bytes` waited up to 300 seconds for a connection to open, the limit meant for the
transcription itself. The person's deletion is checked before the call, so audio could be sent up to five minutes
after that check. The batch call (`modulate_batch_async`) already had ten seconds.

The connection now has ten seconds for TCP and ten for TLS, so at most about 20. Reading the answer keeps 300.

**The audio is not lost when this happens.** The error is the same `httpx.ConnectTimeout` as before, only sooner, and
every caller treats it as before:

| Caller | After a connection that did not open |
|---|---|
| Phone file upload | one more attempt under a second later, then the piece fails as `timeout`, retryable: the job runs it again and the server and the phone keep the file |
| Recovery of a held recording | no second attempt; the recording stays held |
| Fast finish | no second attempt; the recording goes to the batch pipeline |
| Voice message in the chat | one more attempt, then an error answer; the person sends it again, as before |

`omi_batch_pipeline_vendor_connect_seconds{vendor,outcome}` times every new connection of both calls. `outcome` is
`ok`, or the step that failed: `tcp_timeout`, `tcp_error`, `tls_timeout`, `tls_error`. A reused connection is not
counted. Numbers only. If `ok` connections come close to ten seconds, the limit is too tight.

No switch; revert to undo. Checked by `tests/unit/test_vendor_connect_timing.py` (through the real httpx connection
code) and `tests/unit/test_modulate_prerecorded_language.py`.
