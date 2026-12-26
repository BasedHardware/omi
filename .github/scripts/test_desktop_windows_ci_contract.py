#!/usr/bin/env python3
"""Workflow contract for the Windows and Linux Electron package smoke tests.

Source inspection is intentional: retry ownership lives in GitHub workflow
syntax and cannot be exercised by a product unit test. This guard would have
caught the transient Electron download failure in PR #11447.
"""

from pathlib import Path
import re
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github/workflows/desktop-windows-ci.yml"


class DesktopWindowsCIContractTests(unittest.TestCase):
    def test_windows_launches_packaged_app_before_upload(self):
        # #10738 / #10849: a missing runtime dependency broke startup after update.
        workflow = WORKFLOW.read_text(encoding="utf-8")
        windows = workflow.split("  build-windows:", 1)[1].split("  build-linux:", 1)[0]
        launch = "./scripts/check-packaged-login.ps1"
        self.assertTrue((REPO_ROOT / "desktop/windows" / launch).is_file())
        build = windows.index("run: pnpm run build:win\n")
        unpacked = windows.index(f"run: {launch}\n")
        installed = windows.index(f"run: {launch} -Installed\n")
        self.assertLess(build, unpacked)
        self.assertLess(unpacked, installed)
        upgrade = windows.index(f"{launch} -Upgrade\n")
        self.assertLess(installed, upgrade)
        self.assertLess(upgrade, windows.index("uses: actions/upload-artifact@"))
        self.assertIn("fetch-depth: 2", windows[:build])
        self.assertIn("git diff --quiet HEAD^1 HEAD", windows[installed:upgrade])
        self.assertIn("scripts/check-upgrade-profile.py", windows[installed:upgrade])
        for step in windows.split("- name: "):
            if launch in step:
                self.assertIn("shell: powershell", step)
                self.assertIn("timeout-minutes:", step)
                self.assertNotIn("continue-on-error", step)

    def test_linux_full_install_retries_transient_postinstall_downloads(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        linux_job = workflow.split("  build-linux:", 1)[1]
        install_step = linux_job.split("- name: Install dependencies", 1)[1].split(
            "- name: Build Linux packages", 1
        )[0]

        self.assertIn("for attempt in 1 2 3", install_step)
        self.assertEqual(install_step.count("pnpm install --frozen-lockfile"), 1)
        self.assertRegex(install_step, re.compile(r'if \[ "\$attempt" -eq 3 \]; then\s+exit 1'))


if __name__ == "__main__":
    unittest.main()
