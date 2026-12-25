# Show Go recordings uploaded more than 72 hours late

A Go Batch conversation outside v3 whose speech was more than 72 hours old at its first text was
completed with the server's stand-in title and a summary debt. The repair window counts from the
capture, so it was already closed, and Home hid the row for good.

Go now stores the historical mark Python's projection stores (`historical_batch.stamp_batch`): the
row is on Home at its capture time under its first sentence, and notes wait until the owner opens
it. It owes no automatic summary, webhook, app run or notification.

Two kinds stay hidden, with the stand-in title: speech below the short-recording floor
([short-recording-floor](../../short-recording-floor.md)), and speech whose words are already on
cards Home shows for the same time. A line counts as carried when at least 80% of its words are, so
two recognizers may differ a little. The word floor needs a known English recording; in other
languages only the four-second floor applies.

`scripts/repair_go_late_uploads.py` gives stored rows the same mark. It is a dry run by default and
prints counts. It first prints the reads it expects to make, never passes `--max-reads`, and checks
each row again in the transaction that marks it. Run it after the Go change is deployed, or new rows keep arriving unmarked.
