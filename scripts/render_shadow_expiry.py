#!/usr/bin/env python3
"""Generate the backend shadow table and workspace settlement dates from config/feature-flags.yaml.

usage: python3 scripts/render_shadow_expiry.py [--root ROOT]
Deterministic; scripts/check_feature_flag_registry.py fails when the committed table drifts.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from feature_flag_registry import (
    ROOT,
    SETTLEMENT_PATH,
    SHADOW_EXPIRY_PATH,
    load_registry,
    render_settlements,
    render_shadow_expiry,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.root.resolve()
    target = root / SHADOW_EXPIRY_PATH
    registry = load_registry(root / "config/feature-flags.yaml")
    (root / SETTLEMENT_PATH).write_text(render_settlements(registry), encoding="utf-8")
    target.write_text(render_shadow_expiry(registry, root), encoding="utf-8")
    print(f"wrote {target.relative_to(root)} and {SETTLEMENT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
