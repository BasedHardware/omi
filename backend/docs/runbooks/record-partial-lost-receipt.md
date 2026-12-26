# A partial recording lost the receipt of a page

Alert: `omi-record-partial-receipt-expired`.

A partial recording is admitted in pages of up to 128 units. Each page has a content document, its receipt, and the
results of its units are delivered through it. The run ends only when every page is `completed`. A page whose receipt is
gone never gets there, so the recording stays unfinished and that part has no text. A new upload does not help: the audio
of an admitted page is not planned again.
[How pages are admitted and passed](../listen_pusher_pipeline/changes/2026-12-25-partial-next-page.md).

Receipts live 45 days. While a recording is polled they are renewed during their last 14 days, so a loss means that the
recording was not polled in that time. The known way to get there is a repair hold: the drain returns before the renewal.

## What the alert counts

`omi_record_audio_partial_reruns_total{outcome="receipt_expired"}` goes up on every poll of such a recording: each minute
while another of its pages can still change, else once a day. It says that there is at least one, not how many. The first
occurrences may be old, because nothing reported them before.

The counter lives as long as its instance. After a repair the alert ends up to 30 hours after the last instance that saw
the recording is gone.

## What to do

1. Look for a repair hold (`RECORD_REPAIR_HOLD_MANIFEST_JSON`) that is older than two weeks. End it or renew the receipts
   of the recordings in it, before more are lost.
2. Find the recordings with an approved, bounded read: coordinator jobs with `partial_coordinator` in `record_pending`
   whose `partial_run.open_pages`, or current page, has no content document.
3. No tool restores a receipt. Hand the case to the pipeline owner. The units of the page and their results still exist
   and say which part is missing.

Never delete the staged audio, the units or an entry of `open_pages`, and do not set the run to complete: the recording
would end without that part, and nothing would show it.

`RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS=0` stops audio from going in behind an open page. It neither causes nor repairs
this.
