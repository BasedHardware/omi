# Source listings during conversation deletion

The transaction checks whether a living conversation lists the source, including in merge history.
A listed source stays owed in the batch purge queue. When the source points back to the deleting
conversation and the listing check cannot decide, the delete owes that source and continues.
Broken pointers require a decision unless this delete already marked the source. Excessive
pointer depth and failed reads still delay deletion. Only a delete that already named the
source can create this obligation. A later check uses the same claim and
cleanup as a foreground delete, or closes when the source lives independently or its new owner names it.

A merge excludes its target from the listing check and passes protected or undecided sources to it.
An existing source that cannot be erased does not extend the parent's audio schedule. An owed source
gets its own two passes when claimed. Later audio passes keep checking pending ids without delaying
the rest. V3 recording cleanup follows its own path.

Checks run hourly at first and then daily. An open merge, legal hold or uncertain answer keeps the
obligation. The queue records the original time and latest outcome. The dispatcher checks up to five sources per pass
separately from the ordinary queue. The purge leader publishes the oldest wait in seconds and a
count of obligations older than 30 days, capped at 1,000. Any positive count for five minutes
triggers a warning in the agent tier, which sends no message. The account wipe clears these rows through the owner registry.

Update account wipes, purge consumers and the dispatcher before delete handlers. Earlier dispatchers and consumers
ignore the separate source schedule and generation. Retain listing checks on existing audio jobs during
rollback. Pause deletes and audio processing before reverting those checks.

See the [delete route](../../../tests/integration/test_source_listings_emulator.py) and
[deferred cleanup](../../../tests/integration/test_owed_sources_emulator.py) tests.
