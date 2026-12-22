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
3. `source ~/.local/bin/gcp-agent-env.sh prod-operator`, then apply with that hash and a new `--undo-file`. The script
   saves the row, then rechecks everything in the delete transaction. A changed
   row, pin, epoch or cursor since the dry run is refused.
4. Require `committed`. On `uncertain_commit`, trust `row_after`, then run the
   dry run again. Never reuse or remove the undo file.
5. The next drain (about two minutes) or phone retry resumes the handback. One
   attempt copies at most two pages of 100 receipts, and an empty page ends it.
   Once Go's receipt is on the repaired row, the drain answers from that row and
   no longer advances the handback. Any later page then waits for the owner to
   send an upload that is not in the ledger yet. No timer does it.
   Repeat the dry run until it settles:

   | Dry run says | Meaning |
   |---|---|
   | `already_repaired`, `row_after` `go_receipt` | Go's receipt is in place. Go keeps the upload. |
   | `refused`, reason `owner_state` | The owner has left `to_python`. With no Go receipt, this is the success answer: Python has admitted the held audio. |
   | `already_repaired`, `row_after` `absent` | Not settled yet. Wait for the next drain. |

   In both settled cases confirm that the owner pin is `python` at the next
   epoch and that `custody_conflict` has stopped rising.

If the conflict continues with `row_after` `absent`, another receipt in the same
page is blocking. Leave the row absent and investigate that one. Do not undo:
that puts back a row known to conflict. The held audio stays in its group.

Use `--undo` only when the target file named the wrong row. It is refused once
the handback has moved on.

## What stays open

When Go has the receipt, the coalescing group cannot close: `finish` needs a
Python intake and Go's handle has none. The drain retries about every two
minutes and creates no work. The group keeps one of the owner's quota slots, and
`begin_go_handoff` refuses a new move to Go while it is held. No change closes
such a group yet. The original audio stays stored until one does.

This includes an upload the user cancelled. Go's cancellation is kept and nothing
is transcribed, but the held copy of the audio has no expiry. Only an account or
conversation purge removes it. The repair does not delete it: that needs its own
decision.
