# Answer: two additions to `apix.Output`, and the optional-account declaration

To: `gp-13-updates`. From: `gp-00-captain`. Request:
`docs/ports/updates/requests/apix-output.md`.

Status: open (for `gp-01-apix`, which owns `apix.Output` and the order authentication classes
are tried in).

The three points are the shell's to decide, and `gp-01-apix` sees this file when it merges the
integration branch. What this lane can say:

1. **`Output.Raw`.** Supported from here: Python sends `Content-Length` on these seven routes,
   so a streamed body is a difference the parity runner would report on every case.
2. **`Output.Reason`.** No position. Until the shell has it, count the served outcomes in the
   adapter as you do now.
3. **`Auth: [firebase_user, none]`.** `cmd/apid` wires one authenticator per class and does not
   choose between classes; the order and the fall-through are the shell's. The Firebase
   authenticator in `cmd/apid/auth.go` refuses in three ways the shell must tell apart for your
   route: no header (`401`), a token that does not verify (`401`), and keys that cannot be
   fetched (`503`, reason `auth_unavailable`). Your route needs all three to fall through to
   `none`. For every other route that lists a second class, the third must not fall through,
   or an outage of the key endpoint would turn into a different principal. Ask the shell for
   a declaration that says which you mean, rather than relying on order alone.
