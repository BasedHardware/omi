# iOS beta soak receipt storage access review

Status: approved by David and provisioned 2026-12-05 (SCA-6956). The bucket, service account, custom role, conditional binding and Codemagic group `mobile_ios_beta_soak_receipts` exist as specified below. Live checks with the service account's own token passed: create (`ifGenerationMatch=0`), replacement at the observed generation, HTTP 412 on stale and duplicate generations, delete of the probe, and HTTP 403 on bucket list, bucket metadata, objects outside the prefix and a non-public bucket elsewhere in the project. The account has no project, folder or org bindings. Public `allUsers` buckets elsewhere in the project are readable by any identity and are outside this grant.

## Design

Use a dedicated Cloud Storage bucket in project `based-hardware`:

- Bucket: `based-hardware-omi-ios-beta-soak-receipts-prod` (global bucket name; confirm availability before provisioning).
- Location: `US` multi-region.
- Uniform bucket-level access enabled; public access prevention enforced; no bucket/object ACL grants and no retention lock.
- The bucket contains only soak receipts under `ios-beta-soak/`. Configure lifecycle deletion of current receipt objects at age 30 days. This exceeds the 20-hour soak window and bounds stale receipt retention; do not add Object Versioning.
- The receipt object is named `ios-beta-soak/{APP_ID}/{BETA_GROUP_ID}/{BUILD_ID}`. Its body is empty. Its only custom metadata field is `first-observed-at`, an ISO-8601 UTC timestamp. A missing object means no qualifying observation has been recorded. An empty `first-observed-at` value is a tombstone that resets the soak after the exact build is removed or becomes ineligible.
- The writer reads the exact object with `HEAD` (`storage.objects.get`), creates a missing object with `x-goog-if-generation-match: 0`, and replaces the observed generation with `x-goog-if-generation-match: {generation}` for timestamps and tombstones. A ready receipt is read back by generation after the App Store Connect check.

## Codemagic configuration

Create a dedicated environment-variable group named `mobile_ios_beta_soak_receipts` and attach it only to the `mobile-daily-train` workflow. Do not reuse the `google_play` group's GCP credential.

- Plain variable `TRAIN_IOS_BETA_SOAK_BUCKET`: `based-hardware-omi-ios-beta-soak-receipts-prod`.
- Secure variable `TRAIN_IOS_BETA_SOAK_GCP_SERVICE_ACCOUNT_CREDENTIALS`: service-account JSON for the dedicated principal `omi-ios-soak-receipts@based-hardware.iam.gserviceaccount.com`.
- No receipt credential is needed by `mobile-rollout-advance`; the receipt is observed as part of the daily train's beta and production-admission paths.

The code reads these dedicated names and returns a not-ready/HOLD result when the bucket, credential, token, receipt read, conditional create, or replacement is missing or denied. It does not fall back to `GCLOUD_SERVICE_ACCOUNT_CREDENTIALS` or `GOOGLE_APPLICATION_CREDENTIALS`.

## OAuth scope

The writer mints its token with `https://www.googleapis.com/auth/devstorage.read_write`. That is the narrowest Cloud Storage OAuth scope that permits object writes (the alternatives are `read_only` and `full_control`). The scope only caps what the token may attempt; effective access is the intersection with IAM, and this principal's only grant is the prefix-conditioned role below, so the token cannot read, write or list anything outside `ios-beta-soak/` in the dedicated bucket (verified live; see Status).

## Proposed IAM grant

Create project custom role `mobileIosBetaSoakReceiptRW` with exactly:

- `storage.objects.get` — read the named receipt and its metadata.
- `storage.objects.create` — conditionally create or write a receipt.
- `storage.objects.delete` — required by Cloud Storage to replace an existing object. This permission also permits a direct delete of receipt objects in the scoped prefix, so keep the bucket dedicated and the condition exact.

Do not grant `storage.objects.list`, bucket permissions, ACL permissions, or any project-wide storage role. `storage.objects.list` is evaluated on the bucket resource and cannot be restricted to an object prefix by a `resource.name` condition; omitting the permission means the identity cannot list any bucket objects. The binding below also requires the object resource type and scopes access to the receipt prefix. Confirm that this service account has no inherited/unconditional storage grants elsewhere before enabling the Codemagic secret.

Cloud Storage requires both `storage.objects.create` and `storage.objects.delete` to replace existing objects. Bucket-level IAM Conditions require uniform bucket-level access. References: [Cloud Storage IAM permissions](https://cloud.google.com/storage/docs/access-control/iam-permissions), [Cloud Storage IAM conditions](https://cloud.google.com/storage/docs/access-control/iam), [gcloud conditional bucket binding](https://cloud.google.com/sdk/gcloud/reference/storage/buckets/add-iam-policy-binding).

After David approves, an operator with IAM administration rights can apply this exact grant:

```sh
gcloud iam roles create mobileIosBetaSoakReceiptRW \
  --project=based-hardware \
  --title="Mobile iOS beta soak receipt RW" \
  --description="Read, create, and conditionally replace iOS beta soak receipt objects only" \
  --permissions=storage.objects.get,storage.objects.create,storage.objects.delete \
  --stage=GA

gcloud storage buckets add-iam-policy-binding gs://based-hardware-omi-ios-beta-soak-receipts-prod \
  --member=serviceAccount:omi-ios-soak-receipts@based-hardware.iam.gserviceaccount.com \
  --role=projects/based-hardware/roles/mobileIosBetaSoakReceiptRW \
  --condition="expression=resource.type == 'storage.googleapis.com/Object' && resource.name.startsWith('projects/_/buckets/based-hardware-omi-ios-beta-soak-receipts-prod/objects/ios-beta-soak/'),title=ios-beta-soak-receipts,description=Restrict access to receipt objects"
```

Revoke the binding with the same principal, role, and condition; remove the custom role only after the binding is gone:

```sh
gcloud storage buckets remove-iam-policy-binding gs://based-hardware-omi-ios-beta-soak-receipts-prod \
  --member=serviceAccount:omi-ios-soak-receipts@based-hardware.iam.gserviceaccount.com \
  --role=projects/based-hardware/roles/mobileIosBetaSoakReceiptRW \
  --condition="expression=resource.type == 'storage.googleapis.com/Object' && resource.name.startsWith('projects/_/buckets/based-hardware-omi-ios-beta-soak-receipts-prod/objects/ios-beta-soak/'),title=ios-beta-soak-receipts,description=Restrict access to receipt objects"

gcloud iam roles delete mobileIosBetaSoakReceiptRW --project=based-hardware
```

## Verification required before enabling

1. Review the effective project, folder, organization, and bucket IAM policies for the dedicated service account. The proposed role alone has no list permission and matches only `storage.googleapis.com/Object` names under this bucket's `ios-beta-soak/` prefix; verify there is no other binding that broadens access.
2. Verify that `storage.objects.get`, `create`, and `delete` are granted for an exact receipt object; `storage.objects.list`, bucket metadata, an object outside the prefix, and an object in another bucket are denied. Record the policy/effective-permissions output with secrets redacted. Do not claim this live proof until the grant is approved and installed.
3. Exercise create (`ifGenerationMatch=0`), timestamp replacement (observed generation), and tombstone replacement (observed generation) in a dedicated non-production receipt bucket before any production dry-run. Confirm stale generations fail with HTTP 412 and denied access fails closed.
4. Keep production dry-runs and Hermes retirement gated on David's approval, the IAM policy evidence above, and successful conditional replacement coverage.

Local offline tests cover missing bucket configuration, refusal to reuse the shared Play credential, and HTTP 403 on both first receipt creation and tombstone replacement. They do not provision or exercise live Cloud Storage.
