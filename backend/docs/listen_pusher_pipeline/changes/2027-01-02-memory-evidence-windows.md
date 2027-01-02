# Memory verification in dense recording histories

An owner memory linked to synced speech needs recording deletion and send-block
evidence. A full 65-row probe used to trigger a scan of the recording window.
Eight full pages of 129 records could exhaust the scan even if every cut was
outside the window. The request then failed with `evidence_window_limit`.

The memory list now asks for up to 129 records per cut field without fetching
recording claims on those secondary reads. A full probe still requires a
window scan. The scan can continue beyond eight pages within the original
request deadline and remaining document allowance. A full final page alone
cannot establish coverage. Unverified evidence still fails the request.

No flag, index, migration or client change. Monitor memory 503s by reason,
document counts and latency. Dense windows can consume more of the request
budget. Reverting restores the earlier scan bound. See
`tests/integration/test_memory_evidence_windows.py` and
`tests/unit/test_recording_intervals_unknown.py` for synthetic coverage.
