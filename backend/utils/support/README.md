# Support operator commands

The code behind `scripts/support/ops.py` ([runbook](../../docs/runbooks/support-operator-cli.md)). Each command
group is one module with a `register(groups)` function; the CLI writes the audit record around every handler.

| Module | Owns |
| --- | --- |
| `holds.py`, `held_uploads.py` | Legal holds; approved cancellation of held uploads |
| `deletion_requests.py` | The mark on an account whose owner asked for deletion |
| `retention.py` | What is still kept for one account's conversations |
| `dsar_export.py`, `dsar_export_audio.py`, `dsar_coverage.py`, `dsar_parts.py` | The data copy for one account |
| `account.py`, `plan_correction.py`, `plan_correction_receipts.py` | Account operations and plan repair |
| `transcription_credit.py` | Support transcription credit |
| `late_sound.py` | Shows sound again that a deletion hid |
| `timed_erasure_keeps.py` | Sends the list of accounts whose hidden speech no timer erases |

Output and audit records carry counts, states and digests, never customer content.
