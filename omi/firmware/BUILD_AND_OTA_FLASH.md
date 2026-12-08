# OMI Firmware Build & OTA Index

This file is a pointer index; read the linked code and focused guides directly
so instructions stay in sync with the build.

| Topic | Source of Truth |
| --- | --- |
| CV1 build, local BLE OTA (`Developer Settings → Flash Custom Firmware`), and same-version / `+build` iteration | [`omi/BUILD.md`](omi/BUILD.md) |
| Pinned NCS SDK revision, board, and exact `west build` command | [`scripts/ci/build-cv1.sh`](scripts/ci/build-cv1.sh) |
| CI container image digest and release workflow | [`.github/workflows/firmware_release.yml`](../../.github/workflows/firmware_release.yml) |
| Firmware Kconfig (versions, BLE, storage) & MCUboot config | [`omi/omi.conf`](omi/omi.conf), [`omi/sysbuild.conf`](omi/sysbuild.conf), [`omi/sysbuild/mcuboot.conf`](omi/sysbuild/mcuboot.conf) |
| Partition / memory layout | [`boards/omi/pm_static.yml`](boards/omi/pm_static.yml) (confirm against generated `build/partitions.yml`) |
| MCUboot qualification & safe SWD wire flashing | [`docs/cv1-bootloader.md`](docs/cv1-bootloader.md) |
| Release promotion, rollouts & `3.0.90–3.0.99` emergency reverts | [`docs/cv1-release-safety.md`](docs/cv1-release-safety.md), [`scripts/ci/README.md`](scripts/ci/README.md) |
| Safe mode, simulator & fault injection | [`docs/safe-mode.md`](docs/safe-mode.md) |
| DevKit (XIAO nRF52840, NCS 2.7.0) | [`devkit/CMakePresets.json`](devkit/CMakePresets.json) |
