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
    code = {}
    for i in range(count):
        key, kind, flags, addr, offset, size = struct.unpack_from("<IIQQQQ", data, start + i * stride)
        if not flags & 4 or not size:
            continue
        name = data[strings + key : data.index(b"\0", strings + key)].decode("ascii")
        if kind != 1 or not name or name in code or size % 4 or offset + size > len(data):
            raise ValueError(f"invalid executable section {name!r}")
        code[name] = (addr, offset, size)
    if not code:
        raise ValueError("missing executable code")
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
    return sites


def check_sites(data: bytes, sections: dict, sites: list[tuple[int, int]], profile: dict) -> None:
    # An identical instruction count cannot certify that the feature test survived.
    # Bind the dispatch code, helpers and tables as well as the exact site map.
    fingerprint = hashlib.sha256()
    for pc, word in sites:
        fingerprint.update(struct.pack("<QI", pc, word))
        if (word & 0x3F200C00) != 0x38200000 and (word & 0x3FA07C00) != 0x08A07C00:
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
                    break
        else:
            raise ValueError(f"unguarded LSE at {pc:#x} ({word:08x})")
    if not sites and not profile:
        return
    if (
        profile.get("sha256") != hashlib.sha256(data).hexdigest()
        or profile.get("sites") != len(sites)
        or profile.get("sites_sha256") != fingerprint.hexdigest()
    ):
        sample = ", ".join(f"{pc:#x}" for pc, _ in sites[:4])
        raise ValueError(f"CPU dispatch requires review ({len(sites)} non-baseline sites, first {sample})")


def check_bundle(bundle: Path) -> None:
    verify_signature(bundle)
    tool = objdump()
    profiles = json.loads(PROFILES.read_text())
    errors = []
    with zipfile.ZipFile(bundle) as archive, tempfile.TemporaryDirectory() as tmp:
        names = [p for p in archive.namelist() if p.endswith(".so")]
        if len(names) != len(set(names)) or not REQUIRED.issubset(names):
            raise ValueError("duplicate libraries or incomplete ARM64 base module")
        library = Path(tmp) / "library.so"
        for name in sorted(names):
            with archive.open(name) as src:
                header = src.read(20)
                # Check AArch64 ELF payloads even in assets or feature modules.
                if "arm64-v8a" not in name.split("/") and header[18:20] != b"\xb7\x00":
                    continue
                data = header + src.read()
            try:
                sections = code_sections(data)
                library.write_bytes(data)
                sites = decode(tool, library, sections)
                if name == "base/lib/arm64-v8a/libapp.so":
                    metadata = dart_metadata(data, sections)
                    sites = [(pc, word) for pc, word in sites if pc not in metadata]
                check_sites(data, sections, sites, profiles.get(name, {}))
                print(f"ARM64 {name} sha256={hashlib.sha256(data).hexdigest()} reviewed_sites={len(sites)}", flush=True)
            except (ValueError, struct.error) as exc:
                errors.append(f"{name}: {exc}")
    if errors:
        raise ValueError("\n".join(errors))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("expected exactly one signed Android App Bundle")
    try:
        check_bundle(Path(sys.argv[1]))
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        sys.exit(f"ARM64 bundle check failed: {exc}")
