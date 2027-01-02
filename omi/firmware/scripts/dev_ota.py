#!/usr/bin/env python3
"""Build and package a tagged local CV1 dev BLE OTA bundle without bumping X.Y.Z.

CV1's SPU-locked MCUboot enables CONFIG_MCUBOOT_DOWNGRADE_PREVENTION=y:
- Strictly lower major.minor.rev is rejected over BLE OTA.
- Equal major.minor.rev is accepted (iv_build_num is ignored).
- Meanwhile, the mobile app's install verifier (firmware_install_verification.dart)
  checks `observed != fromVersion` on the BLE DIS firmware revision string, while
  app/backend version ordering ignores SemVer `+build` metadata.

This helper keeps CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION at X.Y.Z and sets
CONFIG_BT_DIS_FW_REV_STR="X.Y.Z+<tag>" via an out-of-tree EXTRA_CONF_FILE,
never editing omi.conf and producing an app-only OTA ZIP verified for both the
MCUboot header version and the embedded DIS tag.
"""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

SCRIPTS_DIR = Path(__file__).resolve().parent
FIRMWARE_DIR = SCRIPTS_DIR.parent
OMI_DIR = FIRMWARE_DIR / 'omi'
OMI_CONF = OMI_DIR / 'omi.conf'

sys.path.insert(0, str(SCRIPTS_DIR / 'ci'))
import cv1_release  # noqa: E402

TAG_RE = re.compile(r'^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*$')
MAX_TAG_LEN = 32
DEFAULT_NCS_CANDIDATES = (
    FIRMWARE_DIR / 'v2.9.0',
    Path('/Volumes/Ephemeral/scratch/ncs-v2.9.0'),
)
TOOLCHAIN_ROOT = Path('/opt/nordic/ncs/toolchains')


def validate_tag(tag):
    if not tag or len(tag) > MAX_TAG_LEN or not TAG_RE.fullmatch(tag):
        raise ValueError(
            f'Invalid --tag {tag!r}: expected 1..{MAX_TAG_LEN} chars matching [A-Za-z0-9.-] '
            '(SemVer build metadata without leading +)'
        )
    return tag


def parse_semver(ver):
    return tuple(int(part) for part in ver.split('.'))


def resolve_versions(conf_path, tag, sign_version=None, allow_higher_sign_version=False):
    tag = validate_tag(tag)
    base_ver = cv1_release.version('', conf_path)
    sign_ver = cv1_release.version(sign_version, conf_path) if sign_version else base_ver
    if parse_semver(sign_ver) > parse_semver(base_ver) and not allow_higher_sign_version:
        raise ValueError(
            f'Refusing --sign-version {sign_ver} > omi.conf {base_ver}: CV1 MCUboot '
            'CONFIG_MCUBOOT_DOWNGRADE_PREVENTION=y permanently raises the pendant OTA floor '
            'and locks out older major.minor.rev over BLE. Keep the same X.Y.Z with --tag, '
            'or pass --allow-higher-sign-version when re-testing an older commit on a newer pendant.'
        )
    dis_ver = f'{sign_ver}+{tag}'
    return base_ver, sign_ver, dis_ver


def extra_conf_path(build_dir):
    """Place the generated overlay beside build_dir so `--pristine always` cannot delete it."""
    build_dir = Path(build_dir).expanduser().resolve()
    return build_dir.parent / f'{build_dir.name}.dev-ota.conf'


def write_extra_conf(path, sign_ver, dis_ver):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        f'CONFIG_BT_DIS_FW_REV_STR="{dis_ver}"\n'
        f'CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION="{sign_ver}"\n'
    )
    path.write_text(content, encoding='utf-8')
    return path


def verify_dis_string(signed_bytes, dis_ver):
    needle = dis_ver.encode('ascii') + b'\x00'
    if needle not in signed_bytes:
        raise ValueError(
            f'Signed app image does not contain expected BLE DIS revision {dis_ver!r}'
        )


def package_dev_ota(source_zip, out_dir, sign_ver, dis_ver):
    source_zip = Path(source_zip)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    zip_path = out_dir / f'Omi_CV1_OTA_v{dis_ver}.zip'
    bin_path = out_dir / f'omi-{dis_ver}.signed.bin'

    cv1_release.repackage(source_zip, zip_path, include_network=False)
    with zipfile.ZipFile(zip_path) as archive:
        cv1_release.ota_manifest(archive)
        cv1_release.validate_signed_version(archive, sign_ver)
        signed_bytes = archive.read('omi.signed.bin')
    verify_dis_string(signed_bytes, dis_ver)
    bin_path.write_bytes(signed_bytes)
    return zip_path, bin_path


def verify_ncs_revision(ncs_dir):
    """Use the same nRF checkout as CI without modifying the local SDK."""
    script = SCRIPTS_DIR / 'ci' / 'build-cv1.sh'
    pins = re.findall(r'^NCS_REVISION=([0-9a-f]{40})$', script.read_text(encoding='utf-8'), re.MULTILINE)
    if len(pins) != 1:
        raise ValueError(f'Expected one pinned NCS_REVISION in {script}')
    nrf = ncs_dir / 'nrf'
    if not (nrf / '.git').exists():
        raise ValueError(f'Missing nRF Git checkout at {nrf}')
    try:
        actual = subprocess.check_output(['git', '-C', str(nrf), 'rev-parse', '--verify', 'HEAD'], text=True).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f'Cannot read nRF revision at {nrf}') from exc
    if actual != pins[0]:
        raise ValueError(f'Wrong nRF revision at {nrf}: got {actual}, expected {pins[0]} (see omi/BUILD.md)')


def find_ncs_dir(explicit):
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not (p / 'zephyr').is_dir():
            raise ValueError(f'NCS directory missing zephyr/: {p}')
        return p
    env_ncs = os.environ.get('OMI_NCS_DIR')
    candidates = ([Path(env_ncs).expanduser()] if env_ncs else []) + list(DEFAULT_NCS_CANDIDATES)
    for cand in candidates:
        if (cand / 'zephyr').is_dir():
            return cand.resolve()
    raise ValueError(
        'Could not locate NCS v2.9.0 workspace. Pass --ncs <path> or set OMI_NCS_DIR '
        '(see omi/firmware/omi/BUILD.md).'
    )


def find_toolchain_dir(explicit):
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not (p / 'bin' / 'west').exists():
            raise ValueError(f'Toolchain directory missing bin/west: {p}')
        return p
    env_tc = os.environ.get('OMI_NCS_TOOLCHAIN')
    if env_tc:
        return Path(env_tc).expanduser().resolve()
    if shutil.which('west'):
        return None
    if TOOLCHAIN_ROOT.is_dir():
        candidates = sorted(
            (p for p in TOOLCHAIN_ROOT.iterdir() if (p / 'bin' / 'west').exists()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            return candidates[0].resolve()
    raise ValueError(
        'west not on PATH and no Nordic toolchain found under /opt/nordic/ncs/toolchains. '
        'Run inside the nrfutil NCS shell or pass --toolchain <path>.'
    )


def build_env(ncs_dir, toolchain_dir):
    env = os.environ.copy()
    if toolchain_dir is not None:
        tc = str(toolchain_dir)
        extra_paths = [
            f'{tc}/bin',
            f'{tc}/usr/bin',
            f'{tc}/usr/local/bin',
            f'{tc}/opt/bin',
            f'{tc}/opt/nanopb/generator-bin',
            f'{tc}/opt/zephyr-sdk/arm-zephyr-eabi/bin',
        ]
        env['PATH'] = ':'.join(extra_paths) + ':' + env.get('PATH', '')
        env['ZEPHYR_TOOLCHAIN_VARIANT'] = 'zephyr'
        env['ZEPHYR_SDK_INSTALL_DIR'] = f'{tc}/opt/zephyr-sdk'
        git_core = sorted((toolchain_dir / 'Cellar' / 'git').glob('*/libexec/git-core'))
        if git_core:
            env['GIT_EXEC_PATH'] = str(git_core[-1])
        for var in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV'):
            env.pop(var, None)
    env['ZEPHYR_BASE'] = str(ncs_dir / 'zephyr')
    return env


def build_west_command(build_dir, extra_conf, jobs=4, pristine=True):
    cmd = [
        'west',
        'build',
        f'-o=-j{jobs}',
        '-b',
        'omi/nrf5340/cpuapp',
        str(OMI_DIR),
        '--sysbuild',
        '-d',
        str(build_dir),
    ]
    if pristine:
        cmd += ['--pristine', 'always']
    cmd += [
        '--',
        f'-DBOARD_ROOT={FIRMWARE_DIR}',
        f'-Domi_CONF_FILE={OMI_CONF}',
        f'-Domi_EXTRA_CONF_FILE={extra_conf}',
    ]
    return cmd


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Build a tagged local CV1 dev BLE OTA bundle (same X.Y.Z MCUboot header, X.Y.Z+<tag> DIS).'
    )
    parser.add_argument('--tag', required=True, help='Build tag appended to DIS revision (e.g. pr27714, exp1)')
    parser.add_argument('--out', required=True, type=Path, help='Output directory for OTA ZIP and signed BIN')
    parser.add_argument('--build-dir', type=Path, help='Sysbuild directory (default: <out>/build)')
    parser.add_argument('--ncs', type=Path, help='Path to NCS v2.9.0 workspace (or set OMI_NCS_DIR)')
    parser.add_argument('--toolchain', type=Path, help='Path to Nordic toolchain dir (or set OMI_NCS_TOOLCHAIN)')
    parser.add_argument('--jobs', type=int, default=4, help='Ninja parallelism (default: 4)')
    parser.add_argument('--no-pristine', action='store_true', help='Reuse existing build directory')
    parser.add_argument(
        '--sign-version',
        help='Override MCUboot X.Y.Z (default: current omi.conf version). Higher values require --allow-higher-sign-version.',
    )
    parser.add_argument(
        '--allow-higher-sign-version',
        action='store_true',
        help='Explicitly allow --sign-version > omi.conf (e.g. re-testing an older commit on a newer pendant).',
    )
    parser.add_argument(
        '--package-only',
        type=Path,
        help='Skip west build and repackage an existing sysbuild dfu_application.zip',
    )
    parser.add_argument('--dry-run', action='store_true', help='Print resolved versions, EXTRA_CONF_FILE, and build command')
    args = parser.parse_args(argv)

    base_ver, sign_ver, dis_ver = resolve_versions(
        OMI_CONF,
        args.tag,
        sign_version=args.sign_version,
        allow_higher_sign_version=args.allow_higher_sign_version,
    )

    if args.package_only:
        zip_path, bin_path = package_dev_ota(args.package_only, args.out, sign_ver, dis_ver)
    else:
        ncs_dir = find_ncs_dir(args.ncs)
        verify_ncs_revision(ncs_dir)
        toolchain_dir = find_toolchain_dir(args.toolchain)
        build_dir = (args.build_dir or (args.out / 'build')).expanduser().resolve()
        extra_conf = write_extra_conf(extra_conf_path(build_dir), sign_ver, dis_ver)
        cmd = build_west_command(build_dir, extra_conf, jobs=args.jobs, pristine=not args.no_pristine)
        if args.dry_run:
            print(f'base_version={base_ver} sign_version={sign_ver} dis_version={dis_ver}')
            print(f'extra_conf={extra_conf}')
            print(f'cwd={ncs_dir}')
            print('cmd=' + ' '.join(cmd))
            return 0
        subprocess.run(cmd, cwd=ncs_dir, env=build_env(ncs_dir, toolchain_dir), check=True)
        zip_path, bin_path = package_dev_ota(build_dir / 'dfu_application.zip', args.out, sign_ver, dis_ver)

    print(f'CV1 dev OTA ready (MCUboot header: {sign_ver}, BLE DIS: {dis_ver}):')
    for path in (zip_path, bin_path):
        print(f'  {path} ({path.stat().st_size} bytes) sha256={cv1_release.digest(path)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
