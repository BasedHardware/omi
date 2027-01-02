# Source verification on the daily recap list

The owner list checks up to 30 recaps together. Above 30 unique conversation IDs it uses the same live account checks as released memories and tasks. Recaps are generated from verified conversations. When the probes establish that only a few sources could have changed visibility, the reader checks those sources and affected cards directly. A deletion marker, cut, withdrawal or inconclusive probe still requires direct verification.

A bounded query for marker IDs can answer a whole batch when the result ends before its limit. A full result requires the usual ID queries. The reader retries a missing recording batch result once within the original budget. A second incomplete result still fails the page so clients keep their cached recaps. Only the exception class is logged for failed recording batches.

The change ships with the Python backend and can be reverted without data changes. There is no flag or index change. The HTTP cases in `tests/unit/test_owner_list_sources.py` cover retries and marker overflow. The Firestore cases in `tests/integration/test_reader_source_state.py` cover the read count and changes to backing recordings.
