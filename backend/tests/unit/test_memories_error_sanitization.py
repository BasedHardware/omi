import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
MEMORIES_ROUTER_FILE = BACKEND_DIR / "routers" / "memories.py"


class MemoriesErrorSanitizationTests(unittest.TestCase):
    def test_no_raw_str_exc_in_memories_router(self):
        target_path = MEMORIES_ROUTER_FILE
        if not target_path.exists():
            target_path = Path(__file__).resolve().parents[1] / "routers" / "memories.py"
        if not target_path.exists():
            target_path = Path(__file__).resolve().parents[0] / "memories.py"
        if not target_path.exists():
            target_path = Path.cwd() / "backend" / "routers" / "memories.py"
        if not target_path.exists():
            target_path = Path.cwd() / "memories.py"
        source = target_path.read_text(encoding="utf-8")

        self.assertNotIn("detail=str(exc)", source)
        self.assertNotIn("detail=str(e)", source)


if __name__ == "__main__":
    unittest.main()
