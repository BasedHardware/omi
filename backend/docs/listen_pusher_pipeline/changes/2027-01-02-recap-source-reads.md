# Source verification on the daily recap list

The owner list checks up to 30 recaps together. Above 30 unique conversation IDs it uses the live account checks for released derivatives. For a bounded set of withdrawals, the reader also looks up cards backed by those recordings and verifies the affected references directly.

When a deletion marker, cut or inconclusive probe prevents that shortcut, the list reads card metadata in batches of 50. The owner card reader checks backing recordings, reciprocal claims, claimant markers and nearby cuts. Only cards cleared unchanged can skip transcript reads. Aliases, redirects, missing clocks and uncertain cards still go through full verification.

A bounded query for marker IDs can answer a whole batch when the result ends before its limit. A full result requires the usual ID queries. The reader retries a missing recording batch result once within the original budget. A second incomplete result still fails the page so clients keep their cached recaps. Only the exception class is logged for failed recording batches.

The change ships with the Python backend and can be reverted without data changes. There is no flag or index change. The HTTP cases in `tests/unit/test_owner_list_sources.py` cover retries and marker overflow. The Firestore cases in `tests/integration/test_reader_source_state.py` cover the read count and changes to backing recordings.
