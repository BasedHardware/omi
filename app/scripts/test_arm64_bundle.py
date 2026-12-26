"""Regression and publication-order tests for the Android baseline-CPU gate."""

import hashlib
import io
import os
import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


import check_arm64_bundle as gate

ROOT = Path(__file__).resolve().parents[2]
# 1877 libwhisper.so at 0xbd924, LDADDAL w20, w8, [x22].
BAD = 0xB8F402C8
# Outline helper from the fixed library at 0x727d4.
OUTLINE = (0xF00003D0, 0x3967C210, 0x34000070, 0xB8E00020, 0xD65F03C0, 0x2A0003F0, 0x885FFC20)


def profile(data, word):
    return dict(
        sha256=hashlib.sha256(data).hexdigest(),
        sites=1,
        lse_feature_byte="0x7b9f0",
        sites_sha256=hashlib.sha256(struct.pack("<QI", 12, word)).hexdigest(),
    )


def fixture(words):
    # One executable PT_LOAD and an executable section outside .text.
    header = bytearray(64 + 56 + 3 * 64)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<HHI", header, 16, 3, 183, 1)
    struct.pack_into("<QQ", header, 32, 64, 120)
    struct.pack_into("<HHH", header, 52, 64, 56, 1)
    struct.pack_into("<IIQQQQQQ", header, 64, 1, 5, 352, 0, 0, 4 * len(words), 4 * len(words), 4)
    struct.pack_into("<HHH", header, 58, 64, 3, 1)
    names = b"\x00.shstrtab\x00.extra\x00"
    struct.pack_into("<IIQQQQ", header, 184, 1, 3, 0, 0, len(header), len(names))
    struct.pack_into("<IIQQQQ", header, 248, 11, 1, 6, 0, 352, len(words) * 4)
    return (header + names).ljust(352, b"\0") + struct.pack(f"<{len(words)}I", *words)


class CpuTests(unittest.TestCase):
    def test_1877_inline_atomic_and_broken_outline_always_stop(self):
        for i, word in [(1, 0x3967C610), (2, 0xF9000FE8), (2, 0x34000050), (4, 0), (6, 0)]:
            words = list(OUTLINE)
            words[i] = word
            if i == 2 and word == 0xF9000FE8:
                words[3] = BAD
            data = struct.pack("<7I", *words)
            reason = "unverified LSE feature byte" if i == 1 else "unguarded LSE"
            with self.subTest(i=i, word=word), self.assertRaisesRegex(ValueError, reason):
                gate.check_sites(data, {".text": (0, 0, len(data))}, [(12, words[3])], profile(data, words[3]))

    def test_profile_pins_dispatch_and_addresses_not_just_the_count(self):
        data = struct.pack("<7I", *OUTLINE)
        sections = {".text": (0, 0, len(data))}
        sites = [(12, OUTLINE[3])]
        known = profile(data, OUTLINE[3])
        gate.check_sites(data, sections, sites, known)
        with self.assertRaises(ValueError):
            gate.check_sites(data + b"changed caller", sections, sites, known)
        with self.assertRaises(ValueError):
            gate.check_sites(data, sections, [(8, 0x4E819401)], known)
        with self.assertRaises(ValueError):
            gate.check_sites(data, sections, [], known)

    def test_unknown_hash_only_warns_for_fully_decoded_baseline_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.aab"
            with zipfile.ZipFile(path, "w") as z:
                for name in gate.REQUIRED:
                    z.writestr(name, fixture([0xD503201F]))
                z.writestr("extra/lib/arm64-v8a/libnew.so", fixture([0xD503201F]))
            with patch.object(gate, "verify_signature"), patch.object(gate, "objdump"), patch.object(
                gate, "decode", return_value=[]
            ), patch.object(gate, "dart_metadata", return_value=set()), patch(
                "sys.stdout", new_callable=io.StringIO
            ) as out:
                gate.check_bundle(path)
            warning = next(line for line in out.getvalue().splitlines() if line.startswith("Warning:"))
            self.assertIn("libwhisper.so", warning)
            self.assertIn("libnew.so", warning)

    def test_unknown_outline_requires_evidence_and_names_the_profile(self):
        data = struct.pack("<7I", *OUTLINE)
        with self.assertRaisesRegex(
            ValueError, "unverified LSE feature byte.*fallback.*app/scripts/arm64_dispatch.json"
        ):
            gate.check_sites(data, {".text": (0, 0, len(data))}, [(12, OUTLINE[3])], {})

    def test_non_lse_extension_needs_review(self):
        for word in (0x4E819401, 0x4E400C00, 0x2598E3E0, 0xD9200820):
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, "CPU dispatch"):
                gate.check_sites(struct.pack("<I", word), {}, [(0, word)], {})

    def test_invalid_library_or_incomplete_decode_fails(self):
        for data in (b"", b"\x7fELF", fixture(OUTLINE)[:-1]):
            with self.assertRaises(ValueError):
                gate.code_sections(data)
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib.so"
            lib.write_bytes(fixture(OUTLINE))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                gate.decode(Path("/usr/bin/true"), lib, gate.code_sections(lib.read_bytes()))

    def test_dart_metadata_only_exempts_both_valid_headers(self):
        def image(vma):
            header = struct.pack("<16Q", 132, 64, 0, 0, 0, 0, 0, 0, 0x15030, 4, 512, vma, 0, 0, 0, 0)
            return header + struct.pack("<I", BAD)

        data = image(0).ljust(192, b"\0") + image(192)
        sections = {".text": (0, 0, len(data))}
        data += b"_kDartVmSnapshotInstructions\0_kDartIsolateSnapshotInstructions\0"
        metadata = gate.dart_metadata(data, sections)
        self.assertEqual(len(metadata), 64)
        self.assertTrue({128, 320}.isdisjoint(metadata))
        with self.assertRaises(ValueError):
            gate.dart_metadata(b"broken" + data[6:], sections)

    def test_executable_segment_gap(self):
        data = fixture([BAD])
        extended = bytearray(data + struct.pack("<I", BAD))
        struct.pack_into("<QQ", extended, 96, 8, 8)
        with self.assertRaisesRegex(ValueError, "unclassified"):
            gate.code_sections(extended)

    def test_lse_families(self):
        for word in (BAD, 0x48207C82, 0xC8A07C41, 0xF8208041):
            self.assertTrue(gate.is_lse(word))
        for word in (0xF8BFC001, 0xF83F9140):
            self.assertFalse(gate.is_lse(word))

    def test_real_ndk_baseline_when_installed(self):
        try:
            tool = gate.objdump()
        except (ValueError, KeyError):
            if os.environ.get("REQUIRE_ARM64_NDK") == "1":
                raise
            self.skipTest("release NDK not installed")
        words = [0xD503201F, BAD, 0x1AC34841, 0x4E284820, 0x4E819401, 0x4E400C00, 0x4E83A441, 0x2598E3E0, 0xD9200820]
        # SMSTART, RNDR, DIT, SSBS, TPIDR2, optional DC, SB, CFINV, AXFLAG, WFET and CASP.
        words.extend(
            [
                0xD503477F,
                0xD53B2401,
                0xD53B42A1,
                0xD53B42C1,
                0xD53BD0A1,
                0xD50B7C22,
                0xD50B7D22,
                0xD50B7462,
                0xD50330FF,
                0xD500401F,
                0xD500405F,
                0xD5031001,
                0x48207C82,
                0xD538062E,
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "other.so"
            lib.write_bytes(fixture(words))
            self.assertEqual(
                gate.decode(tool, lib, gate.code_sections(lib.read_bytes())),
                [(4 * i, w) for i, w in enumerate(words) if i],
            )

            data = lib.read_bytes()
            sections = gate.code_sections(data)
            with self.assertRaisesRegex(ValueError, "unguarded LSE.*0x4"):
                gate.check_sites(data, sections, gate.decode(tool, lib, sections), {})

    def test_incomplete_or_unsigned_bundle_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.aab"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("base/lib/arm64-v8a/libapp.so", fixture(OUTLINE))
            with patch.object(
                gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=b"jar is unsigned.")
            ):
                with self.assertRaisesRegex(ValueError, "signed"):
                    gate.verify_signature(path)
            with patch.object(gate, "verify_signature"), patch.object(gate, "objdump"):
                with self.assertRaisesRegex(ValueError, "incomplete ARM64"):
                    gate.check_bundle(path)

    def test_feature_module_and_asset_are_scanned_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.aab"
            with zipfile.ZipFile(path, "w") as z:
                for name in gate.REQUIRED:
                    z.writestr(name, fixture(OUTLINE))
                z.writestr("extra/lib/arm64-v8a/libother.so", fixture([BAD]))
                z.writestr("base/assets/plugin.so", fixture([BAD]))
                z.writestr("extra/assets/engine.so.1", fixture([BAD]))
                z.writestr("base/assets/payload", fixture([BAD]))
                z.writestr("base/assets/data.bin", b"ordinary asset")
                z.writestr(
                    "BUNDLE-METADATA/com.android.tools.build.debugsymbols/arm64-v8a/libapp.so.sym", fixture([BAD])
                )
                z.writestr("base/lib/x86/libother.so", b"other architecture")

            def decode(_, library, sections):
                return [(0, BAD)] if sections[".extra"][2] == 4 else []

            with patch.object(gate, "verify_signature"), patch.object(gate, "objdump"), patch.object(
                gate, "decode", side_effect=decode
            ) as decoder:
                with self.assertRaises(ValueError) as stop:
                    gate.check_bundle(path)
                self.assertIn("extra/lib/arm64-v8a/libother.so", str(stop.exception))
                self.assertIn("base/assets/plugin.so", str(stop.exception))
                self.assertIn("extra/assets/engine.so.1", str(stop.exception))
                self.assertIn("base/assets/payload", str(stop.exception))
                self.assertEqual(decoder.call_count, 7)


class Routes(unittest.TestCase):
    def test_gate_runs_after_signing_before_any_store_step_including_on_verification_runs(self):
        import yaml

        cm = yaml.safe_load((ROOT / "codemagic.yaml").read_text())["workflows"]["android-internal-auto"]["scripts"]

        def gha(workflow, job):
            return yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())["jobs"][job]["steps"]

        bundle = "build/app/outputs/bundle/prodRelease/*.aab"
        for steps, sign, target in [
            (cm, "Build AAB with Flutter", bundle),
            (gha("android_internal_build.yml", "build"), "Verify the upload certificate", bundle),
            (
                gha("android_resign_upload.yml", "resign"),
                "Erase the key file",
                "$RUNNER_TEMP/bundle/app-prod-release.aab",
            ),
        ]:
            names = [s.get("name", "") for s in steps]
            index = names.index("Check signed ARM64 libraries")
            self.assertLess(names.index(sign), index)
            self.assertLess(index, next(i for i, name in enumerate(names) if name.startswith("Publish to Google Play")))
            step = steps[index]
            self.assertFalse(set(step) - {"name", "script", "run"})
            command = step.get("script", step.get("run"))
            if steps is cm:
                for file in ("check_arm64_bundle.py", "arm64_dispatch.json"):
                    self.assertIn(f'git show "$CM_COMMIT:app/scripts/{file}" > "$check_dir/{file}"', command)
                self.assertIn('python3 "$check_dir/check_arm64_bundle.py"', command)
            elif target == bundle:
                pin = next(s for s in steps[:index] if "source pin" in s.get("name", ""))
                code = pin.get("script", pin.get("run"))
                self.assertLess(
                    code.index('cp scripts/check_arm64_bundle.py scripts/arm64_dispatch.json "$check_dir/"'),
                    code.index("bash scripts/checkout_release_source_pin.sh"),
                )
                self.assertIn('echo "ARM64_CHECK_DIR=$check_dir" >> "$GITHUB_ENV"', code)
                self.assertIn('python3 "$ARM64_CHECK_DIR/check_arm64_bundle.py"', command)
            else:
                self.assertIn("app/scripts/check_arm64_bundle.py", command)
            self.assertIn(target, command)
            self.assertNotIn("||", command)


if __name__ == "__main__":
    unittest.main()
