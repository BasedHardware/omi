# Firmware (Omi CV1) — Agent Guide

General rules: root `AGENTS.md`.

Human on-ramp: `docs/doc/hardware/how-the-pendant-works.mdx` (source: `omi/hardware/consumer/explainer/`). Rebuild `pendant-guide.src.html` when capture, LED, AAD, or storage changes.

## Local Build & Dev OTA

Run `python3 scripts/dev_ota.py --tag <tag> --out <dir>` (`X.Y.Z+<tag>` DIS, unchanged `X.Y.Z` MCUboot header via `EXTRA_CONF_FILE`). **Never bump `X.Y.Z` for dev testing** (anti-rollback locks out older `X.Y.Z` over BLE) or omit `+<tag>` (same DIS causes false `notInstalled`). Contract: [omi/BUILD.md](omi/BUILD.md); CI flags: [scripts/ci/build-cv1.sh](scripts/ci/build-cv1.sh).

## Release Workflow

Bump `CONFIG_BT_DIS_FW_REV_STR` and `CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION` in `omi/omi.conf` (`X.Y.Z`; [scripts/ci/cv1_release.py](scripts/ci/cv1_release.py)).
Run `.github/workflows/firmware_release.yml`: build-only QA first, then promote (`qa_run_id`, `qa_run_attempt`, `tested_signed_sha256`).
Details: [scripts/ci/README.md](scripts/ci/README.md), [docs/cv1-release-safety.md](docs/cv1-release-safety.md) (1% start; `3.0.90–3.0.99` revert).

## Subsystem Contracts

- GATT & mute (`19B10015`, NVS `muted`, bit 10): [docs/gatt-map.md](docs/gatt-map.md)
- MCUboot, anti-rollback & SWD: [docs/cv1-bootloader.md](docs/cv1-bootloader.md)
- Safe mode, sim & fault injection: [docs/safe-mode.md](docs/safe-mode.md)
- Formatting: `clang-format -i <files>` (pre-commit hook)
