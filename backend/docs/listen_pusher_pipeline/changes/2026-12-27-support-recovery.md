# Single-account support recovery

The internal Support operator can retry a step of an existing manual Process request
and restore an explicitly requested private automatic discard after a logged preview.
The retry pins the choice token before claim. The restore checks the reviewed version,
the deletion marker and protection state inside the restore transaction.
Normal worker calls and normal app restores do not supply these optional checks.
Storage inspection reads metadata of one held generation and never changes retention.

Disable operator access using the existing support service controls if a check fails.
Verify the action receipt and actual account state before a new attempt.
