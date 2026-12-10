# Go session admission and compute fences

The dark Go session path sends long uploads in bounded admission requests with a
single polling handle. Owner privacy refusal blocks staging and paid compute,
revokes outstanding reservations, and leaves ambiguous paid calls as terminal
failures. An enqueued conversation deletion blocks targetless admission until
the affected capture interval is known. Expired paid reservations are settled
even if no compute workers are polling, so they cannot stall upload completion.

The existing flags and Go owner pin still control routing. An enabled Go compute
flag with a missing URL or audience logs a warning and starts the Python pump.

[Go session log contract](../../../../backend-go/internal/session/CONTRACT.md)
