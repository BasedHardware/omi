import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import check_backend_test_imports_prod as check


class BackendTestImports(unittest.TestCase):
    def test_local_endpoint_copy_and_baseline_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            test = root / "backend/tests/unit/test_file_upload_endpoint_security.py"
            test.parent.mkdir(parents=True)
            test.write_text(
                "from unittest.mock import Mock\n"
                "# from routers import chat\n"
                "def simulate_upload_endpoint(file):\n"
                "    return file.size <= 1024\n"
                "def test_upload():\n"
                "    assert simulate_upload_endpoint(Mock(size=1))\n"
            )
            baseline = root / "baseline.txt"
            baseline.write_text("")
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(check.main(root, baseline), 1)
                self.assertEqual(
                    errors.getvalue(),
                    f"fake-unit-test: {test.relative_to(root)} imports no production module. "
                    "Import and test real production code instead of a local copy.\n",
                )
                baseline.write_text(test.name + "\n")
                self.assertEqual(check.main(root, baseline), 0)
                test.write_text("def test_upload():\n    import os, routers.chat as chat\n")
                self.assertEqual(check.main(root, baseline), 1)
                baseline.write_text("")
                self.assertEqual(check.main(root, baseline), 0)

    def test_real_unit_tests(self):
        unit = check.ROOT / "backend/tests/unit"
        for name in ("test_listen_pipeline.py", "test_pusher_readiness_drain.py"):
            self.assertTrue(check.imports_production((unit / name).read_bytes(), name))

    def test_current_tree(self):
        self.assertEqual(check.main(), 0)


if __name__ == "__main__":
    unittest.main()
