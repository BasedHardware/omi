# Account deletion and portability (D5, dark)

## Implicit state

The authenticated tenant selects the owner for admission and restore.
A marker outside users is the schedule and shared write fence.
A scheduler can deliver its opaque job ID at or after
wipe_due_at. Tenantless internal OIDC deliveries require a unique matching
marker whose document ID matches its uid. The claim transaction rechecks the
job and binds the owner for all subsequent effects. No scheduler or route is
installed here. Admission uses ACCOUNT_DELETION_GRACE_WINDOW_DAYS (default 14,
clamped to 0–365) when grace is enabled and requested. A zero window, disabled
grace, omitted grace or erase_now makes the job due immediately.
Admission does no billing, credential or provider work.
Only markers created by this unit can be claimed. Ordinary writers must use
docstore.Fenced. Hold placement and destructive work serialize on the same
legal hold gate. Each page checks the running job, lease and gate in its commit.

The inventory follows services/users/account_deletion.py, database/users.py,
database/user_data_deletion.py and services/users/data_export.py, plus PR 28129.
The wildcard includes future and parentless descendants. External adapters must
implement owner-scoped idempotent operations, including verified absence and
durable receipts for remote calls with uncertain outcomes. They must honor
cancellation and the supplied deadline. Provider implementations, cross-plane
delivery, reconciliation and production wiring remain cutover prerequisites.
The dark store assumes one Firestore plane. Only erasure requires the Redis mirror.
Export builds a complete in-memory document for the dark caller.

## Crash and race table

| Interruption | Durable result and recovery |
|---|---|
| Lost admission response | Join the same job and deadline. |
| Restore versus claim | Restore requires strictly future due time. The marker transaction decides. |
| Hold or competing worker | Refuse before effects. An expired matching lease can be reclaimed with a fresh token. |
| Effect before acknowledgement | Retry the same job and step identity. Keep the marker blocking. |
| Partial recursive deletion | Resume from surviving rows including missing parents. Remove the owner last. |
| Completion before acknowledgement | Keep the completed marker. A duplicate is refused without effects. |
| Export read failure | Return no document or completion signal. |

## Reviewing inventory drift

The Python snapshot is from dd1f6dafc985ff63775a99c8868d2036bae8a2da
plus the plugin change in BasedHardware/omi#28129. The requested historical
utils/account_deletion.py path is absent from this revision. Review
internal/api/accountdeletion/testdata/python_inventory.txt independently of
the Go plan when those sources change.

* Trace background_wipe_user_data, delete_account_credentials and
  purge_derived_user_data for provider, cache, billing and storage scopes.
  External names describe required operations. The payment adapter must
  recheck Play cancellation in this attempt before purchase removal.
* Follow users.delete_user_data to purge_user_subtree. Resolve imported
  collection constants and include indirect receipt keys. An owned row
  selects the explicit Firestore operation. Child rows document coverage
  by recursive traversal or by a grant's token query. The mirror row also
  requires removal of all seven Redis keys before deleting plugin_user_state.
* Extract the tuple literals ending in EXPORT_COLLECTIONS in data_export.py.
  Nested triples map the public key to parent/*/child. Add the explicit
  arrays in _iter_user_data_export_from_spool. The default golden omits
  empty optional image sections and the streaming completion suffix.

The Firestore export adapter reads stored rows. Production cutover still needs
the Python readers' decryption and logical memory history projection, plus
bounded spooling for large accounts. The shape fixture covers JSON structure,
not equality of derived values for encrypted or migrated accounts.
