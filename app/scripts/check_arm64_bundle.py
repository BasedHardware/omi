#!/usr/bin/env python3
"""Check the signed Android App Bundle with the release NDK's Armv8-A decoder."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

NDK = "28.2.13676358"
BASELINE = ("--mcpu=generic", "--mattr=+v8a,-lse,-crc,-crypto,-aes,-sha2")
PROFILES = Path(__file__).with_name("arm64_dispatch.json")
REQUIRED = {"base/lib/arm64-v8a/" + name for name in ("libapp.so", "libflutter.so", "libwhisper.so")}


def objdump() -> Path:
    sdk = os.getenv("ANDROID_HOME") or os.environ["ANDROID_SDK_ROOT"]
    tools = list((Path(sdk) / "ndk" / NDK / "toolchains/llvm/prebuilt").glob("*/bin/llvm-objdump"))
    if len(tools) != 1:
        raise ValueError(f"expected one llvm-objdump from Android NDK {NDK}")
    return tools[0]


def verify_signature(bundle: Path) -> None:
    result = subprocess.run(
        ["jarsigner", "-J-Duser.language=en", "-verify", str(bundle)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=True,
    )
    if b"jar verified." not in result.stdout.splitlines() or b"unsigned entries" in result.stdout:
        raise ValueError("expected a fully signed AAB")


def code_sections(data: bytes) -> dict[str, tuple[int, int, int]]:
    # Only ELF64 little-endian AArch64 shared libraries. Read section names from
    # the string table so even executable sections outside .text get decoded.
    if data[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<HH", data, 16) != (3, 183):
        raise ValueError("expected ELF64 AArch64 shared object")
    start = struct.unpack_from("<Q", data, 40)[0]
    stride, count, index = struct.unpack_from("<HHH", data, 58)
    if stride != 64 or not 0 < index < count or start + count * stride > len(data):
        raise ValueError("missing ELF section table")
    strings = struct.unpack_from("<Q", data, start + stride * index + 24)[0]
    phoff = struct.unpack_from("<Q", data, 32)[0]
    phsize, phnum = struct.unpack_from("<HH", data, 54)
    if phsize != 56 or not phnum or phoff + phnum * phsize > len(data):
        raise ValueError("invalid program headers")
    covered = [(0, 64), (phoff, phoff + phsize * phnum)]
    code = {}
    for i in range(count):
        key, kind, flags, addr, offset, size = struct.unpack_from("<IIQQQQ", data, start + i * stride)
        # RX segments may also map ELF tables, constants and unwind data.
        if flags & 2 and kind != 8 and size:  # SHF_ALLOC, excluding SHT_NOBITS
            if offset + size > len(data):
                raise ValueError("truncated allocated section")
            covered.append((offset, offset + size))
        if not flags & 4 or not size:
            continue
        name = data[strings + key : data.index(b"\0", strings + key)].decode("ascii")
        if kind != 1 or not name or name in code or size % 4 or offset + size > len(data):
            raise ValueError(f"invalid executable section {name!r}")
        code[name] = (addr, offset, size)
    if not code:
        raise ValueError("missing executable code")
    executable = False
    for i in range(phnum):
        kind, flags, offset, _, _, size = struct.unpack_from("<IIQQQQ", data, phoff + i * phsize)
        if kind != 1 or not flags & 1:
            continue
        executable = True
        end = offset + size
        if end > len(data):
            raise ValueError("truncated executable segment")
        cursor = offset
        for lo, hi in sorted(covered + [(end, end)]):
            if lo > end:
                break
            if cursor < lo and any(data[cursor:lo]):
                raise ValueError("unclassified bytes in executable segment")
            cursor = max(cursor, hi)
    if not executable:
        raise ValueError("no executable load segment")
    return code


def dart_metadata(data: bytes, sections: dict) -> set[int]:
    # The AOT ELF describes both instruction images as OBJECT. Decode through
    # those symbols, but distinguish the two 128-byte image headers from code.
    if not all(tag in data for tag in (b"_kDartVmSnapshotInstructions\0", b"_kDartIsolateSnapshotInstructions\0")):
        return set()
    addr, offset, size = sections[".text"]
    pos = 0
    metadata = set()
    for i in range(2):
        header = struct.unpack_from("<16Q", data, offset + pos)
        length = header[0]
        if not (
            header[1:9] == (64, 0, 0, 0, 0, 0, 0, 0x15030)
            and length >= 128
            and pos + length <= size
            and 0 <= length - 128 - header[9] < 16
            and header[11] == addr + pos
            and header[13:] == (0, 0, 0)
        ):
            raise ValueError("unrecognized Dart instructions header")
        metadata.update(range(addr + pos, addr + pos + 128, 4))
        pos += length
        if i == 0:
            pos = (pos + 63) & ~63
    if pos != size:
        raise ValueError("unexpected Dart snapshot size")
    return metadata


# LLVM recognizes or generically prints SYS/MRS/MSR even without the feature.
# Permit the Armv8.0 EL0 subset used here. HINT aliases (including BTI and
# PACIASP) execute as hints on older cores. CPU ID reads still need review.
BASE_SYSTEM = {
    0xD53BD040,
    0xD53B0020,
    0xD53BE040,  # TPIDR_EL0, CTR_EL0, CNTVCT_EL0
    0xD53B4200,
    0xD51B4200,
    0xD53B4400,
    0xD51B4400,
    0xD53B4420,
    0xD51B4420,  # NZCV, FPCR, FPSR
    0xD50B7520,
    0xD50B7B20,  # IC IVAU, DC CVAU
}


def system_sites(data: bytes, sections: dict) -> set[tuple[int, int]]:
    sites = set()
    for addr, offset, size in sections.values():
        for i, (word,) in enumerate(struct.iter_unpack("<I", memoryview(data)[offset : offset + size])):
            if word >> 22 != 0x354:
                continue
            if word & ~31 in BASE_SYSTEM or word & 0xFFFFF01F == 0xD503201F:
                continue
            if word & 0xFFFFF0FF in (0xD503305F, 0xD503309F, 0xD50330BF, 0xD50330DF):  # CLREX, DSB, DMB, ISB
                continue
            sites.add((addr + 4 * i, word))
    return sites


def decode(tool: Path, library: Path, sections: dict) -> list[tuple[int, int]]:
    # -D forces decoding through mapping symbols, -z includes zero-filled lines.
    args = [tool, "-Dz", "--no-show-raw-insn", *BASELINE, *(f"--section={name}" for name in sections), library]
    sites = []
    data = library.read_bytes()
    expected = sum(size for _, _, size in sections.values()) // 4
    decoded = 0
    with tempfile.TemporaryFile() as errors, subprocess.Popen(args, stdout=subprocess.PIPE, stderr=errors) as process:
        for line in process.stdout:
            if b"\t" not in line or b": " not in line:
                continue
            decoded += 1
            if b"<unknown>" in line:
                pc = int(line.split(b":", 1)[0], 16)
                for addr, offset, size in sections.values():
                    if addr <= pc < addr + size:
                        sites.append((pc, struct.unpack_from("<I", data, offset + pc - addr)[0]))
                        break
                else:
                    raise ValueError("unexpected instruction address")
        if process.wait() or errors.tell():
            errors.seek(0)
            raise ValueError("ARM64 decoder failed: " + errors.read(300).decode(errors="replace"))
    if decoded != expected:
        raise ValueError(f"incomplete ARM64 decode ({decoded}/{expected} instructions)")
    return sorted(system_sites(data, sections).union(sites))


def feature_byte(pc: int, page: int, load: int) -> str:
    # Resolve ADRP + LDRB to the byte written by the HWCAP_ATOMICS initializer.
    delta = ((page >> 29) & 3) | ((page >> 3) & 0x1FFFFC)
    if delta & (1 << 20):
        delta -= 1 << 21
    return hex((pc & ~4095) + (delta << 12) + ((load >> 10) & 4095))


def is_lse(word: int) -> bool:
    # Atomic RMW and SWP, CAS, CASP. LDAPR and LS64 require separate review.
    return (
        (word & 0x3F200C00 == 0x38200000 and (word >> 12) & 15 <= 8)
        or word & 0x3FA07C00 == 0x08A07C00
        or word & 0xBFA07C00 == 0x08207C00
    )


def check_sites(data: bytes, sections: dict, sites: list[tuple[int, int]], profile: dict) -> None:
    # An identical instruction count cannot certify that the feature test survived.
    # Bind the dispatch code, helpers and tables as well as the exact site map.
    fingerprint = hashlib.sha256()
    bad_lse = []
    unknown_flag = []
    for pc, word in sites:
        fingerprint.update(struct.pack("<QI", pc, word))
        if not is_lse(word):
            continue
        # compiler-rt outlined LSE helpers: load feature byte, skip the atomic
        # and RET when zero, then use the exclusive-load implementation.
        for addr, offset, size in sections.values():
            if addr + 12 <= pc and pc + 16 <= addr + size:
                page, load, skip, op, ret, _, fallback = struct.unpack_from("<7I", data, offset + pc - addr - 12)
                if (
                    page & 0x9F00001F == 0x90000010
                    and load & 0xFFC003FF == 0x39400210
                    and skip == 0x34000070
                    and op == word
                    and ret == 0xD65F03C0
                    and fallback & 0x3FFF7C00 == 0x085F7C00
                ):
                    if feature_byte(pc - 12, page, load) != profile.get("lse_feature_byte"):
                        unknown_flag.append(hex(pc))
                    break
        else:
            bad_lse.append(hex(pc))
    if bad_lse:
        raise ValueError(
            f"unguarded LSE atomic at {', '.join(bad_lse[:20])}. Older phones can crash here. "
            "Rebuild for Armv8-A with outlined atomics and a baseline fallback. A hash alone cannot fix this."
        )
    if not sites and not profile:
        return
    if (
        unknown_flag
        or profile.get("sha256") != hashlib.sha256(data).hexdigest()
        or profile.get("sites") != len(sites)
        or profile.get("sites_sha256") != fingerprint.hexdigest()
    ):
        if not sites:
            raise ValueError(
                "incomplete scan. The decoder missed previously reviewed instructions. Check the NDK version."
            )
        sample = ", ".join(unknown_flag[:4]) or ", ".join(f"{pc:#x}" for pc, _ in sites[:4])
        reason = "unverified LSE feature byte" if unknown_flag else "unverified optional instructions"
        raise ValueError(
            f"CPU dispatch requires review ({reason} at {sample}). "
            "Prove the CPU check and Armv8-A fallback for every site in this binary, replay on baseline hardware, "
            "then submit the library SHA-256 and site map in app/scripts/arm64_dispatch.json for independent review."
        )


def check_bundle(bundle: Path) -> None:
    verify_signature(bundle)
    tool = objdump()
    profiles = json.loads(PROFILES.read_text())
    errors = []
    baseline_only = []
    with zipfile.ZipFile(bundle) as archive, tempfile.TemporaryDirectory() as tmp:
        # Debug symbols in BUNDLE-METADATA are not installed on the device.
        names = [p for p in archive.namelist() if not p.endswith("/") and not p.startswith("BUNDLE-METADATA/")]
        if len(names) != len(set(names)) or not REQUIRED.issubset(names):
            raise ValueError("duplicate libraries or incomplete ARM64 base module")
        library = Path(tmp) / "library.so"
        for name in sorted(names):
            with archive.open(name) as src:
                header = src.read(20)
                # Check AArch64 ELF payloads even in assets or feature modules.
                native_path = "arm64-v8a" in name.split("/") and name.endswith(".so")
                if not native_path and not (header.startswith(b"\x7fELF") and header[18:20] == b"\xb7\x00"):
                    continue
                data = header + src.read()
            try:
                sections = code_sections(data)
                library.write_bytes(data)
                sites = decode(tool, library, sections)
                if name == "base/lib/arm64-v8a/libapp.so":
                    metadata = dart_metadata(data, sections)
                    sites = [(pc, word) for pc, word in sites if pc not in metadata]
                digest = hashlib.sha256(data).hexdigest()
                variants = profiles.get(name, [])
                profile = next((p for p in variants if p["sha256"] == digest), {})
                check_sites(data, sections, sites, profile)
                if not profile:
                    baseline_only.append(name)
                print(f"ARM64 {name} sha256={digest} reviewed_sites={len(sites)}", flush=True)
            except (ValueError, struct.error) as exc:
                errors.append(f"{name}: {exc}")
    if baseline_only:
        print(
            "Warning: unknown SHA-256 with no optional ARM64 instructions. Continuing for " + ", ".join(baseline_only)
        )
    if errors:
        raise ValueError("\n".join(errors))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("expected exactly one signed Android App Bundle")
    try:
        check_bundle(Path(sys.argv[1]))
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        sys.exit(
            f"ARM64 bundle check failed: {exc}\nOwner: Android release team. Fix the reported issue and rerun on the signed AAB."
        )
