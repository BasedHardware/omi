"""Materialize the native attempt-isolation patch in the app build directory."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def prepare(source: Path, platform: str) -> Path:
    if platform not in {"android", "ios"}:
        raise ValueError("expected android or ios")
    patch = Path(__file__).with_name(f"mcumgr-attempt-{platform}.patch")
    if "version: 0.4.2" not in (source / "pubspec.yaml").read_text().splitlines():
        raise ValueError("expected mcumgr_flutter 0.4.2")
    root = patch.parent.parent / ".dart_tool" / "native-patches"
    root.mkdir(parents=True, exist_ok=True)
    target = root / (platform + "-" + hashlib.sha256(Path(__file__).read_bytes() + patch.read_bytes()).hexdigest()[:16])
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            package = Path(tmp) / "mcumgr_flutter"
            shutil.copytree(source / platform, package / platform, ignore=shutil.ignore_patterns("build", ".gradle"))
            if platform == "android":
                shutil.copytree(source / "lib" / "proto", package / "lib" / "proto")
            shutil.copy(source / "LICENSE", package)
            subprocess.run(["patch", "-s", "--batch", "-p1", "-i", str(patch.resolve())], cwd=package, check=True)
            try:
                package.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    return target


if __name__ == "__main__":
    print(prepare(Path(sys.argv[1]), sys.argv[2]))
