# Firmware (Omi CV1) — Agent Guide

General rules: root `AGENTS.md`.

Human on-ramp: `docs/doc/hardware/how-the-pendant-works.mdx` (source: `omi/hardware/consumer/explainer/`). When capture routing, LED states, AAD, or storage change, update `pendant-guide.src.html` and rebuild.

## Local Build & Dev OTA

Build contract and local BLE OTA iteration (same-version / `+build` dev flashing): [omi/BUILD.md](omi/BUILD.md). Source of truth for toolchain and build flags: [scripts/ci/build-cv1.sh](scripts/ci/build-cv1.sh).

## Release Workflow

Bump `CONFIG_BT_DIS_FW_REV_STR` and `CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION` in `omi/omi.conf` (plain `X.Y.Z` only; enforced by [scripts/ci/cv1_release.py](scripts/ci/cv1_release.py)).
Run `.github/workflows/firmware_release.yml` manually: build-only QA first, then promote the exact QA artifact (`qa_run_id`, `qa_run_attempt`, bench `tested_signed_sha256`).
Details: [scripts/ci/README.md](scripts/ci/README.md) and [docs/cv1-release-safety.md](docs/cv1-release-safety.md) (1% initial rollout; `3.0.90–3.0.99` reserved for emergency reverts).

## Subsystem Contracts

- GATT & capture mute (`19B10015`, NVS `muted`, feature bit 10): [docs/gatt-map.md](docs/gatt-map.md)
- MCUboot build, anti-rollback & safe SWD: [docs/cv1-bootloader.md](docs/cv1-bootloader.md)
- Safe mode, simulator & fault injection: [docs/safe-mode.md](docs/safe-mode.md)
- Formatting: `clang-format -i <files>` (covered by pre-commit hook)
