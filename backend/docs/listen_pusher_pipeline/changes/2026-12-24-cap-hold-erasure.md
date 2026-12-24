# Preserve held audio during recovery

After transcription or a batch handoff, cleanup takes the account audio deletion gate
and checks each stored generation. A hold or failed check leaves the manifest for
later cleanup. Processing stays settled. No flag or wire change.

Covered by the synthetic recovery and versioned storage cases in
`tests/unit/test_held_content_deletion.py`.
