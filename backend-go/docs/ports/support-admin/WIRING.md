# Support admin Slice 1 handoff

The staged `supportadmin.Unit` declares rows 1–12. For operator routes it consumes an authenticated operator, then commits `support_actions`, resolves the stored owner where applicable, checks target custody, performs the read and finishes the audit. Row 6 resolves its owner and checks custody without an operator or audit. Rows 6–7 use the existing conditional read-time expiry behavior through `ExpiryWriter`. Its transaction must recheck the data-plane deletion marker, user existence and exact state version. Cache invalidation follows a committed update or a compare miss that discovers a stage change. The staged service suppresses expiry writes for missing, deleting or cross-plane targets.

| Integration boundary | Binding needed |
| --- | --- |
| apix and Firebase | Install single-header HMAC key auth, support-role auth and `OperatorIdentity` in the shared shell without altering other admin routes. Bind signed, time-checked and revocation-checked Firebase assertions and the pinned `adminData` lookup. The isolated staging composition uses `Identity.Bind` to give its authenticator a request-local slot. |
| Pinned Firestore | Bind `PinnedAuditDocuments` to the same data-plane database passed to `supportadminstore.New`. `docstore.Global` excludes `support_actions` and `support_audit_log` in Round 11. The writer needs create and existing-document update. |
| G2, target reads and expiry | Bind `Directory` and its projected `OwnerDocuments` reads to the authoritative plane. The root custody reads use the pinned store. Supply the data-plane expiry transaction separately. |
| Lookup and trace | Bind exact Firebase email resolution, read-only subscription/activity/usage projections and the metadata-only conversation window. |
| Content | Bind owner-checked feedback chat hydration, the private diagnostics bucket reader and a read-only owner-checked ledger. |
| Redis | Bind the shared limiter for row 6 and the fair-use meter using the same bucket duration, feature settings and limits as enforcement. |

The draft is outside the generated `apid` inventory. A `mount_*.go` file becomes part of the mount generator's input, so the Captain should add the adapter composition and regenerate registration together after the shared dependencies are available. `MountSupportAdminDraft` composes the isolated parity adapter with supplied ports. The Captain owns its registry entry and fixture providers. The seed cases have `then: null` for the Python recorder. The two audit omission cases also have Firestore emulator assertions on the persisted documents.

The support inspection responses expose the target deletion decision as `deletion_blocks`. Public case status preserves the Python response fields and exposes no target uid. The draft discards email-like values from free-text audit fields and never copies the lookup email into either audit record.
