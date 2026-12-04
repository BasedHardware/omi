"""Pin the Gradle heap that prevents the observed hosted R8 compile OOM."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class AndroidGradleHeapTests(unittest.TestCase):
    def test_r8_heap_covers_the_observed_compile_smoke_oom(self) -> None:
        properties = (ROOT / "app/android/gradle.properties").read_text(encoding="utf-8")
        jvm_args = None
        for line in properties.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "!")):
                continue
            match = re.match(r"^org\.gradle\.jvmargs(?:\s*[=:]\s*|\s+)(.*)$", stripped)
            if match:
                jvm_args = match.group(1)

        self.assertIsNotNone(jvm_args, "Gradle needs an active org.gradle.jvmargs property")
        heaps = re.findall(r"(?<!\S)-Xmx(\d+)([kKmMgG]?)", jvm_args or "")
        self.assertTrue(heaps, "org.gradle.jvmargs must set an active -Xmx value")
        amount, unit = heaps[-1]
        factors = {"": 1 / (1024 * 1024), "k": 1 / 1024, "m": 1, "g": 1024}
        heap_mib = int(amount) * factors[unit.lower()]
        self.assertGreaterEqual(heap_mib, 6144, "R8 compile jobs need at least 6 GiB of Gradle heap")


if __name__ == "__main__":
    unittest.main()
