# Filter deleted intervals in recording exports

A partially deleted V3 source may survive another card's deletion. Owner
exports, DSAR and consented Support now share the
[recording disclosure rules](../conversations-v3.md#day-pagination-and-reconcile-reads).
This read-only change applies on deployment. Existing archives and signed
links are unaffected. No backfill or physical deletion runs here.

Synthetic tests exercise partial, full and pending deletion, a failed
deletion lookup, an ordinary export, a late deletion while building the
archive and an encrypted support read. See `test_pre_pairing_quarantine_export.py`,
`test_support_dsar_export.py` and `test_support_api.py`.

Reduced sources omit unscoped summaries and attachments. The export sets
`recording_redactions.applied` when the filter runs. If any source was
reduced or any deletion marker exists, Support must use `--no-audio`
because the raw attachment inventory cannot prove interval ownership.
