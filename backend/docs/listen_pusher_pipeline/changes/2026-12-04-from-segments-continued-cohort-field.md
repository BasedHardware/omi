# From-segments continuation cohort field (SCA-3846)

Date: 2026-12-04

The `from_segments_timing` event's `http` and `worker` records now carry
`continued`, a boolean. It is true when
`serving_for(FROM_SEGMENTS_CONTINUED_PROCESSING_MODE, uid)` puts a keyed macOS
or iOS request in the continuation cohort. The route sets it before intake. It
marks uid-cohort membership, so it stays true when intake returns early: a
completed-row replay, a `from_segments_processing_in_flight` 503, or a deleted
or covered response. It does not prove that a worker ran past the HTTP cut.

The rollout's step checks read it as follows:

- cohort attempts: `phase=http` records with `continued=true`;
- saves after a cut: `phase=worker` records with `continued=true`,
  `http_status=503` and `notes_succeeded=true`;
- cohort 503 share: cohort `http` records with status 503, divided by
  cohort attempts.

The field adds no uid and no metric label, and it changes no behavior.
