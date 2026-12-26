# Mobile release process

This is the repository-side contract for shipping the Flutter mobile app. It
describes admission and evidence; it does not grant store credentials or
replace the Codemagic/App Store Connect/Google Play owner runbooks.

## Linear mobile release conveyor (SCA-6956)

Changes touching recording, sync, deletion or payments must ship behind a server-side off-switch.
Dart-only fixes to existing behavior can also ship over the air; see
[Signed Shorebird fixes](#signed-shorebird-fixes).

GitHub Actions coordinates mobile releases with `omi-control-01` (Release
Owner) as the read-only backstop. Codemagic builds the binaries. The train and
rollout watch can run directly on GitHub Actions or dispatch to Codemagic.

1. **Internal builds** (`mobile_internal_build.yml`): batched on `main` when
   `app/**` changes -> TestFlight Internal (iOS) and Google Play `internal`
   (Android, self-healing `changesNotSentForReview`).
   Scheduled builds ignore changes confined to `app/AGENTS.md` and the
   post-build checks in `app/scripts/` (`mobile_daily_train.py`,
   `mobile_release_health.py` and `mobile_release_health_test.py`).
   A scheduled batch defers a platform with an equivalent Codemagic build
   queued or building for less than two hours. The main source pin must be
   an ancestor with unchanged `app/`, `codemagic.yaml` and `.github/scripts/`.
   Only distribution evidence advances the baseline. A failed build can
   retry on the next batch. Manual runs remain independent.
   Both iOS publishers run `python3 scripts/verify_ios_system_imports.py build/ios/ipa/*.ipa`
   from `app/` before collecting verified exports in `build/ios/testflight/`.
   If a strong system import is unknown, check its iOS availability before updating
   the inventory. Use weak linking and runtime availability checks for newer APIs.
   During an upload key change, set the repository variable
   `ANDROID_INTERNAL_BUILD_PAUSED=true` to omit Android from scheduled, push
   and manual dispatches through this workflow. iOS and production continue.
   For signer verification, dispatch only Codemagic `android-internal-auto`
   with the usual source pin and `OMI_ANDROID_BUILD_ONLY=true`. It retains
   the AAB without uploading or issuing a distribution receipt. Verify its
   public certificate fingerprint before restoring the previous variable state.
   For the key stored in GitHub, set `ANDROID_INTERNAL_BUILD_DIRECT_GHA=true` and
   dispatch `android_internal_build.yml` with `build_only=true`. It keeps no AAB,
   the fingerprint is in the run summary. While paused it refuses any other run.
   Every run stops before Play unless the AAB carries the certificate in
   `PLAY_UPLOAD_CERT_SHA1`; update that value with the upload key. This route
   makes no Shorebird release, so do not ship its builds to production while
   `OMI_SHOREBIRD_ANDROID=true`.
2. **iOS review and release** (`mobile_daily_train.yml`, mode `ios-cycle`).
   At :17 and :47 UTC the train checks for the newest processed build and
   submits it for `MANUAL` release on the first eligible run. It promotes the
   exact review build to TestFlight Everyone and retries it even when a newer
   upload arrives. The 14:00 UTC public beta pass also runs independently.
   Apple review overlaps soak. The approved binary must pass admission before
   the train attaches a phase and requests release. An unfinished phase blocks
   normal submissions. A paused phase needs an operator.
3. **The regular train** checks both stores at 01:30, 07:30, 13:30 and 19:30 UTC.
   Android begins at 10% exposure. Active rollouts retain their observation
   windows. The iOS cycle and TestFlight soak still apply.
4. **Rollout watch** checks every two hours. Both Codemagic dispatchers wait
   up to 120 minutes including queue time and propagate terminal failures.

Repository variables apply to both Actions and Codemagic. Set
`IOS_SUBMIT_IMMEDIATELY=false` to disable the extra cycles and require soak
before review on the regular train. `IOS_PHASED_JUMP_HOURS` defaults to 6
(previously 12). `ANDROID_THIN_LIMIT_HOURS` bounds only the wait for unreadable capture
metrics on both platforms and defaults to 12 hours per published stage.
Use positive whole hours. Removing overrides restores the defaults.

To hold one approved iOS build before rollout, set repository variable
`IOS_PENDING_RELEASE_HOLD` to its exact `X.Y.Z/build` (for example `1.0.621/1926`)
before the run queues. Confirm `ios=hold (operator hold on approved X.Y.Z/build)`
in the train summary once admission passes. Only a matching approved build
stops before phase attachment and release. Android, TestFlight, App Review
and active rollouts keep their usual checks. Delete the variable to restore
normal admission on the next run. It is unset by default.

An iOS build goes to App Review only when repository variable `IOS_SUBMIT_ALLOWED_BUILD`
names exactly that `X.Y.Z/build`:

```bash
gh variable set IOS_SUBMIT_ALLOWED_BUILD --repo BasedHardware/omi --body '1.0.622/1942'
gh variable delete IOS_SUBMIT_ALLOWED_BUILD --repo BasedHardware/omi
```

Set it only on a written yes from Nik or the chief of staff that names the version and build.
Delete it as soon as the build is `WAITING_FOR_REVIEW`, and always before you cancel a build.
The train holds a build that is attached to a cancelled or rejected version, even if the variable
names it: it was cancelled or rejected, or its first submission onto that version stopped halfway.
Submit it in App Store Connect, or dispatch `train` with `platform=ios`, the exact `pin_ios` and
`ios_replacement_reason`. That run writes all What's New texts again and submits. If the version is
already `READY_FOR_REVIEW`, only App Store Connect can finish it.

Unset or naming another build, the train submits nothing, ends green and reports
`ios=hold (IOS_SUBMIT_ALLOWED_BUILD ...; nothing submitted)`. This covers scheduled, pinned,
urgent and `ios-cycle` runs. It lifts no other check. TestFlight, the release of an approved
version, active rollouts, pauses and halts never read it. A run reads the value when it
starts, so cancel running and queued trains after changing it. If a newer build replaces the
named one as the candidate, an unpinned run holds and a pinned run fails. GitHub variables do
not reach a Codemagic lane started by hand: pass `IOS_SUBMIT_ALLOWED_BUILD` in that request.
Without it `mobile-store-promote` fails before any store call. App Store Connect does not check it.

`ANDROID_SUBMIT_ALLOWED_BUILD` does the same for a new Google Play production version, in the
train, in `mobile-store-promote` and in `BRAKE_ACTION=stage`. A rollout already in flight keeps
advancing, and halt and resume work without it. The same yes is needed. Delete it as soon as the
staged release is written, and always before you discard that release in Play Console, because
the train could start it again. A halt never waits for this.
Play Console does not check it.

To submit one iOS version while the previous one is still in its phased rollout,
set `IOS_SUBMIT_DURING_PHASE` to the live version, its build and the candidate
version, for example `1.0.621/1926>1.0.622`. Then dispatch `train` with
`platform=ios` and `pin_ios=X.Y.Z/build` of the candidate, first with
`dry_run=true`. The value lifts only the age hold (`IOS_PHASED_JUMP_HOURS`), only for that
pair and only in a run with that pin, so scheduled runs never use it. It needs
`IOS_SUBMIT_IMMEDIATELY=false`, which keeps the 20 hours in TestFlight. With any other
value, or none, it is ignored and the summary says so. A paused or
unreadable rollout, unreadable or bad live health, a hidden paywall, unverified sampling
and the beta soak still stop the run. The live rollout is left alone and the new
version is submitted for `MANUAL` release. A malformed value is logged and ignored.
Delete it once the candidate is `WAITING_FOR_REVIEW`:

```bash
gh variable delete IOS_SUBMIT_DURING_PHASE --repo BasedHardware/omi
```

An approved candidate waits while the live rollout is younger than
`IOS_PHASED_JUMP_HOURS`. When the rollout completes, at that age or by hand, the next
train releases the candidate. To keep that decision with the operator, set
`IOS_PENDING_RELEASE_HOLD` to the candidate's `X.Y.Z/build` before it is approved.
The hold takes one build, so first make sure that it no longer protects another one.

### Urgent iOS fix and optional must-have notice

For a declared production incident or customer blocker (ruling: R-20261211-01),
dispatch `train` with `platform=ios`, `pin_ios=X.Y.Z/build` and `ios_urgent`
set to `production-incident` or `customer-blocking`. Urgent submissions still use `MANUAL`. The
approved build needs normal soak, health, phase and paywall admission.
On a paywall hold, Release checks the exact ASC version/build against
`omi-uc1` before release and again at first live observation. Clear only a
confirmed matching stale hide and verify again.
Request expedited review at https://developer.apple.com/contact/app-store/?topic=expedite
after submission. Never withdraw another submission.

Only once a must-have fix is available to everyone, publish one active
`announcement` per affected platform. Use `targeting.trigger=immediate`,
`targeting.platforms=["ios"]` or `["android"]`, and inclusive
`targeting.app_version_max` equal to the last affected marketing version.
Set `display.dismissible=true`, `display.show_once=true` and an expiry.
Use title “Update available”, describe the fix, and set the Update CTA action
to `url:https://apps.apple.com/app/id6502156163` or
`url:https://play.google.com/store/apps/details?id=com.friend.ios`.
Verify with `targeting.test_uids` before broadening. Deactivate to withdraw.
This targets versions, so it cannot distinguish rebuilds of the same version.
Leave routine updates on their existing quiet surfaces.

For iOS production admission, the exact App Store Connect build must currently
belong to the external `Everyone` group and be installable (`IN_BETA_TESTING`).
All candidates, including pinned and already-approved builds, need at least
20 hours since the later of ASC's build `uploadedDate` and the linked Beta App
Review `submittedDate`. Builds with no review submission use `uploadedDate`,
and so does a build whose review record is `APPROVED` with a null
`submittedDate`: Apple carries the approval over to later builds of a version
it already approved and submits nothing for them.
Missing or malformed required timestamps, a future timestamp, or an unreadable
relationship holds production. The timestamp measures the age of the upload
or review submission. ASC's current group membership and installability
readback does not date when testers first gained access. Both training and
beta promotion use ASC directly, with no Cloud Storage configuration.

The train reads back the exact build's PostHog exemption on all three functions
before production admission. Missing credentials, a failed sync, or partial
readback holds the release. Thin-sample admission requires verified sampling and
the other admission gates to pass.

### Direct GitHub Actions execution

Set these secrets in the GitHub `release` environment before enabling the route.

| Secret | What the train uses it for |
| --- | --- |
| `APP_STORE_CONNECT_ISSUER_ID` | ASC integration issuer ID |
| `APP_STORE_CONNECT_KEY_ID` | ASC integration key ID |
| `APP_STORE_CONNECT_PRIVATE_KEY` | ASC integration private key, as multiline `.p8` PEM |
| `GCLOUD_SERVICE_ACCOUNT_CREDENTIALS` | Service account JSON for Android Publisher and Play Vitals. Android also requires BigQuery job creation and read access to the Android and iOS Firebase export tables. |
| `POSTHOG_PERSONAL_API_KEY` | Release-health queries and updates to the three release sampling functions |
| `APP_REVIEW_CONFIG_SUBMISSION_TOKEN` (optional) | Authenticates store-submission receipts sent by the daily production train |

Set `CRASHLYTICS_BQ_PROJECT=based-hardware` for the iOS realtime Firebase exports.
Optionally set `APP_REVIEW_CONFIG_ENDPOINT` for the receipt destination on
`https://api.omi.me`. An unset endpoint uses the app-review hook's default.
The receipt sender rejects redirects. Set `TRAIN_ANDROID_AUTO_SUBMIT`
to `false` to restore Play held mode on the direct route.

The repository variable `MOBILE_CONTROL_PLANE_DIRECT_GHA` selects the runner on main.

| Value | GitHub Actions | Codemagic |
| --- | --- | --- |
| `ios-cycle` | Scheduled iOS polls and manual `mode=ios-cycle` | Regular train, beta promotion and rollout watch |
| `true` | All train and rollout jobs | None |
| Unset or other | None | All train and rollout jobs |

The iOS cycle uses ASC and PostHog and does not need a Play service account
when the optional iOS BigQuery check is unset. Preserve the submission
receipt token when moving an installation that uses it. Codemagic dispatch
uses `CODEMAGIC_API_TOKEN` in the `release` environment.

Let in-flight release jobs finish before switching, including the Codemagic
builds they started. Both workflows share the `mobile-release-writer` job
lock. After switching, the Release Owner verifies the affected routes on
`main` using dry runs and checks the first scheduled runs. For `true`, dry-run
the production train and rollout watch. For `ios-cycle`, dry-run
`mode=ios-cycle` and confirm that only `run-direct` ran before the next poll.
Clear the repository variable to return to Codemagic. Both routes run the
same store gates. Direct jobs show the Python exit status and a bounded log
tail in the GitHub Actions run summary.

Retire the Hermes mobile release cron after live GitHub Actions, Codemagic, and
`omi-control-01` coverage has been verified for the replacement release paths.

## Release identity

Production mobile tags must use:

```text
v<major>.<minor>.<patch>+<positive-build>-ios-cm
v<major>.<minor>.<patch>+<positive-build>-android-cm
v<major>.<minor>.<patch>+<positive-build>-mobile-cm
```

`-ios-cm` may enter the iOS workflow, `-android-cm` may enter Android, and the
historical `-mobile-cm` form remains valid for either platform. The workflow
validates the tag, checked-out commit, and tag-resolved commit before invoking
Flutter. A malformed tag, platform mismatch, or source mismatch stops the
build.

The Android tag's build is the build number: `android-prod-internal` checks it
against the Play floor (every track plus every uploaded bundle) and fails,
naming the next valid code, when Play already used it. Cut a fresh
`v<version>+<next>-android-cm` tag then; build provenance still requires the
build to equal the tag build.

With the platform's Shorebird switch on, a store tag must be platform-specific
(`-mobile-cm` is refused), an iOS tag must carry an even build and an Android
tag an odd one (`FC-mobile-shared-ota-release-identity`). The automatic lanes
also read `shorebird releases list` and allocate above every registered
Shorebird release, because `shorebird release` registers `version+build`
before the store upload and a failed upload would otherwise reuse it.

## Admission evidence

The release source must have both of these successful checks on the exact SHA:

1. the first-attempt `Release Eligibility` push run on `main`;
2. the first-attempt `Mobile Release Eligibility` aggregate from `Mobile App Checks`,
   from a canonical `main` push, a `workflow_dispatch` on `main`, or a
   `merge_group` run whose ref is `gh-readonly-queue/main/...` and whose head
   repository is `BasedHardware/omi`.

The aggregate deliberately treats conditionally inapplicable mobile jobs as
`skipped`, while failures, cancellations, pending results, wrong repositories,
wrong workflows, reruns, and wrong SHAs fail admission. The offline contract
and fixture tests live in `.github/scripts/verify_mobile_release_admission.py`.
The source SHA must also be an ancestor of current `main`. The merge-group run
must be the first successful attempt on the exact source SHA; a later push of
that same queued commit is not required. Android tags additionally require a
successful exact-SHA **Android Emulator Acceptance** job. For the dedicated
**Android Emulator Acceptance (merge group)** job, admission also requires
successful execution of **Exercise actual native lifecycle and packaged startup**.
A green scope check with the emulator skipped cannot admit a build. Manual re-minting on
current `main` keeps the app-path coverage used for push admission; it cannot
retroactively prove an older commit.

### Testing isolated Dart fixes

When native changes have landed since a store build, use the actual source
pin from that build and the first-parent merge SHA for each reviewed fix.
`main` must contain the source pin. It can sit on a release branch that `main`
has merged. A fix is refused when the source pin already contains it. A fix
that reached `main` before the release branch did, and is not in that branch, counts.
From the repository root, fetch main and run
`python3 .github/scripts/prepare_mobile_patch.py BASE FIX [FIX ...]`
with full SHAs. Include every still-needed fix in merge order. This produces
a tree ID without touching the checkout or index. Mixed changes, code outside
Dart, and conflicts require a different candidate or a store build.

Add `--create-branch` to create a new local `release/ota-*` branch for QA.
Check its tree against the printed ID. Run the affected tests and device
journeys on that exact candidate using the base dependency lockfile.
Record the base, ordered fixes, tree and candidate commit with the results.
The command never uploads or publishes anything. Admission evidence for a
different commit cannot authorize this candidate. The store and production
store workflows still require the exact `main` source proofs above.

The candidate also carries current `main`'s copy of the patch workflow and
admission tooling (`RELEASE_TOOLING` in that script), because Codemagic runs the
candidate's own `codemagic.yaml`. None of those files reaches the app binary.
To ship that candidate as a production patch, push the `release/ota-*` branch
to `BasedHardware/omi` and start **Mobile App Checks** on it once (reruns do
not count), one candidate at a time:
`python3 .github/scripts/prepare_mobile_patch.py --dispatch BRANCH --wait-minutes 240`.
The command waits until no other `release/ota-*` run is queued or running and
never cancels one. Without `--wait-minutes` it refuses at once. A rehearsal
starts eight jobs at once and takes about 55 minutes, and four together delayed
the merge queue (SCA-9202). `gh workflow run` and the Actions page skip this check,
so do not use them for candidates. The patch workflows read the
store source from the tag's `Omi OTA base` line and pass it to admission as
`--patch-base`. A source on `main` keeps the main proofs. A source off `main`
needs the base to be an ancestor of both current `main` and the source, plus
first-attempt `workflow_dispatch` **Mobile Release Eligibility** (and, for
Android, **Android Emulator Acceptance**) on that `release/ota-*` branch at
the exact SHA. Forks, other branches and reruns fail closed.

## Store and distribution behavior

Automatic internal builds fail closed when an App Store Connect or Google Play
version lookup fails or returns malformed data. A successful empty response is
still allowed to seed from `pubspec.yaml`; a command failure is never turned
into build zero.

The automatic Android builder reads the Play production track. If the
version selected from Apple is at or below the highest completed, in-progress
or halted release, the builder increments that Play version's patch number.
The operator brake requires a strictly newer version to replace a halted
release. Drafts do not set this floor. The train still stops on a halt or
draft, and only an operator can stage a replacement. An unreadable production
track or unrecognized version stops allocation.

The Android build number also clears version codes Play has already burned off
every track: the lane reads the highest build number across all tracks plus the
highest uploaded bundle version code (`google-play bundles list`, parsed by
`mobile_store_version.py` as the `play_bundles` source; a successful listing is
a JSON array, so blank or `null` output fails closed). The resolve step first
ensures the build image's `codemagic-cli-tools` provides `bundles list`
(added in 0.57.0), upgrading in place only when the subcommand is missing so a
newer image CLI is never downgraded. A rejected release
leaves its uploaded bundle on no track — invisible to track-only lookups — but
Play version codes are global and immutable, so reusing one fails the upload as
a duplicate (2026-10-27/28: build 1527 was picked twice this way after a policy
rejection orphaned its bundle; both reads fail closed like every other source).

When the platform's Shorebird switch is enabled, automatic builds round the
resolved number up to the next matching parity (even iOS, odd Android).
Both platforms use one Shorebird app, which requires the same Flutter revision
for every artifact of a version and build. The stores can otherwise allocate
identical numbers while the engines differ. Keep explicit store tags distinct
across platforms and target the original binary number for patches.

The internal dispatcher advances an iOS or Android baseline only after explicit
platform-matched distribution evidence. Upload/build completion alone is not a
distribution receipt. The current destination policy remains TestFlight
internal for iOS and Play internal with alpha promotion for Android.
For a pinned main build, the dispatcher uses the verified checkout SHA.
The clone can include later changes that still need a build. Keep the
`app/**` push filter and scheduled comparison in GitHub. A Codemagic
`when.changeset` filter can skip the whole batch before the source checkout
script runs if the latest commit only changed the backend.

Play held changes (2026-10-26 → 10-27, 2026-10-28 → 11-21, again since
2026-11-21 16:53Z): Play's requirement for the `changesNotSentForReview`
commit parameter has flipped five times, sometimes within hours, and each
static setting broke publishing as soon as Play disagreed with it:

- 2026-10-26: Play rejected this app's automated `edits.commit` ("Changes
  cannot be sent for review automatically. Please set the query parameter
  changesNotSentForReview to true."), so every Play-side commit held its
  changes for manual review submission — Codemagic publishing via
  `changes_not_sent_for_review: true` in `codemagic.yaml`, and our own
  scripts via the `changesNotSentForReview` commit parameter
  (`mobile_store_promote.py`; the flag is the
  `CHANGES_NOT_SENT_FOR_REVIEW` constant there, read by the train below).
- 2026-10-27: Play reverted — it auto-sends changes for review again and
  rejects any commit that sets the parameter ("The query parameter
  changesNotSentForReview must not be set."), which failed every
  `android-internal-auto` Codemagic build at the Publishing step
  (6ae027d351896e4d7456241e, 6adff5257fc36211fd770f24,
  6adfc38e82d3cae8a7ae890b).
- 2026-10-28: Play refused automated review submission again after build
  1504; held mode went back on.
- 2026-11-20/21: Play auto-sends for review again ("Changes are sent for
  review automatically. The query parameter changesNotSentForReview must not
  be set."); every `android-internal-auto` build of 1.0.596/1606 uploaded and
  then failed at Publishing (6b0160b66230fe1ed3aee673 09:28Z, the 12:34Z
  run 6b018bd61cebd0bd62b80442, 6b018d6dd4b9891201ed4caa 13:08Z).
  Internal publishing was unheld (#25951, merged 14:08Z); builds published
  at 14:36Z and 15:26Z.
- 2026-11-21 16:53Z: held again ("Changes cannot be sent for review
  automatically. Please set the query parameter changesNotSentForReview to
  true."), likely because the auto-sent internal commit was still in review.
  Eight builds of 1.0.597/1608 failed at Publishing through 2026-11-22
  09:28Z (6b01c6eb2919cabd609e2e0c … 6b02b23e35cf59911275b756). Each reused
  code 1608 with no "already used" error: Play does not commit a rejected
  edit, so a failed attempt leaves nothing behind.

### Android CPU compatibility

After signing and before Play, the automatic and tagged Codemagic builds,
the GitHub builder and the re-sign job run
`python3 app/scripts/check_arm64_bundle.py path/to/signed.aab`. This also runs
for verification-only builds. Both internal builders use the checker and
profiles from the cloned main tip even if the app pin predates the check.
Use JDK 21 and Android NDK 28.2.13676358 under
`ANDROID_HOME`. Keep the AAB digest and the per-library results with the release.

The Armv8-A decoder checks executable sections in every packaged ARM64 shared
object, including ELF assets with other names. The check rejects unmapped
code between sections and inspects system instructions that the decoder
can print without knowing whether the CPU supports them. CPU ID reads and
SME mode changes require review. The 1877 Whisper library fails on an inline LSE atomic, including
the instruction at 0xbd924. The NDK outlined helpers must branch around LSE
when the feature byte is zero and fall back to exclusive loads.
Other optimized kernels can dispatch through tables far from the instruction.
For these, `app/scripts/arm64_dispatch.json` pins the whole library and the
ordered (address, word) pairs. Each builder variant needs its own matching
profile, including stock Flutter and Shorebird engines. A difference in
build paths can change the Whisper binary. Static decoding alone cannot
prove runtime dispatch in stripped third-party code.

A new library hash with a complete baseline-only scan produces a warning.
A failed signature or incomplete scan stops publication. An unguarded LSE
atomic requires a rebuild for Armv8-A with outlined atomics. For optional
instructions with unverified dispatch, the Android release team must check
the feature test and fallback for every site in the matching source and
binary and replay the affected path on baseline hardware. Submit that
evidence, the binary SHA-256 and the site map in
`app/scripts/arm64_dispatch.json` for independent review. Never refresh
hashes solely to turn a failed check green.

Before each 10% rollout, use the same Play bundle on a physical Galaxy A05s
without HWCAP_ATOMICS in Test Lab. Require an installed ARM64 Whisper SHA-256
matching the bundle and the expected words from synthetic audio. Keep test
accounts isolated. A launch alone or an unavailable device is inconclusive.

### Play upload receipts

Internal publishing self-heals since 2026-11-22. `android-internal-auto` has
no built-in `google_play` block; its last script step, "Publish to Google
Play internal (self-healing review mode)", runs
`app/scripts/play_internal_publish.py`. That script runs
`google-play bundles publish` without `--changes-not-sent-for-review`, retries
once with it only when Play's output says to "set the query parameter
changesNotSentForReview to true", and fails on anything else. It records the
mode Play accepted as the artifact `play-internal-publish-<normal|held>.json`
(and the log line `PLAY_INTERNAL_PUBLISH_MODE=`). `mobile_distribution.py`
counts the build as distributed only when that step succeeded and exactly one
mode artifact exists, and attaches the mode as `play_review_mode`. When
Codemagic bundles the receipt, the dispatcher checks the ZIP entry, schema,
internal track and matching mode before advancing the baseline. When the
newest distributed build is `held`, the dispatcher prints the reminder below.
A normal-mode build reaches internal testers at once. A held one is committed
but not installable until Send for review is pressed.

When Codemagic signs with a key that Play does not accept, dispatch
`android_resign_upload.yml` from `main` with the Codemagic build id and the
sha256 of its AAB. Every run waits for a `prod` reviewer. It replaces only the
signature with the upload key from the `release` environment, compares every
other file, and stops unless the certificate equals `PLAY_UPLOAD_CERT_SHA1`. The
fingerprint is in the run summary and the AAB is not kept. The bundle stays the
same Shorebird release.
By default nothing is uploaded. `upload=true` publishes to the internal track
only and is refused while `ANDROID_INTERNAL_BUILD_PAUSED=true`. The Codemagic
build must be `finished`, so start it with `OMI_ANDROID_BUILD_ONLY=true`.
Update `PLAY_UPLOAD_CERT_SHA1` together with the upload key.
An upload here leaves no distribution receipt, so the dispatcher still sees the
source as unbuilt: while Codemagic holds the old key, set the pause again right
after the upload. The daily train can promote the uploaded build like any other
internal build.

Manual promotion retains the held setting introduced on 2026-11-21. The brake always
commits immediately and fails without committing when Play requires manual review.
The daily train uses the guarded automatic path described below. Its only
held fallbacks are for a fresh 10% submission and an automatic halt, each after
Play explicitly rejects automatic review submission. Exposure increases always
use a single guarded commit.

For manual promotion,
`mobile_store_promote.py`'s
`CHANGES_NOT_SENT_FOR_REVIEW` is `True` (every commit carries
`changesNotSentForReview=true`) and the `android-prod-internal` upload passes
`--changes-not-sent-for-review`. `test_play_held_changes_flags_agree` pins
those two together and pins `android-internal-auto` to the self-healing step.
While a mode is held, the consequences below apply:

- Distribution evidence: a held internal publish only proves the edit
  committed — testers cannot install a held change. The internal
  dispatcher's Android baseline still advances on it (deliberately: a held
  publish is not a failed publish, and rebuilding the same source would not
  unhold it — it would drift back to a build per scheduled run); while the
  newest distributed build's `play_review_mode` is `held`, every scheduled
  dispatcher run also prints an `android_distribution=held-changes-mode`
  line so a held distribution cannot stall silently. The press
  itself is operator
  evidence: the release gate treats Android internal distribution as done
  only after it.
- The press submits every pending change together, not just ours: check
  Publishing overview for unrelated pending changes (listing edits, store
  listings, other apps' automated edits) before pressing, exactly as the
  brake's operator prerequisites require for its own commits.
- With `TRAIN_ANDROID_AUTO_SUBMIT=false`, the daily train reverts to held mode
  and parks the Android exposure ladder: a held hop
  is invisible to the API, so hopping blind could stack 10% -> 50% -> 100%
  as held changes and one press would then release full exposure with no
  observation windows. The train still stages a new candidate (the press
  plus review gate its first exposure step); exposure then advances in
  Play Console. One parked shape got an escape (2026-10-29): when the staged
  release is itself a train-written held commit and the gate's pin names a
  strictly newer build (higher version AND higher version code), the train
  supersedes it — one held commit whose PUT carries the completed base
  release unchanged (Play's `tracks.update` replaces the whole releases list)
  plus exactly one `inProgress` release with the pinned candidate at the SAME
  userFraction (exposure never rises, a fresh gate receipt is stamped) and the
  operator still presses Send for review (summary
  `android=staged-superseded <old> -> <new> @<fraction> (held; send for
  review in Console)`). The Play track edit endpoint cannot distinguish a held-pending
  commit from a live staged rollout — both read `inProgress` at the same
  fraction — so the gate receipt in the release name is the liveness proxy,
  and the limitation is accepted that a supersede may swap a cohort whose
  held fraction already went live, at an unchanged fraction. A staged
  release without a receipt (renamed in Play Console, or older than
  receipts) is never superseded. Everything else keeps parking: no
  candidate, `TRAIN_PIN_ANDROID` unset, candidate not strictly newer, a
  halted rollout, staged rollouts disabled, or an advance-only watch run; a
  set pin that mismatches the store refuses like every other pin check. On
  2026-10-28 this wedge held production on 1.0.578/1522 while the fixed
  1.0.579/1527 sat on internal, and the operator had to rebuild the release
  by hand in Play Console. A hand-built release carries no gate receipt, so
  the train parks on it from then on: building it by hand is only half the
  fix, and the Send for review press must follow in the same sitting
  (2026-10-30 -> 11-01 the hand-built 1.0.579/1527 @1% sat held and unsent,
  and every daily train parked behind it while 1.0.583/1546 waited on
  internal). For a halted (not held) release the operator
  tool is still the path: `BRAKE_ACTION=stage` in
  `app/scripts/mobile_rollout_brake.md`.

To change the legacy manual promotion and tagged lanes when Play changes
mode, set `mobile_store_promote.py`'s `CHANGES_NOT_SENT_FOR_REVIEW`,
set or drop `--changes-not-sent-for-review` in the `android-prod-internal` upload
step of `codemagic.yaml` to match (and regenerate the workflow-contract
fixture digests), and update the tests that pin the mode
(`test_check_release_process_guards.py`, `app/scripts/mobile_store_promote_test.py`,
`app/scripts/mobile_daily_train_test.py`). The guarded daily train, the brake
and `android-internal-auto` choose their review mode separately.

## Release notes

User-facing mobile PRs author one JSON fragment per change under
`app/changelog/unreleased/` (`{"change": "..."}`; `{"kind": "none"}` for
internal-only edits). The `check-mobile-changelog.py` gate enforces this on the
PR diff and, identically, on the post-merge push where no PR metadata exists.
Authoring rules live in `app/changelog/README.md`.

Fragments are aggregated at release time, not continuously:
`python3 .github/scripts/mobile-changelog.py collect --version X.Y.Z` validates
every unreleased fragment, writes `app/changelog/releases/<version>.json`, and
removes the consumed fragments. Collecting the same marketing version again
appends new lines after the ones already collected; nothing rewrites or
compresses the authored text in the durable release file.

Store submission text is derived on demand with
`store-notes --version X.Y.Z --store ios|android` (or the `store_notes()`
function, used by `app/scripts/mobile_store_promote.py`). iOS gets
newline-separated bullets capped at 4000 characters; Android gets a
`; `-joined plain-text summary capped at 500 characters. Fitting the budget
only drops or truncates the derived text — the release file is never touched.
A release collected from only `none` fragments yields exactly
"Bug fixes and improvements".

Manual promotion: the `mobile-store-promote` Codemagic lane runs only on an
explicit trigger, requires `CONFIRM=submit-for-review`, selects an
already-uploaded build, and attaches the derived notes as the store "What's
New" text. Deriving notes never submits anything; a missing or invalid release
file fails the promotion closed. With held-changes mode enabled, an Android
production release is written as `draft` and committed with
`changesNotSentForReview=true`. A successful manual submission and the daily
train both emit an app-review receipt. It records the submission and never hides
subscription screens from store reviewers.

## Daily store train

`.github/workflows/mobile_daily_train.yml` runs on `main` on the schedules
above. Operators can also dispatch it with an optional scope, audited
candidate pins, and `dry_run`.

Normal iOS submissions use `MANUAL`. Android releases start at 10%
and are haltable in Play Console. The release evidence audit always runs first.

The daily train attempts Android automatic review by default. Only an auditable
`TRAIN_PIN_ANDROID=X.Y.Z/build` matching the selected Android candidate can
start a new automated rollout. The commit uses `ERROR_IF_IN_REVIEW` so it
cannot cancel an existing Play review. A fresh 10% edit can fall back to held
mode on Play's explicit held-required error. Approval and exposure are verified
through Play's release lifecycle API outside the edit, matching the release
name, track and full set of version codes. The first published observation of each
new fraction starts its observation window at that fraction. The train checks
for publication briefly after committing a new fraction, so prompt publication
can start the window in the same run. If Play takes longer, the next run
that confirms publication starts the window. Each increase requires that
receipt, a published lifecycle, and the unified release-health check and
time window. A watch that starts within 30 seconds of its next window waits
until the window has fully elapsed.
The train parks operator-owned and legacy staged releases. Set
`TRAIN_ANDROID_AUTO_SUBMIT=false` on the active route to restore held mode.
That variable never disables the brake. A health breach on a parked rollout
still commits an immediate halt. If Play demands a held commit, the train
reports `AUTO_HALT_QUEUED` and the rollout stays live until Send for review is
pressed. On 2026-12-24 a parked train sent the halt of 1927 held, Play refused
it, and the rollout stayed at 10% for 22 more minutes.
A failed Play lifecycle read raises an alert and blocks observation stamps
and increases. The train still checks health and can submit a confirmed halt
at the existing fraction with `ERROR_IF_IN_REVIEW`. A known pending review
stays parked. If Play rejects the halt, check the exact release in Play
Console under Production → Releases → Manage release → Halt rollout.

The train starts a new Google Play production version only seven days after the last
release that reached more than 5% of people, because an update closes the running
app. The seven days count from the first step that took that release past a 5% share.
Raising the share of the version already rolling out, halts, internal uploads and
Shorebird patches are not limited. What counts as reaching more than 5%:

- A share of exactly 5% or less does not count.
- A release halted at 10% counts only if more than 5% of phones ran it (Firebase
  sessions of the last 28 days). The same goes for one that a later release replaced.
- A release put to 100% by hand counts.
- A held release that never went live still counts, because Play does not say that it never did.
- A release started by hand blocks normal versions until its start is recorded.

1877 passed 5% on 2026-12-20 20:35Z (Play log) and 1927 was halted before that, so
1.0.622 may start from 2026-12-27 20:35Z.

Play returns no dates. The train writes the time into the release name when it sees
the release live above 5%. The commit time alone never counts as the start. Rounding
and the time until the train looks make the limit end later, not earlier. If the start
is unknown, or Firebase or Play cannot be read, the train holds and says why:
`android=hold (<version> (<build>): weekly limit: ...)`. To record an unknown start, take
the time from Play Console when the release was live above 5%, not when Send was pressed.
Round it up to the next minute. The train refuses a time in the future or before the commit:

```bash
gh variable set ANDROID_RELEASE_STARTED --repo BasedHardware/omi --body '1.0.622/1950@2026-12-28T10:00Z'
```

Crashes, lost recordings, and sign-in or payment problems can go out earlier with the
release owner's yes. Set `ANDROID_WEEKLY_EXCEPTION` to that exact version and build, one of
the reasons `crash`, `lost-recordings`, `sign-in` or `payment`, and a short text:

```bash
gh variable set ANDROID_WEEKLY_EXCEPTION --repo BasedHardware/omi --body '1.0.630/2010>payment: checkout fails for everyone'
```

Any other value is reported and the train holds. The value lifts only this limit, not
the health gate, and does nothing for another build. Delete it after the release with
`gh variable delete ANDROID_WEEKLY_EXCEPTION --repo BasedHardware/omi`.
`BRAKE_ACTION=stage` ([replacing a halted release](../../app/scripts/mobile_rollout_brake.md))
keeps the same limit. Play Console does not, so check the date before starting a version there.

Apple's native phased release runs from 1% on day 1 to 100% on day 7.
The Android ladder takes about eight hours from first observed publication
when Play publishes promptly, with one step per advancing run. The train advances the already-released
rollouts between train runs via `.github/workflows/mobile_rollout_watch.yml`
every two hours. The train runs with
`TRAIN_ADVANCE_ROLLOUTS=true` or `--advance-rollouts` to manage exposure for
existing releases:

- On iOS, complete only an active phase after six hours. Pause immediately
  for a confirmed crash regression versus the nearest sampled older build.
  A small nonzero sample alone never delays the jump. A failed Crashlytics read holds.
- Android: the staged rollout hops one ladder step
  (`STAGED_ROLLOUT_LADDER`: 10% → 50% → 100%) per
  `ROLLOUT_HOP_MIN_HOURS` (4h) window. An existing train-owned release below
  10% can reach 10% after the same window under the thin-sample admission
  gate. Each later hop normally requires 20 distinct Play Vitals users in
  either window. Play rounds hourly users to tens, so small cohorts may
  stay below 20. If both windows are thin, one step can use 20 non-test
  Firebase installs of that build in 24h with zero fatal crashes or ANRs.
  Both Firebase feeds and the latest non-test session must be at most 2h old.
  Play reads must succeed with no issues or nonzero rates, and capture must
  pass. After 1927, crashes, ANRs and Play issues that a person has decided do
  not block this step. Recheck all evidence at every step after its own observation window.
  Crash or ANR breaches and Play Vitals read errors do not expire. A `halted` rollout always waits for a human.
- Publication observations stamp the time into the Play release name
  (`1.0.554 (gate 2026-10-17-130710) (daily rollout)`).
  Older minute-precision and date-only receipts still parse.
  A retry inside the window reads the receipt and holds position instead of
  hopping twice; receipts live in server-side Play state and survive
  ephemeral build machines. A train-owned release awaiting its first published
  observation is stamped at the current fraction, and waits for the window.
  Operator-owned or legacy staged releases remain parked in automatic mode.

A scoped live dispatch needs one exact `X.Y.Z/build` pin in `pin_ios` or
`pin_android` for each selected platform. The train checks the pin against
the current store candidate before any release write on that platform. It
parks on candidate drift and leaves an iOS approval outside the exact pin for
the operator to resolve. The other selected platform can continue. The
dispatcher passes an internal `skip` guard for an excluded platform. An
older train rejects this pin before reaching store operations and may report
a failed build. Leave `platform` empty for self-gated two-platform dispatch
(runs the unified deterministic health gate in `app/scripts/mobile_release_health.py`
directly). Each iOS production candidate must be installable in `Everyone`
and at least 20 hours past upload or Beta App Review submission, whichever
came later. Explicit `pin_ios` / `pin_android` values remain
supported for operator-pinned runs and fail closed on candidate drift.

Gate receipts: see "Intraday exposure ladder" above. Automatic Android
observation stamps a second-precision receipt into the Play release name so a
retry inside an observation window cannot hop twice. The legacy Android path
continues to use minute-precision receipts.

### Android crashes and ANRs

Builds after 1927 follow one rule for every fatal crash (Java, Flutter or
native) and every ANR, in Play and in Firebase, at every stage and share:

| Evidence | Result |
|---|---|
| One issue on one phone | Pause: the rollout share does not grow |
| A new issue on two or more phones | Halt, even after a decision |
| An old issue (below) on two or more phones | Pause on `<id>-repeated` |
| Two or more phones with different issues, share clearly above the earlier version's | Halt |
| The same without a clear difference | Pause |
| Play rates show more phones than the listed issues | Pause on `play-unlisted-<crash or anr>-<phones>` |
| Missing or failed data, stale Firebase data | Pause, unless the issues already read show a halt |

A share breach needs two affected phones: in one Play row, or in Firebase with fresh
sessions. On a hop, Play also needs 20 users in one day or hour.

An issue is old when one of the last two released versions had it, and its share of
phones has not grown since the newest of them. The share is phones per phone-day of use
in Firebase and per phone-hour in Play, over 28 days. A version counts as released when
it had at least a tenth of the use of the most used earlier version and is not in
`HALTED_BUILDS` in `mobile_release_health.py`: add a build there when you halt it for a
crash. An issue without an id is always new. Crashlytics can give one symptom several ids,
so a new id can still be an old problem: the stack tells.

"Grown" and "clearly above" leave room for small numbers: chance alone must give such a
difference less than 1% of the time. The share of different issues must also pass the
limits: 2.5% for crashes and 1.5% for ANRs, or twice the share of the most used earlier
version when that is more. With no earlier version to compare with, the limits alone
decide. A comparison sees 28 days back, so an accepted old issue can halt a build after
the earlier version's event has left that window.

If Play cannot be read for the earlier versions, the build pauses and the summary names
the issues that are on several phones. The rollout alarm reports that at once. Read their
stacks and halt by hand when one of them is new.

A pause has no timer, and new installs do not end it. Issues are read for 28 days, so
halt a build before it has been paused that long. A `play-unlisted` phone is the
exception: it is only a count, and Play rates cover 24 hours by hour and seven days by
day.

The health summary names the open issues and ends with
`paused until a person sets ANDROID_HOLD_DECISION to <build>:<ids>`. The mobile release owner reads the stack of every listed issue, then either
halts the build or accepts the issues with that exact value:

```bash
gh variable set ANDROID_HOLD_DECISION --repo BasedHardware/omi --body '<build>:<id>,<id>'
```

The value counts only for that build and those issue ids. A new issue pauses the
build again, and so does the second phone with an old issue: the decision about one phone
does not cover it. GitHub's audit log records who set the value and when. Play and Firebase
give the same crash different ids, so compare their stacks: one phone in each
source can be two phones with one cause, which is a halt. A reinstalled app
counts as another phone.

Firebase shares are judged over the last 24 hours and over the build's whole life
(at most 28 days, with the previous version cut to the same period).

**One confirmed person cannot sign in, pay or record:** halt at once, without
waiting for telemetry or a second report. The release owner uses
[Halt rollout](../../app/scripts/mobile_rollout_brake.md#one-person-cannot-sign-in-pay-or-record).

On admission, replacement and each staged hop, query Play Developer Reporting
`errorIssues:search` for the exact version code over the last 28 days (seven for
1927 and older). This runs even when the hourly rate series is empty. In 1927 and
older, a native signal, Sherpa decode crash, or issue
`94919e2bb34fa4c41345e3a2f0120cd3` halts the build at once.
For HTTP 502, 503 or 504 without Retry-After, the Play reporting client retries the failed read once after two seconds.
A failed or incomplete issue search holds it. Build 1771 remains blocked.

Android also reads the last 24 hours of the `com_friend_ios_ANDROID_REALTIME`
tables in `firebase_sessions` and `firebase_crashlytics` (project
`CRASHLYTICS_BQ_PROJECT`, default `based-hardware`). Compare distinct
affected installs against the higher of twice baseline and 1.5% for ANRs or
2.5% for fatal crashes. Use 1727 as the reference for 1776 and 1783. In 1927
and older, a native fatal halts even before a session arrives, and a rate breach
below 20 installs holds.
Initial admission may have zero non-test sessions. A hop requires non-test
sessions. Both tables must have a Firebase receipt (`received_timestamp`)
within 120 minutes. A delayed report counts for feed freshness. Its original
`event_timestamp` determines whether it contributes to the 24-hour rates.
Missing, stale or unreadable receipts hold both stages. These checks cannot
expire or be bypassed with a train override.

### Ladder liveness and automatic brakes (SCA-6956)

`mobile_rollout_watch.yml` runs every 2 hours independently of the regular
production train (the legacy 26-hour cross-platform `LADDER FROZEN` coupling
and `gate_freeze_override` input were retired under SCA-6956). On every tick,
each active rollout is evaluated directly through `app/scripts/mobile_release_health.py`:

- **Confirmed regression (`action="halt"`):** triggers immediate **AUTO-HALT**
  (Play `status=halted`, evaluated even before the first published
  observation is stamped) or **AUTO-PAUSE** (App Store
  Connect `phasedReleaseState=PAUSED`), exiting non-zero so GitHub Actions and
  the `omi-control-01` backstop in `omi-workspace` escalate immediately.
- **Crashlytics or Play Vitals read error or insufficient samples in both sources (`action="hold"`):** the worker
  holds the Android ladder step or skips the iOS jump. Apple continues
  native progression for an active phase. A later clean watch leaves a paused
  phase untouched for the operator.
- **Healthy & observation window elapsed (`action="proceed"`):** Android can
  advance one ladder step and iOS can complete its active phase.
- **Overrides:** The capture override applies to admission only. Neither
  override bypasses a capture breach or the capture read timeout on a hop.

With `TRAIN_ANDROID_AUTO_SUBMIT=false` and the legacy
`CHANGES_NOT_SENT_FOR_REVIEW` setting enabled, the Android train parks the
ladder. A held edit cannot establish live exposure from the track edit
endpoint. The operator submits held changes and advances exposure in Play
Console. For the default automatic mode, the train checks the release
lifecycle before starting each observation window.

Confirmed capture loss pauses an active iOS phase or halts an Android rollout
immediately. A thin capture sample alone never holds expansion. A missing
PostHog key or failed query holds until `ANDROID_THIN_LIMIT_HOURS` (12 by
default) from the iOS phase start or Android stage publication receipt.
This clock runs alongside the six-hour iOS minimum. Once the deadline passes,
the train can expand on store health alone and prints `CAPTURE HEALTH UNREADABLE`
in the run summary. Store read failures and confirmed breaches do not expire.
iOS holds admission and expansion if the project is unset, either realtime
feed has no events across all builds in two hours, or the candidate has no
sessions. Admission requires at least 20 distinct installations.

The Android watch reconciles the observed staged version code into PostHog
`canaryBuilds` before evaluating advancement, including when health holds the
rollout. A PostHog sync error is logged and the health check still runs.

`canaryBuilds` lives only on the keep-list Hog function and exempts only the
denominators (Device Session Ended, Recording Started) from the 2% sample.
Every write keeps at most two `ios:<build>` and two `android:<build>` entries,
the highest build numbers; the Hog ignores a longer or malformed list. Builds
in the TestFlight beta group never get an entry: that group keeps 90 days of
builds, including ones already at 100% on the App Store (SCA-3665). Failure
events (Recording Upload Failed, Capture Wedge Detected, Local WAL Stuck,
Recording Start Failed) stay at 2% on every build.

On the fallback route, the daily train and watch poll their exact Codemagic build every 15 seconds,
with a 120-minute limit for each build. GitHub Actions succeeds
only on Codemagic `finished`. The dispatchers copy the train summary and a
bounded script log tail when available.

### One iOS version with Apple at a time

A version that is `WAITING_FOR_REVIEW`, `IN_REVIEW`, waiting for export
compliance, processing, or approved and unreleased (`PENDING_DEVELOPER_RELEASE`
or `PENDING_APPLE_RELEASE`) is never withdrawn or developer-rejected to make
room for a newer build. Withdrawing restarts Apple's queue: on 2026-10-23 three
overnight withdrawals (1.0.571 at 04:44Z, 1.0.572 at 12:03Z, 1.0.573 at 15:14Z
UTC), each made to ship a newer build, kept every one of them out of the store.
A newer build waits for the next train after the in-flight version is released;
urgent fixes ask Apple to expedite the version already in review. The train
holds on these states, `mobile_store_promote.py` refuses an iOS submission while
another version is in them, and an exception needs Nik's explicit go-ahead in
chat naming the version to withdraw.

iOS (App Store Connect, versions are read per state because the unfiltered
listing only returns live versions):

- Live is the newest `READY_FOR_SALE` version. Choose the highest TestFlight
  marketing version above live with a processed, unexpired (`VALID`) build.
  Use the highest valid build number unless immediate submission is disabled.
- Anything `WAITING_FOR_REVIEW`, `IN_REVIEW`, `WAITING_FOR_EXPORT_COMPLIANCE`,
  `PENDING_APPLE_RELEASE` or `PROCESSING_FOR_APP_STORE` → hold; one submission
  is in flight at a time.
- `PENDING_DEVELOPER_RELEASE` (approved, not released): the train attaches the
  phased rollout to the pending version and releases it via
  `POST /v1/appStoreVersionReleaseRequests` (verified live 2026-10-17 on
  1.0.564 — Apple honors the endpoint for COMPLETE review submissions even
  though it refuses to cancel them, 409), so the version starts at day-1 1%
  exposure with the pause brake available, and the newer candidate waits
  for that phase to complete. This pending-release path tolerates a duplicate attach only
  when the readback confirms the phased resource exists. A paused live phased
  rollout defers the release.
  A pending version newer than every TestFlight build, or two pending
  versions, stops the train.
- Submission uses App Store Connect REST. The train creates or updates the
  editable App Store version, attaches the exact build, and sets What's New
  for every live locale. Confirm the exact attachment before submitting
  and verify `WAITING_FOR_REVIEW`. Normal phase attachment happens after approval.

Android (Google Play): candidate = highest version code on the `internal` and
`alpha` tracks whose release name version is newer than the live `production`
release. Under the self-driving posture (`STAGED_ROLLOUT_FRACTION = 0.10`) the
candidate is written to `production` as a staged rollout
(`mobile_store_promote.submit_android(..., status="inProgress",
user_fraction=0.10)`), haltable in Play Console. While a rollout is
in flight, the intraday ladder promotes it one hop per observation window
(10% → 50% → completed), a HALTED rollout (`status: "halted"` or a missing
`userFraction`) always waits for a human, and a newer internal build waits
for the rollout to complete (Play allows only one staged release at a time).
A guarded commit accepted by Play is a submission receipt. A published
lifecycle read for that build is the exposure receipt.
A legacy Play draft holding the selected code converts straight into the
staged rollout. Setting `STAGED_ROLLOUT_FRACTION = None` restores the
queue-for-human behavior: candidates are written as `draft` releases (a human
presses Release in Play Console), and any rollout already in flight is parked
for a human instead of being advanced further. With `TRAIN_ANDROID_AUTO_SUBMIT=false`
and the legacy held setting enabled, the staged write lands as a held
change: it goes live only after the human Play Console → Publishing overview
→ Send for review press, and the train parks the ladder — it never hops a
rollout whose liveness it cannot read; the operator advances exposure in
Play Console. The one exception is the held staged-release supersede (see
"Store and distribution behavior"): a train-written held staged release with
a strictly newer gate-pinned candidate is replaced at the same fraction so
the ladder cannot wedge production on a stale held commit.

Release notes: the train runs `collect` for a **new** candidate version in
its checkout (unreleased fragments fold into `releases/<version>.json`
without a commit, so notes are never empty); it logs the `collect` command to
commit the same lines to `main`. Ladder hops of an in-flight rollout never
collect: they re-use the What's-New text Play already holds for that rollout
(the durable release file is only a no-collect fallback), so fragments
authored for the *next* version are never misattributed to the one mid-flight.
No release file and no fragments fails the platform. The run ends with one
`TRAIN SUMMARY:` line; any platform failure exits non-zero.

Rollback: revert the `codemagic.yaml` workflow additions to retire a lane,
set the posture constants back (`RELEASE_TYPE = "MANUAL"`,
`PHASED_RELEASE = False`, `STAGED_ROLLOUT_FRACTION = None`) to restore the
queue-for-human train, and delete `app/changelog/releases/<version>.json` to
drop a collected release. Store-side brakes (a paused iOS phased rollout, a
halted Play rollout) and builds already uploaded to a store are unaffected by
repo-side rollback.

## TestFlight Everyone canary

After the daily gate clears an exact iOS candidate, the App Store train
submits that build on its normal schedule. It uses the App Store build
attachment as the canary pin and requests TestFlight beta review if Apple
requires it. Each canary write rechecks the current attachment, phased
release brake, and per-build capture health. The daily beta promotion checks
external TestFlight eligibility on its own schedule.

The Codemagic `IOS_TESTFLIGHT_CANARY` receipt records the version/build,
App Store attachment, Everyone membership and external state seen in App
Store Connect, plus `explicit_email_sent=false`. Expect `outcome=available`
only when Apple reads back both membership and `IN_BETA_TESTING`. Beta
review, tester participation and TestFlight API errors have no effect on
the scheduled App Store admission. Investigate TestFlight permission
errors using the existing Codemagic App Store Connect integration.

For a specific release-blocking regression, exclude the iOS candidate in
the daily gate and use the existing App Store Connect brake for any version
already submitted or live. When the version is editable again, dispatch
the newly audited exact iOS pin with `ios_replacement_reason` citing the
regression or fix. The train logs both exact builds in `IOS_REPLACEMENT`
and verifies the new submission through its regular App Store readback.

## Operator prerequisites

- GitHub branch protection must require the intended release-eligibility and
  mobile aggregate checks before tag admission is enabled.
- Tagged Codemagic workflows need a read-only `GITHUB_TOKEN` (or equivalent
  Codemagic environment variable) for `collect_mobile_release_admission.py`.
  The collector authenticates the GitHub run/check evidence before the local
  verifier accepts it; a missing token fails the tag build closed.
- Codemagic internal dispatch passes an evaluated source-SHA pin as an
  environment variable. The checkout step verifies that the clone contains
  the pin, then checks out that exact commit or fails before building.
- The dispatcher fetches Codemagic build details and requires a normalized,
  platform-matched post-publish receipt before a platform baseline advances.
  Both platforms require successful publishing. On iOS the separate App
  Store Connect distribution task must succeed. A `finished` task needs a
  matching build ID, completion time and explicit null error. Android also
  requires the Play step and receipt above for self-healing publishes.
  Missing, failed, or unknown evidence keeps that platform pending.
- App Store Connect beta-group membership and automatic distribution are
  operator-owned. An uploaded/processed IPA is not proof that the intended
  group can receive it; verify the configured group and its capabilities in
  App Store Connect when investigating a failed post-publish task.

No workflow in this document bypasses store approval or operator brakes:
both stores' own review must approve before anything ships, iOS rolls out in
phases pausable in App Store Connect, Android's staged rollout is haltable in
Play Console, and the manual lane needs an explicit confirmation. What changed
on 2026-10-14 is the queue point: after approval, releases proceed without a
further human console press (previously: manual developer release on iOS and
a Play production draft). The Play Publishing overview → Send for review
press required 2026-10-26 → 10-27, 2026-10-28 → 11-21 and again since 2026-11-21 is part of
Play's held-changes mode (see "Store and distribution behavior"). The app-review
record's 14-day deadline begins when the held submission is recorded, not when
an operator later presses Send for review. The record hides nothing. For a
version that is already in `hidden_versions` and has no record, the deadline
begins when the sweep first sees its non-completed production release. A held production draft also blocks the rollout brake's
stage path by design; use Play Console to resolve that state during an
incident.

## Signed Shorebird fixes

Run the Codemagic `mobile-shorebird-check` before enabling a platform. The
`omi_mobile_ota` group holds the encrypted service-account key. Only set
`OMI_SHOREBIRD_IOS=true` or `OMI_SHOREBIRD_ANDROID=true` after testing a
signed dev release, patch activation and rollback. Unset means ordinary
Flutter. A failed enabled release stops the build. The first compatible
binary for each platform still goes through its usual store process.

Both switches are on. Every store build since iOS 1.0.612 (1792) and Android
1.0.614 (1815) is a Shorebird release, so a qualifying Dart fix reaches live
installs without store review: about 1.5 h from merge to staging, applied on
the next cold launch. Prefer this path over waiting for a store train. List the
bases with `shorebird releases list --flavor prod` and patch every build the
App Store or Play production track still serves.

Use OTA for reviewed Dart fixes to existing behavior. Route features,
permissions, native code, plugins, assets and migrations through the stores.
Check the entire delta since the store source, including generated inputs.
`shorebird_patch_args.sh` refuses any change under `app/` since the base other
than Dart code, tests, docs, the patch and admission tooling scripts, desktop and
web targets, and the other platform's native project. Build-time scripts such
as `install_shorebird.sh` stay guarded. Keep the normal release-admission checks.
Never override Shorebird diff checks. Failed patch builds email the release
recipients.

1. Copy the exact `Omi OTA base …` line from the store build log. On the
   eligible fix commit create an annotated tag with that subject, for example
   `git tag -a v1.2.3+1234-r1-ios-patch-cm -m "$base_line" "$fix_sha"`.
   Push that individual tag. Use `android` for Play and increment the retry
   suffix for each new attempt. The source tag identifies the fix. The base
   compiler flags preserve binary provenance.
2. Codemagic targets only the specified release on staging. From `app/`,
   use `shorebird preview --flavor prod --release-version 1.2.3+1234 --track staging -d DEVICE`
   **only on a dedicated disposable test device**. Shorebird CLI `v1.6.156`
   uninstalls the installed production app first on Android (and on older iOS
   paths), which erases local recordings that have not synced yet. Never run
   it on a phone used for real recordings.
   Verify startup, recording, sync, offline behavior and a natural restart
   on the target device. Check the actual patch number in Shorebird.
3. For a verified fix start a limited rollout using
   `shorebird patches promote --flavor prod --platforms ios --release-version 1.2.3+1234 --patch-number 1 --rollout 10`.
   Check crash, startup, recording and sync health before using
   `shorebird patches rollout` with the same release, patch and platform and
   `--percentage 50`, then 100. Hold on missing evidence. For a regression use
   `shorebird patches rollback --flavor prod --platforms ios --release-version 1.2.3+1234 --patch-number 1`.
   Verify on a device after the rollback check and next cold launch.
   Clearing the CI switch affects future builds only.

Join platform, store build and running `shorebird_patch` in analytics to the
Shorebird patch source revision. Zero means the base binary. Measure merge
to first observed production use separately from 24-hour reach among
previously active installations. Keep unobserved installs in the denominator.
A download alone does not count. Recording sessions are never restarted.
