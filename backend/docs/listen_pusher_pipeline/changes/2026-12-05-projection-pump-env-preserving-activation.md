# 2026-12-05: env-preserving activation path for `backend-projection-pump`

Tracking: SCA-6964 (activation prep for SCA-3318). Source decision:
[SCA-6455 comment `01a244d1`](https://multica.ai/issues/SCA-6455#comment-01a244d1-272c-7b37-9eac-d9e374e4c07a);
M1 assessment `01a244a6`. This change adds preparation only. It does not dispatch a deploy, move
traffic, or change the dark pump.

## Why

The pump's full-manifest deploy path rewrites every key in the rendered manifest. The serving dark
pump runs an older SHA, so a full render would apply 61 unrelated env changes to it. The activation
decision carries exactly two payload values — `BATCH_PIPELINE_PROJECTION_PUMP_ENABLED` and the
#27192 `AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT` — and requires a rendered diff against the serving
dark successor showing nothing else. The existing path also omits no secrets and no
`--remove-env-vars`, which the activation must not apply.

## What changed

- **`gcp_backend.yml`.** `pump_release_disposition` keeps its four fields for the full-manifest
  path. Ten fields append the env-preserving activation binding:
  `cache-only <true|false> <guard-id> <revision-pattern> <admitted-sha> <image@sha256:digest>`.
  The boundary rejects any other field count, a non-`cache-only` scope, a non-boolean enable value,
  a guard for another source or image, and a revision pattern that is not the canonical
  `^backend-projection-pump-<sha7>-[0-9]+-[0-9]+$`. The workflow is already at GitHub's
  25-input `workflow_dispatch` cap, so the binding rides the disposition instead of new inputs.
- **`.github/actions/deploy-projection-pump`.**
  - A new `pump-env` prepare step emits the deploy inputs. The default (0 or 4 disposition fields)
    echoes the rendered manifest env, secrets, removals and identity flags exactly as before.
    The cache-only branch (10 fields) runs the patch verifier and emits only the two payload keys
    plus `OMI_BACKEND_RELEASE_SHA`; secrets, `--remove-env-vars` and `--remove-secrets` are omitted.
  - The Cloud Run deploy sets `env_vars_update_strategy: merge` explicitly and consumes the prepare
    step's outputs.
  - The GMP sidecar and shape readbacks consume the prepared env state: live serving env plus the
    two payload keys. The full-manifest live validator is the manifest path's gate; cache-only's
    equivalent is the patch verifier, and the drift report stays as the visible divergence.
  - A post-deploy `verify_projection_pump_env_patch.py verify` compares the deployed candidate to
    the prepared state key by key, including secret refs by name and version, and requires the
    candidate name to satisfy the guard predicate.
  - A promotion step re-reads the guard's authoritative record from the service, re-verifies its
    armed state and window, requires the record digest the receipt bound, and requires the
    promoted revision to satisfy the predicate.
  - The traffic shift refuses without an env-patch receipt that binds the admitted SHA, the armed
    guard record and a guard predicate that matches the revision being promoted.
- **`backend/scripts/verify_projection_pump_guard.py`.** New: reads the
  `release.scalingforever.com/pump-guard` annotation from a live service document and verifies the
  guard's armed state, service, source, digest, canonical predicate and bounded window; a missing,
  tripped, expired or mismatched record fails closed. The env-patch receipt carries the record's
  SHA-256 so promotion can require the same record.
- **`backend/scripts/verify_projection_pump_env_patch.py`.** New prepare/verify pair.
  - `prepare` reads the live serving revision and the live service template, refuses when they
    differ (the deploy would not merge the serving env), refuses drift in the serving role, ledger
    identity or serving flag, refuses a manifest cache percent other than the admitted #27192
    value, and writes the prepared state plus a hash-bound receipt. The source stamp is reported
    separately under the existing pinned-SHA provenance contract.
  - `verify` re-derives the receipt hash, checks the guard predicate against the candidate revision
    name, and compares the candidate env to the prepared state key by key.
- **`verify_projection_pump_inverse.py`.** The inverse disposition parser accepts the extended
  ten-field form and still proves the same first four fields.
- **Runtime-env workflow validation.** The static cross-check resolves the prepare step's outputs to
  the manifest branch so the default contract is still validated.

## Guard binding: why a predicate

The final revision is `<service>-<sha7>-<run-id>-<attempt>`, and neither the run id nor the attempt
exists before dispatch. An exact-name guard rebind before dispatch is therefore impossible. The
reviewed design binds the guard by predicate instead:

1. Release arms the guard with the canonical pattern, the admitted source and the resolved image,
   and records that arming on the target service itself. The deploy creates a `-base` intermediate
   revision first; the trailing digits in the pattern intentionally exclude it, so the guard binds
   the final sidecar revision.
2. The dispatch carries that binding in the disposition. The boundary and the prepare step both
   reject a binding for another source, image or pattern.
3. The deploy's traffic shift refuses unless the env-patch receipt matches the promoted revision
   and the guard predicate.

A dispatch-supplied guard ID is not evidence that a guard exists. The authoritative record is the
`release.scalingforever.com/pump-guard` annotation on `backend-projection-pump`, a JSON object
written when the guard is armed:

```json
{"schema": 1, "service": "backend-projection-pump", "guard_id": "cx1.pump-guard2v",
 "state": "armed", "source": "<admitted 40-hex SHA>",
 "image": "gcr.io/based-hardware/backend@sha256:<64-hex>",
 "revision_pattern": "^backend-projection-pump-<sha7>-[0-9]+-[0-9]+$",
 "armed_at": "<RFC3339 Z>", "expires_at": "<RFC3339 Z>"}
```

The arming procedure writes the record in the same step that starts the guard, with a bounded
window (at most 24 hours); a trip or a disarm updates `state` (or removes the annotation):

```bash
gcloud run services update backend-projection-pump --project=based-hardware --region=us-central1 \
  --update-annotations "release.scalingforever.com/pump-guard=$(jq -c . guard-record.json)"
```

- **Before any revision exists.** `prepare` reads the live service it already needs, requires the
  record to be present and `armed`, bound to this service, source, image and predicate, and inside
  its window, and stores the record's SHA-256 in the env-patch receipt. A missing, tripped,
  expired or mismatched record fails the deploy before the candidate revision is created.
- **Before promotion.** The promotion step re-reads the annotation and requires the same record
  digest the receipt bound, so a guard that tripped, expired or was replaced during the deploy
  stops the traffic shift. A guard record without that consumer would be documentation.
- **Fail closed on drift.** The annotation is not part of the dispatch input, so a caller cannot
  satisfy the check by naming an ID. `verify_projection_pump_guard.py` re-derives the canonical
  predicate from the source and rejects any other window, state or binding.

## Rollback

- Re-dispatch with the same ten-field disposition and `cache-only false`: only
  `BATCH_PIPELINE_PROJECTION_PUMP_ENABLED` returns to `false`; the serving env is preserved.
- The full-manifest path (four fields) is unchanged.
- The named traffic inverse is still verified and retained by name; this change adds no deletion.
