# A connection to Modulate that does not open is left after ten seconds per address

`modulate_prerecorded_from_bytes` waited up to 300 seconds for a connection to open, the limit meant for the
transcription itself. The person's deletion is checked before the call, so audio could be sent long after that check.
The batch call (`modulate_batch_async`) already had ten seconds.

The connection now has ten seconds. This synchronous client gives them to each address of the vendor in turn (six on
2026-12-25), then ten to TLS. One address that does not answer costs ten seconds; all of them, about 70 instead of 30
minutes. The name lookup has no limit, as before. Reading the answer keeps 300.

**The audio is not lost when this happens.** The error is the same `httpx.ConnectTimeout` as before, only sooner, and
every caller treats it as before:

| Caller | After a connection that did not open |
|---|---|
| Phone file upload | unchanged: uploads use the batch call |
| Recovery of a held recording | Soniox is asked when the recording may go there. If that fails too, its one automatic attempt is spent and it stays held as `failed_held`, with its audio |
| Old cap-hold recovery | one request, a second one at least 30 minutes later, then the audio is kept and not tried again |
| Fast finish | the default path sends each chunk at most twice under its own, shorter limit, unchanged; then the batch pipeline takes the recording |
| Speaker sample check | the checks that run under a deadline keep their own, shorter limit; the others now get the ten seconds too. A failure is temporary and the sample stays, as before |
| Voice message in the chat | one more attempt, then an error answer; the person sends it again, as before |

While Modulate does not accept connections at all, held recordings use up their one attempt faster than before: each
gives up after about a minute instead of thirty. Soniox takes the ones that may go there.

`omi_batch_pipeline_vendor_connect_seconds{vendor,outcome}` times every new connection of both calls, except those under
a caller's own deadline. `outcome` is `ok`, or the step that failed: `tcp_timeout`, `tcp_error` (also a failed name
lookup), `tls_timeout`, `tls_error`. A reused connection is not counted. Numbers only. Many `ok` between five and ten
seconds mean the limit is too tight. An `ok` above ten means an address was dead and the next one answered.

No switch; revert to undo. Checked by `tests/unit/test_vendor_connect_timing.py` (through the real httpx connection
code) and `tests/unit/test_modulate_prerecorded_language.py`.
