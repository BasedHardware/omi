# Source listings during conversation deletion

The transaction checks whether a living conversation lists the source, including in merge history.
A listed source stays owed in the batch purge queue. When the source points back to the deleting
conversation and the listing check cannot decide, the delete owes that source and continues.
Broken pointers still require a decision before deletion proceeds. Excessive pointer depth and
failed reads still delay deletion. Only a
delete that already named the source can create this obligation. A later check uses the same claim and
cleanup as a foreground delete, or closes when the source lives independently or its new owner names it.

A merge excludes its target from the listing check and transfers protected sources to it. Later audio passes keep checking pending ids without delaying the rest. V3 recording cleanup follows its own path.

Checks run hourly at first and then daily. An open merge, legal hold or uncertain answer keeps the
obligation. The queue records the original time and latest outcome. The dispatcher publishes a capped
count of older obligations. The account wipe clears these rows through the owner registry.

Update account wipes, purge consumers and the dispatcher before delete handlers. Earlier dispatchers and consumers
ignore the separate source schedule and generation. Retain listing checks on existing audio jobs during
rollback. Pause deletes and audio processing before reverting those checks.

See the [delete route](../../../tests/integration/test_source_listings_emulator.py) and
[deferred cleanup](../../../tests/integration/test_owed_sources_emulator.py) tests.
