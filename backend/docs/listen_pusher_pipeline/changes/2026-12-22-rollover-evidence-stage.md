# Distinguish missing proof from a rejected capture envelope

On both upload routes, a final session mismatch can report
`skip_capture_evidence` before the server checks any packets. For this
router decision the existing `sync_upload_decision` log includes two fields.

* `capture_manifest` is `absent` for a missing header, `unverified` when no
  usable claims survived verification and empty-file filtering, `unbound`
  when claims survived but server provenance did not pass, and `bound` when
  server provenance passed. An empty supplied header counts as unverified.
* `capture_claims` is `invalid` if parsing produced no claims, otherwise
  `parsed`. Parsed claims can still fail strict envelope or receipt checks.

A bound manifest with parsed claims here means the strict envelope check
did not pass. An absent manifest alone does not identify the reason the
client omitted it. An unsigned candidate can also reach the strict check.
If either field is missing, leave the stage unknown. Other refusal paths
do not provide this detail.

This uses the existing response attribution switch and adds no metric labels
or storage calls. Neither upload eligibility nor the HTTP response changes.
The synthetic multipart cases in `tests/unit/test_sync_upload_decision.py`
exercise both routes. After rollout, verify the fields on a final 409 joined
to a request by trace, time, route and revision. Count retries separately
from affected recordings.
