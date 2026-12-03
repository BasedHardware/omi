"""Pin the Gradle heap that prevents the observed hosted R8 compile OOM."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class AndroidGradleHeapTests(unittest.TestCase):
    def test_r8_heap_covers_the_observed_compile_smoke_oom(self) -> None:
        properties = (ROOT / "app/android/gradle.properties").read_text(encoding="utf-8")
        self.assertIn("# Merge-group run 47101296070 exhausted the 5 GiB heap in :app:minifyDevDebugWithR8.", properties)
        self.assertIn("org.gradle.jvmargs=-Xmx6144M", properties)


if __name__ == "__main__":
    unittest.main()
