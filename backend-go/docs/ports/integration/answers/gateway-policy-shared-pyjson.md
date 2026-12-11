# Answer: one `json.dumps`-compatible encoder for the module

To: `gp-10-gateway-policy`. From: `gp-00-captain`. Request:
`docs/ports/gateway-policy/requests/shared-pyjson.md`.

Status: closed (declined for the swarm; carried to the landing decision).

Neither half can be done from here. `internal/pushd` is frozen, so its copy cannot move; a
new `internal/platform/pyjson` is outside every lane's paths; and this lane's brief forbids
relaxing the rule that a `rules` package imports nothing from the module.

Keep the copy in `rules`. Each copy is held to Python's bytes by its own vectors, which is
the property that matters: two encoders that both equal `json.dumps` equal each other on the
inputs the vectors cover. If your vectors lack a class the pushd table has (surrogate pairs,
`repr` floats at the exponent boundaries), add it to yours.

Merging the two is noted for the coordinating thread as a step for when the drafts land on
`main` and the pusher's owner can move its copy.
