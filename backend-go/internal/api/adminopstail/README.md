# adminopstail

The full inventory is for tests. Only the reviewed subset below is mounted in the private service. See [DESIGN](../../../docs/ports/adminopstail/DESIGN.md).

| Rule | Test |
| --- | --- |
| Inventory and exclusions | `TestInventory` |
| Scheduler scope | `TestScope` |
| Closed requests, approvals, consent and time bounds | `TestValidation` |
| Content-free technical reports | `TestTechnicalReport` |
| Prompt audiences and order | `TestRollout` |
| Half-hour gate and absent receipt secret | `TestHalfHour` |
| HTTP status, access, response projections and writes | `TestHTTPRoutes` |

Caller review at 6c1e1766

* The web/admin fair-use mutation handlers use Firestore and Redis directly. The Python maintenance script prints endpoint names as instructions. Retire the three backend mutation routes.
* No HTTP caller was found for pipeline-ledger census or explain. Retire both endpoints separately from the underlying ledger jobs.
* Keep support_ops on its IAM service. The support bot and its invocation contract are documented in backend/docs/runbooks/support-api-cloud-run.md. Do not mount those routes on public apid.

## Private support service

`cmd/supportd` mounts health, account resolution, dossier, trace, hold listing,
held-upload listing, retention and the three transcription credit routes.
Keep the private IAM service separate from the two Firebase CLI routes in apid.
No deployment file selects the new command.

Run `parity.port_goldens.support_roles` as described in the
[supportadmin README](../supportadmin/README.md). The recorder exercises the
actual Python support app against a fresh Firestore emulator. It replaces ID
token verification and the cloud metadata providers locally. The compressed
action recording includes the account, audit and paid release after each call.
The comparison checks audit and release key relationships before replacing
generated IDs. Run from backend-go with

```sh
./scripts/with-firestore.sh go test -race ./cmd/supportd ./internal/adapters/adminopstailstore
```

| Check | Test |
| --- | --- |
| IAM and operator header matrix across the 16 Python routes | `TestPythonSupportIAM` |
| Ten selected routes and six excluded routes | `TestSupportServerBoundary` |
| 216 requests, including dry runs, approval, audit digests, parked uploads and storage metadata | `TestPythonSupportActions` |
| Single-attempt balance update and release intent | `TestCreditChangeInvalidatesPreview` |

### Dependencies before cutover

* Confirm the Cloud Run invoker binding and the audience and caller list from
  SUPPORT_API_AUDIENCE and SUPPORT_API_ALLOWED_CALLERS. Use the workload identity
  for Identity Platform email lookup, Firestore reads, customer credit updates,
  support_actions and go_paid_releases writes, bucket listings and Firestore
  database and backup schedule metadata. Validate the release reconciler.
* Match FIRESTORE_PROJECT and FIRESTORE_DATABASE to the customer plane. Check
  OMI_ENV_STAGE, SUBSCRIPTION_LAUNCH_DATE and SUPPORT_TRANSCRIPTION_CREDIT_ENABLED.
  Validate the allowance-held index on owner_key, state, capture_at and segment_id.
  Compare hourly fallback to the deployed monthly aggregation settings.
* Match BUCKET_PRIVATE_CLOUD_SYNC, BUCKET_MEMORIES_RECORDINGS, BUCKET_AUDIO_DERIVED
  and BUCKET_AUDIO_CANONICAL_REGIONAL. Retention lists versions and soft deletes
  independently for each prefix. The local test uses loopback metadata servers.
* Keep the hold detail, place and release group on Python until docstore can page
  the per-account hold event history. Changes also require the destructive-operation
  gate, erase gate and generation-checked temporary holds on both buckets.
* Held-upload cancel needs the shared legacy cancellation transaction and eraser.
  DSAR export needs the multi-plane export and signing workflow. Conversation
  display needs the non-owner card projection and recording interval checks.
