#!/usr/bin/env python3
"""Exercise the IPA verifier without Xcode, a signing identity or a network."""

import plistlib
import re
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

import verify_ios_system_imports as guard

ROOT = "Payload/Runner.app"
KIT = guard.framework("AccessorySetupKit")
FOUNDATION = guard.framework("Foundation")
INTENTS = guard.framework("AppIntents")


def binary(name, cmd=0xC):
    path = name.encode() + b"\0"
    path += b"\0" * (-len(path) % 8)
    command = struct.pack("<IIIIII", cmd, 24 + len(path), 24, 0, 0, 0) + path
    return struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(command), 0, 0) + command


def info(executable, minimum="15.1", platform="iPhoneOS"):
    return plistlib.dumps(
        dict(CFBundleExecutable=executable, MinimumOSVersion=minimum, CFBundleSupportedPlatforms=[platform])
    )


class VerifyImports(unittest.TestCase):
    def check(self, runner=binary(FOUNDATION), extra=None):
        with tempfile.TemporaryDirectory() as d:
            ipa = Path(d) / "export.ipa"
            with zipfile.ZipFile(ipa, "w") as archive:
                archive.writestr(ROOT + "/Info.plist", info("Runner"))
                archive.writestr(ROOT + "/Runner", runner)
                for path, data in (extra or {}).items():
                    archive.writestr(ROOT + "/" + path, data)
            guard.check_ipa(ipa)

    def test_runner_requires_ios18(self):
        for cmd in (0xC, 0x8000001F, 0x80000023, 0x20):
            with self.subTest(cmd=cmd), self.assertRaisesRegex(
                ValueError, "Runner.app/Runner.*requires iOS 18"
            ):
                self.check(binary(KIT, cmd))

    def test_weak_and_local_loads(self):
        self.check(
            binary(KIT, 0x80000018),
            {
                "Frameworks/local.dylib": binary("@rpath/Another.dylib"),
                "Frameworks/Another.dylib": binary(FOUNDATION),
            },
        )

    def test_unknown_strong_system_loads_need_review(self):
        for name in (
            guard.framework("UnknownKit"),
            "/usr/lib/libUnknown.dylib",
            "@rpath/AccessorySetupKit.framework/AccessorySetupKit",
            "@rpath/libswift_NewKit.dylib",
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unverified availability"):
                self.check(binary(name))

    def test_framework_cannot_raise_host_floor(self):
        path = "Frameworks/SDK.framework/"
        with self.assertRaisesRegex(ValueError, "SDK.framework/SDK.*requires iOS 16"):
            self.check(extra={path + "Info.plist": info("SDK", "17.0"), path + "SDK": binary(INTENTS)})

    def test_widget_uses_own_floor_and_checks_nested_framework(self):
        path = "PlugIns/Widget.appex/"
        widget = {path + "Info.plist": info("Widget", "16.0"), path + "Widget": binary(INTENTS)}
        self.check(extra=widget)
        with self.assertRaisesRegex(ValueError, "Widget.appex/Widget.*requires iOS 18"):
            self.check(extra={**widget, path + "Widget": binary(KIT)})
        nested = path + "Frameworks/Nested.framework/"
        with self.assertRaisesRegex(ValueError, "Nested.framework/Nested.*requires iOS 18"):
            self.check(
                extra={**widget, nested + "Info.plist": info("Nested"), nested + "Nested": binary(KIT)}
            )

    def test_watch_is_a_different_platform(self):
        self.check(
            extra={
                "Watch/Watch.app/Info.plist": info("Watch", "9.0", "WatchOS"),
                "Watch/Watch.app/Watch": binary(KIT),
            }
        )

    def test_required_in_second_slice(self):
        a, b = binary(FOUNDATION), binary(KIT)
        header = (
            struct.pack(">II", 0xCAFEBABE, 2)
            + struct.pack(">IIIII", 1, 0, 48, len(a), 0)
            + struct.pack(">IIIII", 2, 0, 48 + len(a), len(b), 0)
        )
        with self.assertRaisesRegex(ValueError, "requires iOS 18"):
            self.check(header + a + b)

    def test_missing_and_invalid_executables(self):
        for payload in (b"", binary(KIT)[:-4], struct.pack(">II", 0xCAFEBABE, 1)):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.check(payload)
        with self.assertRaisesRegex(ValueError, "missing or invalid bundle executables"):
            self.check(extra={"PlugIns/Widget.appex/Info.plist": info("Widget")})

    def test_ios_publishers_collect_only_verified_ipas(self):
        workflows = (Path(__file__).resolve().parents[2] / "codemagic.yaml").read_text()
        sections = re.split(r"^  ([-\w]+):\n", workflows, flags=re.MULTILINE)
        publishers = []
        for name, workflow in zip(sections[1::2], sections[2::2]):
            if (
                not name.startswith("ios-")
                or "app_store_connect:" not in workflow.partition("    publishing:")[2]
            ):
                continue
            publishers.append(name)
            scripts, artifacts = workflow.split("    artifacts:", 1)
            self.assertLess(
                scripts.rindex("flutter build ipa"),
                scripts.index('python3 scripts/verify_ios_system_imports.py "${ipas[@]}"'),
            )
            self.assertTrue(scripts.strip().endswith('mv "${ipas[@]}" build/ios/testflight/'))
            self.assertEqual(
                [x.strip() for x in artifacts.split("    publishing:")[0].splitlines() if ".ipa" in x],
                ["- build/ios/testflight/*.ipa"],
            )
        self.assertTrue({"ios-internal-auto", "ios-prod-testflight"}.issubset(publishers))


if __name__ == "__main__":
    unittest.main()
