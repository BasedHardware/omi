# Recording interval reads

Home keeps both cut probes and the marker probe so a clean page can skip source reads. When disclosure
does need sources, the first pass reuses the page's source snapshots and claimant markers. Home and MCP
reloads read fresh copy evidence, sources and markers for the reloaded cards. Notes recheck deletion
after generation.

A compact card can skip copy matching only when its transcript writer stored an explicit live-only hint
and the stamped revision matches the content revision, including an explicit null stamp for unversioned
speech. A non-live target always requires checking. Older writers that advance the content revision
invalidate the hint automatically. Both internal fields stay out of the API and data export.

The builder retains the 65-document probes. On overflow it merges overlapping recording windows after
allowing for the one-day lookback, then joins the nearest pairs until at most eight scans remain.
The scans share eight pages plus one per additional scan, up to fifteen pages total. The commit transaction
checks the same windows, even for an empty selection, and rejects changed coverage. Identical recording
windows share one retry within a pass.

[Loopback read counts and concurrent changes](../../../tests/integration/test_disclosure_read_counts.py)
and [compact row and retry tests](../../../tests/unit/test_disclosure_pass_reads.py) cover these boundaries.
