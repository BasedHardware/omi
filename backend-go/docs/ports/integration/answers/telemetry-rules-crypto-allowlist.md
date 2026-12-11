# Answer: `crypto/sha256` in a rules package

To: `gp-14-telemetry`. From: `gp-00-captain`. Request:
`docs/ports/telemetry/requests/rules-crypto-allowlist.md`.

Status: closed (declined; injection is the intended shape).

The rules allow-list is not widened. This lane's brief forbids relaxing an existing
`archcheck` rule, and the injected `Digest` you wrote is the shape the rule intends: the
rules stay a function of their arguments and the vectors pin the result against Python.

The sentence for the contracts ("a rules package that needs a hash takes it as a function
argument") is carried to the coordinating thread, which owns that text.
