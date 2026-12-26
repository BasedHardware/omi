# Building & Flashing Omi CV1 Firmware

Source of truth for the pinned NCS revision, board, and `west build` flags is
[`scripts/ci/build-cv1.sh`](../scripts/ci/build-cv1.sh) (CI container digest in
[`.github/workflows/firmware_release.yml`](../../../.github/workflows/firmware_release.yml)).
For the XIAO nRF52840 DevKit, see [`devkit/CMakePresets.json`](../devkit/CMakePresets.json).

## Workspace & Build

The `west` workspace is not committed. Install the NCS version pinned in
`scripts/ci/build-cv1.sh` via `nrfutil toolchain-manager` (plus Python `ecdsa`,
required by MCUboot's `imgtool` signing step — see `build-cv1.sh`), then
initialize the workspace once and build with sysbuild and the image-scoped
config (do not create an untracked `prj.conf`):

```bash
# One-time workspace bootstrap (run inside the nrfutil NCS shell; check build-cv1.sh for pinned SHA)
mkdir -p omi/firmware/v2.9.0 && cd omi/firmware/v2.9.0
west init -m https://github.com/nrfconnect/sdk-nrf --mr v2.9.0 .
west update
west zephyr-export

# Build
west build -b omi/nrf5340/cpuapp ../omi --sysbuild -d build --pristine always \
  -- -DBOARD_ROOT="$(cd .. && pwd)" -Domi_CONF_FILE="$(cd ../omi && pwd)/omi.conf"
```

- `--sysbuild` is required (builds app, Omi custom MCUboot, and network core).
- Partition layout: [`boards/omi/pm_static.yml`](../boards/omi/pm_static.yml) (verify against generated `build/partitions.yml`).

## Outputs (`v2.9.0/build/`)

| File | Purpose |
| --- | --- |
| `dfu_application.zip` | BLE OTA package (MCUmgr DFU) |
| `merged.hex` | Internal sysbuild output — **not** approved for wire flashing; use staged release HEX |
| `merged_CPUNET.hex` | Network-core full-flash image (J-Link) |

## Flashing & Local BLE OTA Iteration

- **Dev / custom ZIP over BLE:** Omi app → **Settings → Developer Settings → Firmware → Flash Custom Firmware**
  ([`developer_firmware_flash_page.dart`](../../../app/lib/pages/settings/developer_firmware_flash_page.dart)), or nRF Connect for Mobile.
- **Published OTA:** Omi app → **Product Update** (`/v2/firmware/latest`, `/stable`, `/version` in
  [`backend-go/internal/api/updates/rules/firmware.go`](../../../backend-go/internal/api/updates/rules/firmware.go)).
- **SWD / J-Link recovery:** Follow [`docs/cv1-bootloader.md`](../docs/cv1-bootloader.md). Never flash stock MCUboot.

### Version & Downgrade Rules (Iterating Over BLE Without SWD)

CV1's installed MCUboot ([`sysbuild/mcuboot.conf`](sysbuild/mcuboot.conf)) is
overwrite-only (`CONFIG_BOOT_UPGRADE_ONLY=y`), locked read-only by SPU (cannot
be replaced OTA), and enables `CONFIG_MCUBOOT_DOWNGRADE_PREVENTION=y`.
MCUboot's `boot_version_cmp` rejects strictly lower `major.minor.rev`
(`candidate < primary`), **accepts equal `major.minor.rev`**, and ignores
`iv_build_num` (see [`tools/cv1/source_review/bootstrap_matrix.py`](../tools/cv1/source_review/bootstrap_matrix.py)).

To bounce freely between local builds — or re-test an older commit — over BLE
without bumping patch versions or using SWD, use [`scripts/dev_ota.py`](../scripts/dev_ota.py):

```bash
python3 omi/firmware/scripts/dev_ota.py --tag exp1 --out /tmp/cv1-dev-ota
```

The script leaves [`omi.conf`](omi.conf) untouched, passes an out-of-tree
`-Domi_EXTRA_CONF_FILE` that keeps `CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION` at
`X.Y.Z` (refusing higher values unless `--allow-higher-sign-version` is set,
e.g. when re-testing an older commit on a pendant already running a newer
`X.Y.Z`), sets `CONFIG_BT_DIS_FW_REV_STR="X.Y.Z+<tag>"`, and outputs a verified
app-only `Omi_CV1_OTA_vX.Y.Z+<tag>.zip` + `omi-X.Y.Z+<tag>.signed.bin`:

1. **Same `major.minor.rev` in the MCUboot header** avoids permanently raising
   the pendant's anti-rollback floor, so you can flash back to stock `X.Y.Z`,
   switch to another `X.Y.Z+<tag>`, or update to future releases freely over BLE.
2. **Distinct SemVer `+build` suffix in BLE DIS** ensures the app's install
   verifier ([`firmware_install_verification.dart`](../../../app/lib/utils/firmware_install_verification.dart),
   which checks `observed != fromVersion`) reports **Installed** instead of a
   false `notInstalled`. Both app ([`device.dart`](../../../app/lib/utils/device.dart))
   and backend ([`backend-go/internal/api/updates/rules/firmware.go`](../../../backend-go/internal/api/updates/rules/firmware.go))
   ignore `+build` for version ordering.
3. **Never commit `+build` to `main`:** [`scripts/ci/cv1_release.py`](../scripts/ci/cv1_release.py)
   enforces plain `X.Y.Z` for QA and release builds.

Flashing an unmodified older binary with a lower signed header version — or
recovering from a broken local build that cannot reach BLE (overwrite-only has
no automatic runtime rollback) — requires SWD ([`docs/cv1-bootloader.md`](../docs/cv1-bootloader.md)).

## Release

See [`scripts/ci/README.md`](../scripts/ci/README.md) and
[`docs/cv1-release-safety.md`](../docs/cv1-release-safety.md).
