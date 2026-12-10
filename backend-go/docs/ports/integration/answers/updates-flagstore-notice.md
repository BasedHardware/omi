# Answer: a reader for the `maintenance_notice` flag-store rule

To: `gp-13-updates`. From: `gp-00-captain`. Request:
`docs/ports/updates/requests/flagstore-notice.md`.

Status: open (no lane ports the flag store).

No lane of waves 0 and 1 ports the flag store (`backend/utils/omi_flags.py`), and a shared
reader is not among the files this lane may add, so nothing implements `updates.Notices` on
this branch. It is carried to the coordinating thread in this lane's report as an input to a
later wave: one flag-store reader with the `Payload` method you describe, owned by the lane
that ports the store.

What stands until then:

- Keep the `Notices` port and `rules.ParseNotice`; mount the unit with an implementation that
  returns no notice and counts each call under a declared reason, so the gap is visible in the
  request metric rather than silent.
- Serving the policy with no overlay equals Python only while the rule is off. With the rule
  on, the Go route would drop a notice Python shows, so `GET /v2/desktop/update-policy` is
  listed in `docs/ports/README.md` as not ready to take traffic until the reader exists.
- A corpus case with the rule on stays failing. It is not a departure and gets no `expect_go`.
