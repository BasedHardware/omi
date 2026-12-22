# Release one Python hold that blocks a Go handback

For one `to_python` owner whose handback stops on `custody_conflict` because
Python holds a ledger row for an upload that Go already has. The script deletes
that row. It does not run the handback or close the coalescing group.

## When it must run

The repair **and** the completed handback must come before either of these:

- #29555, or any change that removes `resume_external_handback`. Python then
  stops finishing handbacks. apid still finishes one, but only for an upload
  that reaches apid.
- #29160, or any change that sets `BATCH_PIPELINE_SERVING_ENABLED` to false on
  `backend-integration`. That stops the coalescing drain. If Go has no receipt
  for the upload, the drain is what transcribes the held audio.

#29702 (read at `bf14b8af41`) does not need this order. It stops automatic
parking of `to_go` and `go` owners. An owner already in `to_python` still
finishes there, also while Go intake is paused: the Python owner fence returns
the pin and `accept_upload` calls `resume_external_handback`. Read this again if
that call changes before #29702 merges.

## Steps

1. Put `{"uid": ..., "content_id": ...}` in a 0600 file in a 0700 directory.
2. Dry run at `ro-prod`. Require `eligible`. Get approval for that `plan_sha256`.
3. Apply at `prod-operator` with that hash and a new `--undo-file`. The script
   saves the row, then rechecks everything in the delete transaction. A changed
   row, pin, epoch or cursor since the dry run is refused.
4. Require `committed`. On `uncertain_commit`, trust `row_after`, then run the
   dry run again. Never reuse or remove the undo file.
5. The next drain (about two minutes) or phone retry finishes the handback.
   Repeat the dry run until it says `already_repaired` with `row_after`
   `go_receipt`, or `python_work_exists` if Go had no receipt and Python
   admitted the held audio. Confirm the owner pin is `python` at the next epoch
   and that `custody_conflict` stops rising.

If the conflict continues with `row_after` `absent`, another row is blocking.
Use `--undo` and stop. Undo is refused once the handback has moved on.

## What stays open

When Go has the receipt, the coalescing group cannot close: `finish` needs a
Python intake and Go's handle has none. The drain retries about every two
minutes and creates no work. The group keeps one of the owner's quota slots, and
`begin_go_handoff` refuses a new move to Go while it is held. No change closes
such a group yet. The original audio stays stored until one does.
