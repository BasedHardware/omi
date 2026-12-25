# CV1 tested-byte release runbook

CV1's installed MCUboot is overwrite-only and OTA cannot replace it. A signed
image that boots badly has no automatic runtime rollback. Signing uses randomized
RSA signatures: rebuilding tested source does not reproduce the tested bytes.

Release app-core HEX carries the pinned jig-qualified MCUboot and exact OTA app. Every staged HEX is
reparsed against the [bootloader policy](cv1-bootloader.md) at staging, promotion
and publish. The built/shipped loader must match the qualified .19 hash; factory .8 remains
an approved installed/restoration state. Never wire-flash stock MCUboot.

## Build, test, promote

1. Merge the intended source and firmware revision into main. Normally bump
   `CONFIG_BT_DIS_FW_REV_STR` in `omi/firmware/omi/omi.conf`. A `version` override
   is also supported. The workflow sets both BLE DIS and the app's signed
   MCUboot header version to that value; packaging verifies the signed header.
2. Dispatch `firmware_release.yml` **without** `publish` to build QA artifacts.
   The run first compiles and proves the pinned MCUboot, then executes the simulator gate (`omi/sim/README.md`, "Scenario
   suite": every scenario plus 40 fuzz seeds at this SHA). Staging fails
   closed without a passing `sim-report.json` for the same SHA and version;
   the report ships in the QA artifact, its SHA-256 is in `qa-provenance.json`
   and promotion and publish revalidate it. The simulator is source-level
   evidence, not a test of the signed bytes; the bench (step 3) still is.
   The default OTA zip contains only app image 0. Set `include_network_core=true`
   only when intentionally testing a paired app/radio update. This changes zip
   packaging only. Release staging constructs app-core HEX from the pinned qualified MCUboot and
   staged OTA signed app bytes; settings, UICR and network addresses are excluded. `merged_CPUNET.hex` stays separate.
3. Download `cv1-qa-release-<run ID>-<attempt>` and test its `Omi_CV1_OTA_v<version>.zip` on the bench
   through the stock app. Record the run ID, attempt, asset SHA-256 from
   `qa-provenance.json`, phone/app version, device identity and health results.
   The bench receipt must also report the SHA-256 of `omi.signed.bin` extracted
   from that zip (not the zip hash); compare it with `signed_sha256` in provenance.
   Use the separate `cv1-bench-symbols-v<version>` app ELF for debugger symbols
   (including `curr_tick` when present in that build). Symbols are never released.
   This workflow verifies provenance, not that someone performed physical QA.
4. After approval to publish, dispatch from main with `publish=publish` and
   `qa_run_id=<tested run ID>`, `qa_run_attempt=<tested attempt>` and
   `tested_signed_sha256=<bench-reported omi.signed.bin SHA-256>`.
   All three inputs are required for publish. Use the same `version` and network-core opt-in
   as QA. Example (operator procedure, not an instruction to run now):

   ```bash
   gh workflow run firmware_release.yml --ref main \
     -f publish=publish -f qa_run_id=123456789 -f qa_run_attempt=1 \
     -f tested_signed_sha256='<64 hex characters from the bench receipt>' \
     -f version=3.0.22 -f changelog='Release notes'
   ```

   The run must belong to this repository and workflow, have completed
   successfully as a manual build-only run, and come from a commit on main whose
   `omi/firmware` tree and `firmware_release.yml` are identical at the main SHA
   being published. Artifacts bind the run attempt, version, network opt-in
   and asset checksums. Missing/expired/old-format artifacts fail closed. A
   rerun cannot replace a tested attempt: promotion queries the exact attempt
   and downloads only its run-and-attempt-scoped artifact name. It never falls
   back to the old run-wide artifact name. Older artifacts need a new QA build
   and bench receipt. A mismatched bench signed-image hash fails closed.
   Any later change to either one on main, docs included, requires a new QA build and
   bench receipt; unrelated merges do not. The tag points at the tested SHA. No rebuild, signing,
   repackaging or renaming occurs on publish. Only the tested zip, qualified merged app-core HEX and separate CPUNET
   HEX are attached. The git refs API atomically creates the tag at the
   tested SHA and refuses existing tags. A release is created as a draft and its
   tag is verified again before publication. If verification fails, it stays a
   draft; inspect the tag/draft before an approved cleanup and retry.

## Release checklist (each gate fails closed)

- **G0 candidate.** Fixes merged to main with host tests green and the
  simulator suite (`omi/sim/scenario_runner.py`) passing at that SHA. Every field bug in the release has
  a scenario whose `baseline_bug` reproduces on the previous release's sources
  (`scenario_runner.py --baseline`) and whose `expect` passes on the candidate.
  `omi/sim/check_isolation.py --base <previous release>` lists only the
  declared fixes.
- **G1 version minted once.** Bump `CONFIG_BT_DIS_FW_REV_STR` only when the fix
  set is complete and G0 is green at that SHA. A blocked candidate does not
  consume a version number.
- **G2 QA build + simulator gate.** Build-only `firmware_release.yml` run at that
  SHA (step 2), `sim-report.json` in the artifact.
- **G3 bench on the QA bytes.** Step 3 plus the safe-mode jig checks in
  `safe-mode.md`; the gesture subset can be scripted from the scenarios with
  `tools/cv1/jig_gestures.py`.
- **G4 publish.** Step 4 with all three provenance inputs; the promoted
  attempt's simulator report is revalidated by code.

### G0 evidence for the 3.0.24 baseline

From the candidate checkout, with the public 3.0.24 commit available locally:

```sh
python3 omi/firmware/scripts/ci/cv1_g0_report.py --output /path/to/new-g0-report.json
```

The report runs the actual BLE connection-parameter and storage host probes against
both revisions and replays the tagged and candidate workflow's release-body step
offline. The replay uses 3.0.24 for the public tag and the version in the candidate's
`omi.conf` for its replay. Each software check requires the observed 3.0.24 behavior
and a candidate pass. Add `--sim-report /path/to/sim-report.json` to include the full simulator
receipt from the same clean candidate SHA and version, with at least 40 fuzz seeds.
On a shared host, use `omi-heavy run --` for both commands.

Exit 1 means a software check or supplied simulator receipt failed. Exit 2 is
a command-line usage error. Exit 3 means a receipt was written with the software
checks passing and G0 remains blocked pending the stock-loader
rejection evidence. Record that evidence separately with the boot-region hash,
the signed payload hash, and pending and active image observations from the
stock loader and qualified control. Review it alongside this report, the
simulator receipt and the isolation result before closing G0.

## Rollout plan: new releases start at 1%, and David expands

The workflow writes `rollout_percent:1` and `blocked:false` in the existing
`KEY_VALUE` release-body block. A normal publish permits only 0% or 1%; wider
cohorts require editing the published body later. `emergency_revert=true`
explicitly permits an initial cohort up to 100%. `blocked` remains configurable.
The body generator rejects inputs containing lines parsed as policy/version
keys or metadata delimiters, and writes authoritative metadata after changelog.
David
expands the cohort by editing **that block** (for example 1 → 10 → 50 → 100)
only after the current cohort's install success, reconnect, firmware identity,
audio capture and battery checks remain clean. David owns each expansion and
reviews the first cohort before the next expansion; no automatic expansion is
scheduled. Keep the prior eligible release published while observing the ramp.

The app supplies `device_id` as the lowercase hex SHA-256 of the normalized DIS
serial's UTF-8 bytes, never the raw serial. Both automatic discovery and the
firmware update page use the serial already read from the pendant. If no serial
is available, the parameter is omitted.

`/v2/firmware/latest` hashes the supplied `device_id` again with SHA-256, takes the
first eight digest bytes as a big-endian integer modulo 100, and admits buckets
below `rollout_percent`. A request without `device_id` is bucketed the same way by
its verified account: the identifier is `account:` followed by the hex SHA-256 of
the Firebase uid, so accounts and devices are bucketed independently. The update
check verifies the token only when such a request could fall into a partial
cohort or a release has a uid allowlist. The hash excludes the release version, so cohorts are
stable and nested. Selection retains publication order, firmware minimums and
newer-version checks; an excluded device receives its newest eligible release,
or the existing 404/no-update response. Missing `rollout_percent` means 100%,
preserving existing releases (an encrypted-link release needs it explicitly, see
below). Invalid explicit policies exclude the release.

New releases start at 1% of devices on an app build that sends `device_id`, and
1% of signed-in accounts whose pendant reports no usable DIS serial (CV1 3.0.21
and older). A request with neither a serial nor a valid token receives a new
release only at 100%, retaining an earlier eligible release during the ramp. A
pendant bucketed by account moves to its serial's bucket once it runs firmware
that reports a serial, so its cohort for the next release can differ. David
expands each cohort after the health checks above; there is no automatic ramp.

### Tester audiences

Two optional keys in the same block offer a release to named testers whatever
its `rollout_percent`, so a release published at 0% can reach only them. Neither
needs a DIS serial, so they also reach units on 3.0.21 and earlier.

- `allow_uid_sha256:<hex>,<hex>`: hex SHA-256 of each tester's Firebase uid
  (`printf %s "$UID" | shasum -a 256`). Hashes, because release bodies are
  public. The server verifies the app's token only when some release carries
  this key; a missing or invalid token just isn't on the list.
- `channels:beta`: callers whose `X-Omi-App-Channel` is listed (`beta` is
  TestFlight and non-production builds; `store` is everything else). While
  `channels` is set, nobody outside those channels or the allowlist gets the
  release, whatever the percentage. Remove it to start the device ramp.

A malformed value in either key excludes the release. `blocked:true` still wins.
Stable discovery has no token or channel, so an audience never admits a release there.

Set `blocked:true` in the same block to stop all new offers, even at 100%.
The stable and exact-version endpoints also honor the block. Stable discovery
excludes partial rollouts; it uses `device_id` only as an encrypted-link
release's unit evidence, never as a cohort key. Explicit version
requests ignore `rollout_percent` for support and emergency reverts, but return
404 for a blocked release. This cannot cancel an in-progress download/install or
recall a cached/direct asset URL. Release metadata is normally cached for five
minutes; during GitHub failures the shared helper may serve last-known-good
metadata for up to a day. Verify fresh responses after any body edit; this is
an offer kill switch, not immediate device revocation. Restoring `blocked:false`
resumes only the configured cohort.

### Encrypted-link releases (3.0.28 and later)

CV1 3.0.28 serves protected traffic and SMP only on an encrypted link with a
verified bond, so the backend offers it only to an app build that can pair
(`minimum_app_version`, plus `minimum_app_version_code` or the per-platform
build floors) and to a unit on a qualified loader (`required_bootloader_sha256`).
Every offer path enforces both, a named version included.

- Publish dark: the workflow publishes 3.0.28 and later at `rollout_percent:0`,
  on the emergency path too, and the release body generator never writes
  `rollout_stage` or the unit allowlists.
- One block: the body has exactly one `KEY_VALUE` block, each policy key once
  (a case variant counts as a repeat), LF line breaks only, and the tag's
  version equals `release_firmware_version`. Anything else is never offered.
  Check every body before publishing or editing it:
  `python3 omi/firmware/scripts/ci/cv1_release.py check-body --tag Omi_CV1_v<ver> --body <file>`
  (`publish` runs the same check).
- Pilot at 0%, by jig receipt, edited into the body by hand: `allow_uid_sha256`
  (the owner) and a unit allowlist, `allow_device_sha256` (hashed DIS serial) or
  `allow_peripheral_sha256`. Both must match. 3.0.21 has no DIS serial, so the
  app also sends `peripheral_id`: the SHA-256 of the Bluetooth identifier it
  connects to, lowercased (Android: the address the app observed; iOS: the
  CoreBluetooth identifier, which differs per phone, so record each owner
  iPhone's identifier as its own entry). List a unit only after both target
  phones have shown its actual 3.0.21 request (`peripheral_id` from that phone)
  and the jig has measured its loader. `peripheral_id` never places a unit in a
  percentage cohort.
- Loader receipt: 3.0.21 cannot report its loader, so the jig measurement goes in
  `measured_bootloader_sha256:<unit>=<loader sha256>`, one entry per listed
  identity, each with the same physically measured loader. A receipt counts only
  for the identity that matched the allowlist; a receipt for the request's other
  identity can only refuse. A unit listed twice, or a unit whose identities or
  own report disagree about its loader, gets nothing. `check-body` refuses an
  `allow_peripheral_sha256` entry without its receipt.
- Ramp: only after the pilot checklist passes, add `rollout_stage:ramp` and raise
  `rollout_percent`. Without it the release reaches only the pilot, whatever the
  percentage; a percentage other than 0 or an unknown stage reaches nobody. The
  ramp reaches only units that send a serial (`device_id`), at every percentage
  including 100%, on a loader the unit reports or the jig measured for that
  serial, from app builds at or above the tested store floors. A unit without a
  serial (3.0.21) is never offered 3.0.28 outside the pilot: unmeasured units
  stay out, 100% included.

The jig receipt for each pilot unit records the signed artifact's SHA-256, the
unit's Bluetooth identity address, the CoreBluetooth identifier each owner
iPhone shows for it, and the installed loader digest. Hash identifiers as the
app does: `printf '%s' "$ID" | tr '[:upper:]' '[:lower:]' | shasum -a 256`.

## Reserved emergency revert versions

**3.0.90 through 3.0.99 (3.0.9x) are reserved for emergency reverts.** The workflow
rejects this range unless `emergency_revert=true`, on both QA and publish runs.
Normal versions must leave that space available; do not consume it for features.

Installed MCUboot refuses downgrades based on the signed image header, not the
BLE string. Revert by rebuilding and **re-signing the last good source with a
version higher than the bad installed image**, then testing those new bytes and
promoting that QA run. Do not re-serve a lower-version zip. In particular older
retained artifacts used a `0.0.0+0` signed header; their BLE version alone is not
a sufficient rollback receipt. A revert candidate needs a reviewed source
commit carrying the last good changes and the higher version; QA and publish
must still share the same firmware tree and release workflow on main. Set `emergency_revert=true` explicitly in
both dispatches and retain the 1%/David expansion plan or explicitly record the
reason for overriding it. After a 3.0.9x revert, future releases also need a
higher signed version (for example 3.1.0). These ten numbers are finite; never
claim they provide automatic recovery or recover a device that cannot do OTA.

**Sync the pendant before going back to firmware without `date_records_for_read`
(#29322, `sd_card.c`).** Older firmware sends unsynced recordings from before a
phone set the clock with the uptime flag. On an account that has never paired
that pendant, new or not, the app can delete those unread. A fleet revert cannot
rely on a sync first, so keep that function in the revert candidate.

## Packaging evidence and local verification

NCS 2.9.0 [`cmake/sysbuild/zip.cmake`](https://github.com/nrfconnect/sdk-nrf/blob/v2.9.0/cmake/sysbuild/zip.cmake)
selects `omi.signed.bin` as image 0 and the signed network output as
`ipc_radio.bin`, image 1. It calls `generate_dfu_zip` in
[`cmake/fw_zip.cmake`](https://github.com/nrfconnect/sdk-nrf/blob/v2.9.0/cmake/fw_zip.cmake),
which invokes [`scripts/bootloader/generate_zip.py`](https://github.com/nrfconnect/sdk-nrf/blob/v2.9.0/scripts/bootloader/generate_zip.py)
to create a format-1 zip and per-file `manifest.json`. `build-cv1.sh` obtains it
from the unchanged sysbuild. `cv1_release.py` filters the manifest and copies
image 0 verbatim when staging the QA artifact. It preserves the app entry's
size, slot, load address and version and all top-level metadata.

The app's `FirmwareMixin.processZipFile` loops over `manifest.files`, creates
one `mcumgr.Image` per entry and passes the list to `updateManager.update`.
`Manifest.fromJson` requires explicit image indexes only for multi-image input;
`ManifestFile.image` accepts `"0"` and defaults a missing index to 0. No second
image is required by this source path. The locked `mcumgr_flutter` package was
also inspected with its archive SHA-256 checked against `app/pubspec.lock`: its
Dart update method serializes the supplied list, and the Android/iOS bridges
map that list directly into their native manager's list-based start method.
The retained app image has no image-dependency TLV requiring a paired network
update. This is source/artifact verification; a real
single-image BLE install and postboot radio/health checks remain bench gates.

Run offline policy/packaging tests with:

```bash
python3 -m unittest discover -s omi/firmware/scripts/ci -p 'test_cv1_release.py'
```

Backend policy tests live in `backend/tests/unit/test_firmware_rollout.py`;
use the selected-file `BACKEND_UNIT_TEST_FILE_LIST` convention in
`backend/test.sh`. Route tests and preflight through `omi-heavy run --` on shared
hosts. No secrets, workflow dispatch, release mutation or device flashing is
needed for these tests.
