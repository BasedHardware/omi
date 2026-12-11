# Users parity

[Request](../../users/requests/parity-observations.md)

Status: open

- Scope privacy memo normalization to the version field on the relevant operations. Require lowercase 32-hex format on both sides and assert rotation from the seeded prior version. Keep the generated-ID comparator as-is.
- The harness already compares `redis_after`. Record and observe the explicit Redis keys changed or deleted, including null for deleted keys.
- Keep the profile projection mismatch visible. Require evidence from supported older clients before approving a departure.
- Register parity factories in the parity binary's map. Pilot and users remain runnable there.
- Handle the location-consent 422 OpenAPI schema delta on the Go/parity side and keep it out of Python `backend/routers/users.py`.
