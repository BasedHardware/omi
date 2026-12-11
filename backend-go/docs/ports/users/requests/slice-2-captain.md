# Users Slice 2 captain requests

- Mount `GET /v1/users/migration/requests` (2b) with the users Firebase policy and a `docstore.FencedRead` store. The handler must not write response bytes from inside the read transaction (see the 2b gate in `DESIGN-SLICE-2.md`). The gateway route is exact-path and GET-only. `POST` on the same path stays with Python, because its body is a union of an object migration and a migration start.
- Keep three POST paths on Python in the gateway table: `/v1/users/migration/requests`, `/v1/users/migration/batch-requests` and `/v1/users/migration/requests/data-protection-level/finalize`. Also keep `DELETE /v1/users/store-recording-permission`.
- Add `POST /v1/users/private-cloud-sync` and `POST /v1/users/training-data-opt-in` to the apid inventory only after ports A1 and N1 merge (`slice-2-cross-lane.md`). Until then they stay off the Go mount.
- Parity corpus: allow a request-scoped normalizer for the account-authority receipt digest and epoch, in the same style as the Slice 1 privacy-memo rule. Record the Redis keys each request touches, so that the absence of a Go write to `user:{uid}:data_protection_level` is asserted.
