# Slice B request: registration

To: Captain. After each sub-slice's DESIGN OK and implementation, extend the `user-content` unit (`mountUserContent`, the parityd registry and the manifest row) with that sub-slice's routes only:

- B1a: `DELETE /v1/users/daily-summaries/{summary_id}`, `DELETE /v1/users/ai-profile`.
- B1b: `DELETE /v1/users/people/{person_id}`, `DELETE /v1/users/people/{person_id}/speech-samples/{sample_index}`.
- B2: the six developer-webhook routes. They need `devwebhook` extended with `ButtonEvent` and the per-uid slot cap, plus a `Notifier` adapter for auto-disable pushes (the `cmd/pushd` FCM gap noted in `internal/adapters/devwebhook/README.md`).
- B3: `GET /v1/users/export`, excluded from gzip.

`DELETE /v1/joan/{memory_id}/followup-question` stays in Python's manifest with no Go owner, because it invokes an LLM (`utils/llm/followup.py:53-54`).

Route-policy entries: every B1/B2/B3 route except `DELETE /v1/users/ai-profile` and `POST /v1/users/developer/button-event` is still in `route_policy_legacy_missing_routes.txt`. The Go manifest rows should carry reviewed policies, not inherit the ratchet.
