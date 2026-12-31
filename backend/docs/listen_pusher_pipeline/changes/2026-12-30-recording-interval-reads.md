# Recording interval reads

Home uses the source snapshots and claimant markers it just read for the first disclosure of a page. A reload
reads the card, sources, markers and copy evidence again. The compact transcript flag is internal. A missing
flag on a compact card with recording references keeps the copy check. A sync revision or a non-live target
also keeps it. Writers stamp the flag together with the transcript. No backfill or rollout flag is required.

The builder checks up to one page of cuts per field before scanning the recording window. It repeats the
selection inside the commit transaction, including when the original selection was empty. Retries for identical
windows share one selection within that pass. Notes recheck deletion after generation.

[Loopback read counts and concurrent changes](../../../tests/integration/test_disclosure_read_counts.py)
and [compact row and retry tests](../../../tests/unit/test_disclosure_pass_reads.py) cover these boundaries.
