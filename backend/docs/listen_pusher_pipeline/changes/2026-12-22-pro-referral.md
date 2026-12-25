# Pro referral qualification

Off by default. With exactly two QA accounts, only a pending inviter's link
or subscription refresh checks up to 16 completed conversations, newest first.
The pending claim saves the creation time and document ID of the last row.
It moves past a row deleted or changed before commit, and a page that runs out
of time keeps the rows it already checked.
After the oldest row, the next refresh starts over to find new speech. Python and Go completions use the same visibility
and positive-duration speech checks. The award transaction rechecks deletion,
revision and update time. Failed lookups leave the award pending for another
refresh. No referral work runs during finalization or integration delivery.

Rows without a creation time are outside the query. The check
decodes transcript segments without fetching audio or storing speech content.
See [synthetic coverage](../../../tests/unit/test_referrals.py).
