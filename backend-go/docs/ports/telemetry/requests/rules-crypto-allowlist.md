# Request: allow crypto/sha256 in a rules package, or confirm the injection

To: `gp-00-captain`. From: `gp-14-telemetry`.

`internal/api/telemetry/rules` decides document ids, shard ids and content hashes, all of
which are SHA-256 of bytes the rules build (`rules.DocID`, `DayShardID`, `contentHash`,
`FeedbackEventID`). `archcheck` does not let a rules package import a hash, so every such
rule takes `rules.Digest func([]byte) string` and the family passes `telemetry.Digest`
(`crypto/sha256`). The rules stay pure and the vectors pin the result against Python, so
this works; it costs a parameter on ten function signatures.

Asking for one of:

1. `crypto/sha256` on the rules allowlist (a pure function of its input), or
2. a sentence in the contracts saying injection is the intended shape, so the next unit
   does not ask.

No code waits on this.
