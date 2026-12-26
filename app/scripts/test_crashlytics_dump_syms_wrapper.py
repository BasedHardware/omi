import re
import subprocess
import zipfile
from pathlib import Path

import pytest

WRAPPER = Path(__file__).with_name("crashlytics_dump_syms_wrapper.sh")
SYMBOLS = b"MODULE Linux arm64 ABCD0 libtest.so\n"
FAKE = f"""#!/usr/bin/env python3
import os
import sys
assert sys.argv[1:] == ["/native/libtest.so"]
sys.stderr.buffer.write(b"x" * 262140 + b"END!")
sys.stdout.buffer.write({SYMBOLS!r})
sys.exit(int(os.environ.get("FAKE_RC", "0")))
"""


@pytest.fixture
def build(tmp_path, monkeypatch):
    fake = tmp_path / "fake"
    fake.write_text(FAKE)
    fake.chmod(0o700)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("CRASHLYTICS_DUMP_SYMS_REAL_BIN", str(fake))
    monkeypatch.setenv("CRASHLYTICS_DUMP_SYMS_LOG", str(tmp_path / "summary"))
    return tmp_path


def generate(binary, build):
    # Match BreakpadSymbolGenerator: wait before reading the stderr pipe.
    with (build / "symbols").open("wb") as out, subprocess.Popen(
        [binary, "/native/libtest.so"], stdout=out, stderr=subprocess.PIPE
    ) as process:
        try:
            rc = process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            raise
        return rc, process.stderr.read()


def test_unread_pipe(build):
    with pytest.raises(subprocess.TimeoutExpired):
        generate(build / "fake", build)
    print("RED direct dump_syms timed out after 2s with unread stderr")
    assert generate(WRAPPER, build) == (0, b"")
    assert (build / "symbols").read_bytes() == SYMBOLS
    assert re.fullmatch(
        r"\[dump_syms\] lib=libtest.so rc=0 elapsed=\d+s stderr_bytes=262144 mode=full\n",
        (build / "summary").read_text(),
    )
    assert {p.name for p in build.iterdir()} == {"fake", "symbols", "summary"}
    print("GREEN wrapper exited 0 within 2s, exact MODULE stdout, stderr_bytes=262144, no temp files")


def test_failure(build, monkeypatch):
    monkeypatch.setenv("FAKE_RC", "37")
    assert generate(WRAPPER, build) == (37, b"x" * 2044 + b"END!")
    assert "rc=37" in (build / "summary").read_text()
    assert not list(build.glob("dump_syms.stderr.*"))


def test_extract_pinned_jar(build, monkeypatch):
    monkeypatch.delenv("CRASHLYTICS_DUMP_SYMS_REAL_BIN")
    monkeypatch.setenv("GRADLE_USER_HOME", str(build))
    settings = (WRAPPER.parents[1] / "android/settings.gradle").read_text()
    pin = re.search(r'id "com\.google\.firebase\.crashlytics" version "([^"]+)"', settings)[1]
    cache = build / "caches/modules-2/files-2.1/com.google.firebase/firebase-crashlytics-buildtools"
    for version, binary in [(pin, FAKE), ("99.0.0", "#!/bin/sh\nexit 1\n")]:
        folder = cache / version / "hash"
        folder.mkdir(parents=True)
        with zipfile.ZipFile(folder / f"firebase-crashlytics-buildtools-{version}.jar", "w") as jar:
            jar.writestr("dump_syms/linux/dump_syms.bin", binary)
    assert generate(WRAPPER, build) == (0, b"")
    assert (build / "crashlytics-real-dump_syms.bin").read_text() == FAKE
    assert (build / "symbols").read_bytes() == SYMBOLS


@pytest.mark.parametrize(
    "lib, flags, mode",
    [
        ("libapp.so", ["-i"], "header-only"),
        ("libonnxruntime.so", [], "full"),
        ("libwhisper.so", [], "full"),
        ("libflutter.so", [], "full"),
    ],
)
def test_header_only_for_libapp(build, lib, flags, mode):
    header = f"MODULE Linux arm64 ABCD0 {lib}\nINFO CODE_ID ABCD\n"
    path = f"/native/{lib}"
    (build / "fake").write_text(f"""#!/usr/bin/env python3
import sys
assert sys.argv[1:] == {[*flags, path]!r}, sys.argv
sys.stdout.write({header!r})
""")
    result = subprocess.run([WRAPPER, path], capture_output=True, timeout=10)
    assert (result.returncode, result.stdout, result.stderr) == (0, header.encode(), b"")
    assert re.fullmatch(
        rf"\[dump_syms\] lib={re.escape(lib)} rc=0 elapsed=\d+s stderr_bytes=0 mode={mode}\n",
        (build / "summary").read_text(),
    )
