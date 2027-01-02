#!/usr/bin/env python3
"""Unit tests for omi/firmware/scripts/dev_ota.py (no NCS SDK required)."""

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

CI_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = CI_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(CI_DIR))

import cv1_release  # noqa: E402
import dev_ota  # noqa: E402


def make_mcuboot_image(ver, dis_str):
    major, minor, rev = (int(part) for part in ver.split('.'))
    header = struct.pack('<IIHHIIBBHI', 0x96F3B83D, 0, 32, 0, 64, 0, major, minor, rev, 0)
    payload = dis_str.encode('ascii') + b'\x00' + b'\xaa' * 64
    return header + payload


def make_sysbuild_zip(path, app_bytes, include_net=True):
    files = [
        {
            'type': 'application',
            'board': 'omi',
            'soc': 'nrf5340',
            'image_index': '0',
            'size': len(app_bytes),
            'file': 'omi.signed.bin',
        }
    ]
    net_bytes = b'\x55' * 32
    if include_net:
        files.append(
            {
                'type': 'application',
                'board': 'omi/nrf5340/cpunet',
                'soc': 'nrf5340',
                'image_index': '1',
                'size': len(net_bytes),
                'file': 'ipc_radio.bin',
            }
        )
    manifest = {'format-version': 1, 'time': 0, 'files': files, 'name': 'omi'}
    with zipfile.ZipFile(path, 'w') as zf:
        zf.writestr('omi.signed.bin', app_bytes)
        if include_net:
            zf.writestr('ipc_radio.bin', net_bytes)
        zf.writestr('manifest.json', json.dumps(manifest))


class DevOtaTests(unittest.TestCase):
    def _write_conf(self, tmpdir, ver='3.0.26'):
        conf = Path(tmpdir) / 'omi.conf'
        conf.write_text(
            f'CONFIG_BT_DIS_FW_REV_STR="{ver}"\n'
            f'CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION="{ver}"\n',
            encoding='utf-8',
        )
        return conf

    def test_ncs_revision_matches_ci_pin(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / 'nrf' / '.git').mkdir(parents=True)
            pin, = [line.split('=', 1)[1] for line in (CI_DIR / 'build-cv1.sh').read_text().splitlines()
                    if line.startswith('NCS_REVISION=')]
            with mock.patch.object(dev_ota.subprocess, 'check_output', return_value=pin + '\n') as git:
                dev_ota.verify_ncs_revision(root)
                git.assert_called_once_with(
                    ['git', '-C', str(root / 'nrf'), 'rev-parse', '--verify', 'HEAD'], text=True
                )

    def test_build_rejects_missing_or_wrong_nrf_before_output(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / 'zephyr').mkdir()
            args = ['--tag', 'test', '--out', str(root / 'out'), '--ncs', str(root)]
            with self.assertRaisesRegex(ValueError, 'Missing nRF Git checkout'):
                dev_ota.main(args)
            (root / 'nrf' / '.git').mkdir(parents=True)
            with mock.patch.object(dev_ota.subprocess, 'check_output', return_value='0' * 40):
                with self.assertRaisesRegex(ValueError, 'Wrong nRF revision'):
                    dev_ota.main(args)
            self.assertFalse((root / 'out').exists())

    def test_validate_tag_accepts_semver_build_identifiers(self):
        for tag in ('pr27714', 'exp1', 'a-b.2', 'A0'):
            self.assertEqual(dev_ota.validate_tag(tag), tag)

    def test_validate_tag_rejects_bad_tags(self):
        for bad in ('', '+pr1', 'has space', 'bad/slash', 'quote"here', 'a..b', 'x' * 33):
            with self.assertRaises(ValueError):
                dev_ota.validate_tag(bad)

    def test_resolve_versions_keeps_same_mcuboot_version_by_default(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            conf = self._write_conf(tmpdir, '3.0.26')
            base, sign, dis = dev_ota.resolve_versions(conf, 'pr27714')
            self.assertEqual((base, sign, dis), ('3.0.26', '3.0.26', '3.0.26+pr27714'))

    def test_resolve_versions_blocks_accidental_bump_without_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            conf = self._write_conf(tmpdir, '3.0.26')
            with self.assertRaisesRegex(ValueError, 'permanently raises the pendant OTA floor'):
                dev_ota.resolve_versions(conf, 'pr27714', sign_version='3.0.27')

            base, sign, dis = dev_ota.resolve_versions(
                conf, 'old26', sign_version='3.0.27', allow_higher_sign_version=True
            )
            self.assertEqual((base, sign, dis), ('3.0.26', '3.0.27', '3.0.27+old26'))

    def test_resolve_versions_rejects_emergency_revert_range(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            conf = self._write_conf(tmpdir, '3.0.26')
            with self.assertRaisesRegex(ValueError, '3.0.90-3.0.99 is reserved'):
                dev_ota.resolve_versions(
                    conf, 'rev', sign_version='3.0.91', allow_higher_sign_version=True
                )

    def test_write_extra_conf_does_not_touch_omi_conf_or_sit_inside_build_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            conf = self._write_conf(tmpdir, '3.0.26')
            before = conf.read_text(encoding='utf-8')
            build_dir = (Path(tmpdir) / 'build').resolve()
            extra = dev_ota.write_extra_conf(dev_ota.extra_conf_path(build_dir), '3.0.26', '3.0.26+exp1')
            self.assertFalse(extra.resolve().is_relative_to(build_dir))
            self.assertEqual(conf.read_text(encoding='utf-8'), before)
            self.assertEqual(
                extra.read_text(encoding='utf-8'),
                'CONFIG_BT_DIS_FW_REV_STR="3.0.26+exp1"\nCONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION="3.0.26"\n',
            )

    def test_package_dev_ota_strips_net_core_and_verifies_header_and_dis(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / 'dfu_application.zip'
            out = Path(tmpdir) / 'out'
            app = make_mcuboot_image('3.0.26', '3.0.26+pr27714')
            make_sysbuild_zip(src, app, include_net=True)

            zip_path, bin_path = dev_ota.package_dev_ota(src, out, '3.0.26', '3.0.26+pr27714')
            self.assertEqual(zip_path.name, 'Omi_CV1_OTA_v3.0.26+pr27714.zip')
            self.assertEqual(bin_path.read_bytes(), app)
            with zipfile.ZipFile(zip_path) as zf:
                self.assertEqual(set(zf.namelist()), {'manifest.json', 'omi.signed.bin'})
                manifest = cv1_release.ota_manifest(zf)
                self.assertEqual(len(manifest['files']), 1)
                self.assertEqual(manifest['files'][0]['image_index'], '0')

    def test_package_dev_ota_rejects_missing_dis_tag_or_mismatched_header(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / 'out'
            src_untagged = Path(tmpdir) / 'untagged.zip'
            make_sysbuild_zip(src_untagged, make_mcuboot_image('3.0.26', '3.0.26'))
            with self.assertRaisesRegex(ValueError, 'BLE DIS revision'):
                dev_ota.package_dev_ota(src_untagged, out, '3.0.26', '3.0.26+pr27714')

            src_bumped = Path(tmpdir) / 'bumped.zip'
            make_sysbuild_zip(src_bumped, make_mcuboot_image('3.0.27', '3.0.26+pr27714'))
            with self.assertRaisesRegex(ValueError, 'Signed MCUboot app version'):
                dev_ota.package_dev_ota(src_bumped, out, '3.0.26', '3.0.26+pr27714')

    def test_build_west_command_passes_image_scoped_extra_conf(self):
        cmd = dev_ota.build_west_command(Path('/tmp/b'), Path('/tmp/b/dev-ota.conf'), jobs=2)
        self.assertIn('--sysbuild', cmd)
        self.assertIn('-Domi_EXTRA_CONF_FILE=/tmp/b/dev-ota.conf', cmd)
        self.assertIn(f'-Domi_CONF_FILE={dev_ota.OMI_CONF}', cmd)


if __name__ == '__main__':
    unittest.main()
