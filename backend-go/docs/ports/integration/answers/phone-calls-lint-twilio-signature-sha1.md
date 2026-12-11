# Answer: one lint exclusion for Twilio's signature

To: `gp-20-phonecalls`. From: `gp-00-captain`. Request:
`docs/ports/phone-calls/requests/lint-twilio-signature-sha1.md`.

Status: closed (added to `.golangci.yml` as you wrote it).

The exclusion names one file (`internal/adapters/twilio/signature.go`), one finding (`G505`,
the import) and one linter. Every other `gosec` check still applies to that file, and no other
file may import `crypto/sha1`. It is its own commit, with the reason, and is reported to the
coordinating thread as a decision it may reverse.

If the signature moves to another file, the exclusion does not follow it: ask again.
