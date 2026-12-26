# Stuck sync watchlist producer

This producer reviews only confirmed accounts in the private support watchlist. It does not estimate the full customer population. Each signature reports affected, assessed, and unknown accounts plus the oldest stuck age. Missing account mappings, missing clocks, an incomplete custody join, stale evidence, and read failures remain unknown.

The script is read-only. It runs six Firestore reads per confirmed account, caps each aggregation at 500, allows at most 160 candidates and 960 read operations per pass, stops after 15 minutes, and reserves one pass per UTC day in the output directory. It does not paginate, scan a collection, create indexes, change production configuration, or write product data. Its only outputs are private local files.

## Private inputs

Prepare a JSON watchlist outside GitHub, Multica, and the knowledge base. The file must be mode `0600` and have this shape:

```json
{
  "schema_version": 1,
  "accounts": [
    {
      "account_ref": "private-support-case-ref",
      "mapping_status": "confirmed",
      "pipeline_scope": "batch_v1",
      "uid": "private-user-id",
      "latest_upload_at": "2026-12-01T09:00:00Z",
      "upload_checked_at": "2026-12-01T11:55:00Z",
      "latest_upload_evidence_ref": "private-upload-evidence-ref",
      "affected_work_scope": "64 lowercase hex characters",
      "affected_signature": "whole_lane_stopped",
      "case_served_at": "2026-12-01T10:00:00Z",
      "custody": {
        "receipt_scope": "same 64-character work scope",
        "finalization_scope": "same 64-character work scope",
        "receipt_at": "2026-11-28T10:00:00Z",
        "finalization_state": "pending",
        "finalized_at": null,
        "checked_at": "2026-12-01T11:55:00Z",
        "evidence_ref": "private-custody-evidence-ref"
      }
    },
    {"account_ref": "unmapped-private-case-ref", "mapping_status": "unknown", "pipeline_scope": "unknown"}
  ]
}
```

`affected_work_scope` is `scope_for(uid, sync_content_ledger_document_id)` from the module. It is a SHA-256 token and must match the case consumer's opaque work scope. `case_served_at` is the serving time after which this case may be advanced. Each row's optional `custody` object is its per-account finalization observation; matching fresh receipt/finalization scopes with `finalization_state` of `pending`, `failed`, or `missing` can count as stuck after 48 hours. Incomplete or mismatched joins remain unknown.

The optional SCA-4936 preflight receipt is a separate mode `0600` JSON file with `schema_version: 1`, `source: "SCA-4936"`, a confirmed `account_ref` in the watchlist, its `uid_sha256` (SHA-256 of the UTF-8 UID), `affected_work_scope`, equal `receipt_scope` and `finalization_scope`, `finalization_state: "completed"`, `receipt_at`, `finalized_at`, a recent `checked_at`, and a private `evidence_ref`. The producer validates this receipt only as run eligibility; it does not copy the completed state onto a candidate or override a row's custody observation.

`latest_upload_at`, `upload_checked_at`, and `latest_upload_evidence_ref` must describe the confirmed account's latest upload clock and be refreshed within 24 hours. Without a fresh upload observation, the first two signatures remain unknown. A `pipeline_scope` other than `batch_v1` is not read and stays unknown.

Before the first production pass, SCA-4936 must provide that one-account mapping and receipt-to-finalization evidence. The receipt must be refreshed within 24 hours. Without it, the script refuses to construct a Firestore client. Keep the output directory private (`0700`) and shared across daily invocations so its exclusive UTC-day marker enforces the one-pass limit.

## Run

Only run after the SCA-4936 preflight evidence is recorded and reviewed. Use the dedicated read-only production identity:

```sh
. ~/.local/bin/gcp-agent-env.sh ro-prod
PYTHONPATH=backend backend/.venv/bin/python -m scripts.stuck_sync_watchlist \
  --project based-hardware \
  --watchlist "$PRIVATE_WATCHLIST" \
  --preflight-evidence "$SCA4936_PREFLIGHT" \
  --output-dir "$PRIVATE_OUTPUT_DIR"
```

The private output directory receives `current.md`, `accounts.json`, and `sca-6004.json`, all mode `0600`. `current.md` contains only aggregate signature coverage and expires 24 hours after generation. It records whether coverage is complete. `accounts.json` contains private case references and per-account classifications, never UIDs. `sca-6004.json` is the SCA-6005 schema-1 consumer contract and contains only positive same-work recoveries; its `account` field is the confirmed UID and must remain in this private store. A recovery requires a valid all-success ledger completion after `case_served_at`, a matching affected-work scope, finalization after serving, and a private evidence reference. Unrelated, stale, missing, or earlier completions are not emitted.

The first pass must not exceed the SCA-6005 measured envelope: six billed reads and about 200 index entries per account, at most 160 attempts / 960 billed reads and 15 minutes. Stop on missing index or authority, cost/query-shape deviation, incomplete query coverage, budget denial, or timeout. Do not add indexes or fall back to pagination or scans. A projected rate above 10M reads/day requires SCA-2173. Synthetic tests do not authorize a production pass. Recovery is emitted only when the valid ledger completion and finalized timestamp are both later than `case_served_at` and the scopes match exactly.
