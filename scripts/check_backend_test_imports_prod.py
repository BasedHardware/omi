"""Require direct production imports in new top-level backend unit tests."""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).with_name("backend_test_imports_prod_baseline.txt")
PRODUCTION = set(
    "routers utils database services models config dependencies pusher main app_roles llm_gateway omi_logging scripts charts".split()
)


def imports_production(source, filename):
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] in PRODUCTION for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            if node.module.split(".")[0] in PRODUCTION:
                return True
    return False


def missing_imports(root):
    return {
        file.name
        for file in (root / "backend/tests/unit").glob("test_*.py")
        if not imports_production(file.read_bytes(), str(file))
    }


def main(root=ROOT, baseline=BASELINE):
    allowed = set(baseline.read_text().splitlines())
    missing = missing_imports(root)
    for name in sorted(missing - allowed):
        print(
            f"fake-unit-test: backend/tests/unit/{name} imports no production module. "
            "Import and test real production code instead of a local copy.",
            file=sys.stderr,
        )
    for name in sorted(allowed - missing):
        print(f"Remove {name} from {baseline.name}", file=sys.stderr)
    return int(missing != allowed)


if __name__ == "__main__":
    sys.exit(main())
