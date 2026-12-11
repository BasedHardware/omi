# Register the staged Slice 1a draft

The draft declares rows 1–13 in `integrationsstore.Unit`. It contains no production mount.
Its domain types live in `internal/integrations`. The requested lane scope keeps the HTTP
shell adapter in `internal/adapters/integrationsstore` because `make arch` reserves the top-level
domain package for code without `apix` dependencies.

## Captain wiring

- Mount only the 13 declared routes. Install `integrationsstore.Store` as the
  `apix.AuthDevAPIKey` authenticator for the integration routes, and use the standard Firebase
  authenticators and deletion gate for first-party traffic. Preserve the pre-existing developer
  authentication for other units.
- Bind the non-provisioning subscription identity and messaging rollout policy to `Plans` and
  `ChannelConfig` for row 7. The phone-oriented plan adapter does not expose the plan identifier
  needed for the channel allowlist. Use the supplied fenced transaction for the subscription read.
- Bind the owner-projected memory list, presented conversation list, Typesense search and
  owner-fenced hydration, and action-item list for rows 10–13. The projection interfaces take
  the admitted `apix.Call`. Keep each data owner's access rules, decryption, ordering, malformed
  row handling and read limits in its adapter. For search, use the same discarded filter during
  search and hydration.
- Register `Kit.MountIntegrations` in parityd with test implementations of the owner ports.
  Add the unit and its route policies to the registry and mount generator. Convert the staged
  fixtures in `testdata/parity/integrations/` into recorder cases after registration and record
  against Python with the approved Go departures. Code and fixtures were traced against Python
  at `eac3c43b5b1de4b8f2b3f047804f960d047016b7`.

## Before serving

- Add a masked point read to `docstore.Tx` for rows 1–3. The staged adapter uses narrow typed
  decoding and restricts status output to the public fields. The existing transactional point
  read still transfers the full document to the SDK, including legacy credential fields on
  grant documents. The Google onboarding adapter reduces access-token presence to a bool.
- Add a projected root-collection scan to `docstore.Tx` for the owner-filtered import list.
  The staged query is bracketed by the read-write deletion-fence transaction and the results
  are released only after it succeeds. The query currently runs on a separate Firestore snapshot.
- Preserve Python's route-specific invalid-key message on memories when the shared auth input
  can identify the concrete route. The current shell exposes the same `app_id` path value to
  authentication for all four developer routes, so the draft uses the shared 403 message.
- Record expected deletion responses for the developer routes and the invalid integration-key
  and foreign-job 404 cases. The HTTP gate's marker and the transactional marker are counted
  separately in the staged emulator fixtures. The guarded developer views add their own
  owner-scoped reads.
- Keep rows 14 and later outside this mount and parity unit.
