"""Production images must build from digest-pinned bases and verify the CUDA package they install."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/scripts"))
from role_images import DEFAULT_PYTHON_BASE  # noqa: E402

PYTHON_DOCKERFILES = (
    "backend/Dockerfile", "backend/Dockerfile.roles", "backend/Dockerfile.desktop_backend",
    "backend/pusher/Dockerfile", "plugins/Dockerfile", "backend/modal/Dockerfile", "backend/diarizer/Dockerfile",
)


def bases(text: str) -> set[str]:
    """External images a Dockerfile builds from, with ARG defaults expanded."""
    arguments = dict(re.findall(r"^ARG (\w+)=(\S+)$", text, re.M))
    stages = set(re.findall(r"^FROM \S+ AS (\S+)$", text, re.M))
    return {re.sub(r"\$\{(\w+)\}", lambda m: arguments[m.group(1)], base)
            for base in re.findall(r"^FROM (\S+)", text, re.M) if base not in stages}


class DockerBasePinTests(unittest.TestCase):
    def test_bases_are_pinned_by_digest(self):
        self.assertRegex(DEFAULT_PYTHON_BASE, r"@sha256:[0-9a-f]{64}$")
        for name in PYTHON_DOCKERFILES:
            self.assertEqual(bases((ROOT / name).read_text()), {DEFAULT_PYTHON_BASE}, name)
        (nemo,) = bases((ROOT / "backend/parakeet/Dockerfile").read_text())
        self.assertRegex(nemo, r"^nvcr\.io/nvidia/nemo:\S+@sha256:[0-9a-f]{64}$")

    def test_deploy_workflows_build_on_the_same_python_base(self):
        for name in ("gcp_backend", "gcp_llm_gateway", "gcp_plugins", "gcp_models", "gcp_diarizer"):
            text = (ROOT / f".github/workflows/{name}.yml").read_text()
            named = set(re.findall(r"gcr\.io/based-hardware-dev/python:[^\s\")]+", text))
            self.assertEqual(named, {DEFAULT_PYTHON_BASE}, name)

    def test_cuda_package_is_verified_before_it_is_installed(self):
        for name in ("backend/modal/Dockerfile", "backend/diarizer/Dockerfile"):
            text = (ROOT / name).read_text()
            package = re.search(r"wget https://developer\.download\.nvidia\.com/\S+/(\S+\.deb)", text)
            check = re.search(r'echo "[0-9a-f]{64}  (\S+)" \| sha256sum -c - && \\\n', text)
            self.assertTrue(package and check, name)
            self.assertEqual(package.group(1), check.group(1))
            self.assertLess(package.end(), check.start())
            self.assertLess(check.start(), text.index(f"dpkg -i {package.group(1)}"))


if __name__ == "__main__":
    unittest.main()
