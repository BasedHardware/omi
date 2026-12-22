#!/usr/bin/env python3
"""Diff-scoped guard: require a retention_class for every NEW Firestore collection or GCS prefix (Class 7).

Checks changed files under:
  - backend/database/**/*.py               -> Firestore .collection() / .collection_group() literals
  - backend/deploy/storage-lifecycle/**/*.json -> GCS prefix declarations

Any NEW collection literal or GCS prefix introduced relative to --base must be registered
in backend/config/storage_retention_registry.yaml with a valid retention_class:
  - user_data
  - internal_ttl:<Nd>   (positive integer days, e.g. internal_ttl:30d)
  - coldline:<Nd>       (positive integer days, e.g. coldline:60d)

Separately, every root collection named anywhere under backend/ must be declared with an ``owner``,
which says where an account id sits in it. The account wipe and its verifier read ``doc_id`` and
``field:<name>`` entries from this registry, so an undeclared collection cannot silently keep data.

Stdlib-only; no third-party dependencies.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

REGISTRY_REL = "backend/config/storage_retention_registry.yaml"
DATABASE_PREFIX = "backend/database/"
STORAGE_LIFECYCLE_PREFIX = "backend/deploy/storage-lifecycle/"

RETENTION_CLASS_RE = re.compile(r"^(?:user_data|internal_ttl:[1-9][0-9]*d|coldline:[1-9][0-9]*d)$")
COLLECTION_SEGMENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,80}$")
# doc_id / field:<name>: erased and verified from this registry. code: erased by dedicated wipe code.
# none: holds nothing about an account. unreviewed: predates the rule and may not be added.
OWNER_RE = re.compile(r"^(?:doc_id|field:[a-z_]+|code|none|unreviewed)$")
# A receiver that is a Firestore client, so the collection named on it is a root collection.
CLIENT_RECEIVER_RE = re.compile(r"(?:^|[._])(?:db|client|database|data_plane)(?:\([^()]*\))?$")
TREE_SKIP = {".venv", ".openapi-venv", "node_modules", "tests", "testing", "scripts", "__pycache__"}


def is_valid_retention_class(value: str) -> bool:
    return bool(RETENTION_CLASS_RE.fullmatch(value.strip()))


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def parse_registry_yaml(text: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Parse storage_retention_registry.yaml using stdlib only (supports JSON-flow and block mappings)."""
    sections: dict[str, dict[str, dict[str, Any]]] = {
        "firestore_collections": {},
        "gcs_prefixes": {},
    }
    current_section: str | None = None
    current_entry: str | None = None

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))

        if indent == 0:
            current_entry = None
            if stripped.endswith(":"):
                section_name = stripped[:-1].strip()
                if section_name in sections:
                    current_section = section_name
                else:
                    current_section = None
            else:
                current_section = None
            continue

        if current_section is None:
            continue

        if indent == 2:
            if ":" not in stripped:
                raise ValueError(f"{REGISTRY_REL}:{lineno}: expected 'name: ...' entry")
            key_raw, val_raw = stripped.split(":", 1)
            name = _strip_quotes(key_raw)
            val = val_raw.strip()
            if not val:
                sections[current_section][name] = {}
                current_entry = name
            elif val.startswith("{"):
                parsed = json.loads(val)
                if not isinstance(parsed, dict):
                    raise ValueError(f"{REGISTRY_REL}:{lineno}: expected mapping for {name!r}")
                sections[current_section][name] = parsed
                current_entry = None
            else:
                # Shorthand: `name: user_data`
                sections[current_section][name] = {"retention_class": _strip_quotes(val)}
                current_entry = None
            continue

        if indent >= 4 and current_entry is not None:
            if ":" not in stripped:
                raise ValueError(f"{REGISTRY_REL}:{lineno}: expected nested 'field: value'")
            field_raw, val_raw = stripped.split(":", 1)
            field_name = _strip_quotes(field_raw)
            val = val_raw.strip()
            if val.startswith(("{", "[", '"')) or val in ("true", "false", "null"):
                sections[current_section][current_entry][field_name] = json.loads(val)
            else:
                sections[current_section][current_entry][field_name] = _strip_quotes(val)

    return sections


def validate_registry(registry: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> list[str]:
    errors: list[str] = []
    for section in ("firestore_collections", "gcs_prefixes"):
        entries = registry.get(section) or {}
        for name, meta in sorted(entries.items()):
            if not isinstance(meta, Mapping):
                errors.append(f"{REGISTRY_REL}: {section}.{name} must be a mapping")
                continue
            rclass = str(meta.get("retention_class") or "").strip()
            if not is_valid_retention_class(rclass):
                errors.append(
                    f"{REGISTRY_REL}: {section}.{name!r} has invalid retention_class {rclass!r} "
                    "(expected user_data | internal_ttl:<Nd> | coldline:<Nd>)"
                )
    return errors


def _extract_collection_segments_from_literal(raw_path: str) -> set[str]:
    parts = [p for p in raw_path.strip("/").split("/") if p]
    if not parts:
        return set()
    # Firestore paths alternate collection/doc/collection/doc...
    out: set[str] = set()
    for idx in range(0, len(parts), 2):
        seg = parts[idx]
        if COLLECTION_SEGMENT_RE.fullmatch(seg):
            out.add(seg)
    return out


def _extract_collection_segments_from_fstring(
    node: ast.JoinedStr,
    module_constants: Mapping[str, str] | None = None,
) -> set[str]:
    # Rebuild slash-delimited segments, resolving module-level string constants and
    # marking other interpolated positions as dynamic.
    consts = module_constants or {}
    tokens: list[str] = []
    for part in node.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            tokens.append(part.value)
        elif (
            isinstance(part, ast.FormattedValue)
            and isinstance(part.value, ast.Name)
            and part.value.id in consts
        ):
            tokens.append(consts[part.value.id])
        else:
            tokens.append("{DYNAMIC}")
    joined = "".join(tokens).strip("/")
    if not joined:
        return set()
    parts = joined.split("/")
    out: set[str] = set()
    for idx in range(0, len(parts), 2):
        seg = parts[idx]
        if "{DYNAMIC}" not in seg and COLLECTION_SEGMENT_RE.fullmatch(seg):
            out.add(seg)
    return out


def extract_firestore_collections(source: str) -> set[str]:
    """Extract Firestore collection literal names from a Python source file."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()

    module_constants: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    module_constants[target.id] = stmt.value.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            module_constants[stmt.target.id] = stmt.value.value

    collections: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not (isinstance(node.func, ast.Attribute) and node.func.attr in ("collection", "collection_group")):
            continue
        if not node.args:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            collections.update(_extract_collection_segments_from_literal(arg.value))
        elif isinstance(arg, ast.Name) and arg.id in module_constants:
            collections.update(_extract_collection_segments_from_literal(module_constants[arg.id]))
        elif isinstance(arg, ast.JoinedStr):
            collections.update(_extract_collection_segments_from_fstring(arg, module_constants))
    return collections


def extract_root_collections(source: str) -> set[str]:
    """Collection names that ``source`` opens directly on a Firestore client."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    constants = {
        target.id: stmt.value.value
        for stmt in tree.body
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)
        for target in stmt.targets
        if isinstance(target, ast.Name)
    }
    found: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args):
            continue
        if node.func.attr not in ("collection", "document") or not CLIENT_RECEIVER_RE.search(
            ast.unparse(node.func.value)
        ):
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Name):
            raw = constants.get(arg.id, "")
        elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            raw = arg.value
        elif isinstance(arg, ast.JoinedStr):
            raw = "".join(
                (
                    str(part.value)
                    if isinstance(part, ast.Constant)
                    else constants.get(getattr(part.value, "id", ""), "{DYNAMIC}")
                )
                for part in arg.values
            )
        else:
            continue
        # In a full path only the first segment is a root collection.
        found.update(_extract_collection_segments_from_literal(raw.strip("/").split("/")[0]))
    return found


def root_collections_in_tree(root: Path) -> dict[str, str]:
    """Root collection name -> one backend file that opens it."""
    found: dict[str, str] = {}
    backend = root / "backend"
    for path in sorted(backend.rglob("*.py")):
        parts = path.relative_to(backend).parts
        if TREE_SKIP.intersection(parts) or parts[-1].startswith("test_"):
            continue
        for name in extract_root_collections(path.read_text(encoding="utf-8", errors="replace")):
            found.setdefault(name, path.relative_to(root).as_posix())
    return found


def check_owners(root: Path, registry: Mapping[str, Mapping[str, Any]], base_registry_text: str | None) -> list[str]:
    entries = registry.get("firestore_collections") or {}
    errors = [
        f"{where}: Firestore collection {name!r} needs an `owner` in {REGISTRY_REL} "
        "(doc_id | field:<name> | code | none)"
        for name, where in sorted(root_collections_in_tree(root).items())
        if not OWNER_RE.fullmatch(str((entries.get(name) or {}).get("owner") or ""))
    ]
    if base_registry_text is not None:
        before = parse_registry_yaml(base_registry_text)["firestore_collections"]
        # Only the change that introduces owners may record a backlog of unreviewed names.
        if any("owner" in meta for meta in before.values()):
            errors += [
                f"{REGISTRY_REL}: {name!r} may not be added as unreviewed"
                for name, meta in sorted(entries.items())
                if meta.get("owner") == "unreviewed" and (before.get(name) or {}).get("owner") != "unreviewed"
            ]
    return errors


def extract_gcs_prefixes(source: str) -> set[str]:
    """Extract non-empty GCS prefix strings from a storage-lifecycle JSON file."""
    try:
        data = json.loads(source)
    except ValueError:
        return set()
    if not isinstance(data, Mapping):
        return set()

    prefixes: set[str] = set()

    def add_prefix(raw: Any) -> None:
        if isinstance(raw, str):
            cleaned = raw.strip()
            if cleaned:
                prefixes.add(cleaned)

    def scan_rules(rules: Any) -> None:
        if not isinstance(rules, list):
            return
        for rule in rules:
            if not isinstance(rule, Mapping):
                continue
            cond = rule.get("condition")
            if isinstance(cond, Mapping):
                for p in cond.get("matchesPrefix") or ():
                    add_prefix(p)

    lifecycle = data.get("lifecycle")
    if isinstance(lifecycle, Mapping):
        scan_rules(lifecycle.get("rule"))
    scan_rules(data.get("rule"))

    buckets = data.get("buckets")
    if isinstance(buckets, Mapping):
        for bucket_cfg in buckets.values():
            if not isinstance(bucket_cfg, Mapping):
                continue
            for p in bucket_cfg.get("protected_prefixes") or ():
                add_prefix(p)
            ceiling = bucket_cfg.get("ceiling")
            if isinstance(ceiling, Mapping):
                for p in ceiling.get("retain_until_user_deletes") or ():
                    add_prefix(p)
                max_age = ceiling.get("max_age_days")
                if isinstance(max_age, Mapping):
                    for p in max_age.keys():
                        add_prefix(p)

    return prefixes


def is_database_source(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    if not (norm.startswith(DATABASE_PREFIX) and norm.endswith(".py")):
        return False
    parts = norm.split("/")
    if "tests" in parts or parts[-1].startswith("test_"):
        return False
    return True


def is_storage_lifecycle_json(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    return norm.startswith(STORAGE_LIFECYCLE_PREFIX) and norm.endswith(".json")


def _git_changed_files(root: Path, base: str, head: str) -> list[str]:
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", "--no-renames", f"{base}...{head}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def _git_ls_tree_blobs(root: Path, ref: str, prefix: str) -> dict[str, str]:
    """Read all tracked file contents under prefix at ref in two bounded git calls."""
    try:
        ls_res = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--full-tree", ref, "--", prefix],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if ls_res.returncode != 0:
            return {}
    except (OSError, subprocess.SubprocessError):
        return {}

    entries: list[tuple[str, str]] = []
    for line in ls_res.stdout.splitlines():
        if "\t" not in line:
            continue
        meta, rel = line.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 3 and parts[1] == "blob":
            entries.append((parts[2], rel))
    if not entries:
        return {}

    batch_input = "".join(f"{sha}\n" for sha, _ in entries).encode("utf-8")
    try:
        cat_res = subprocess.run(
            ["git", "-C", str(root), "cat-file", "--batch"],
            input=batch_input,
            capture_output=True,
            check=False,
            timeout=30,
        )
        if cat_res.returncode != 0:
            return {}
    except (OSError, subprocess.SubprocessError):
        return {}

    raw = cat_res.stdout
    pos = 0
    out: dict[str, str] = {}
    for _sha, rel in entries:
        nl = raw.find(b"\n", pos)
        if nl == -1:
            break
        header = raw[pos:nl].decode("utf-8", "replace").split()
        pos = nl + 1
        if len(header) >= 3 and header[1] == "blob":
            size = int(header[2])
            out[rel] = raw[pos : pos + size].decode("utf-8", "replace")
            pos += size + 1  # trailing newline after blob payload
    return out


def _base_wide_collections(root: Path, ref: str) -> set[str]:
    blobs = _git_ls_tree_blobs(root, ref, DATABASE_PREFIX)
    found: set[str] = set()
    for rel, text in blobs.items():
        if is_database_source(rel):
            found.update(extract_firestore_collections(text))
    return found


def _base_wide_gcs_prefixes(root: Path, ref: str) -> set[str]:
    blobs = _git_ls_tree_blobs(root, ref, STORAGE_LIFECYCLE_PREFIX)
    found: set[str] = set()
    for rel, text in blobs.items():
        if is_storage_lifecycle_json(rel):
            found.update(extract_gcs_prefixes(text))
    return found


def check_changes(
    root: Path,
    changed_files: list[str],
    *,
    base: str = "origin/main",
    registry_path: Path | None = None,
    base_reader=None,
    base_collections: set[str] | None = None,
    base_gcs_prefixes: set[str] | None = None,
) -> list[str]:
    reg_file = registry_path or (root / REGISTRY_REL)
    if not reg_file.is_file():
        return [f"missing storage retention registry: {REGISTRY_REL}"]

    try:
        registry = parse_registry_yaml(reg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"failed to parse {REGISTRY_REL}: {exc}"]

    errors = validate_registry(registry)

    normalized_changed = sorted({raw_rel.replace("\\", "/").lstrip("./") for raw_rel in changed_files})
    changed_db_files = [rel for rel in normalized_changed if is_database_source(rel) and (root / rel).is_file()]
    changed_lc_files = [rel for rel in normalized_changed if is_storage_lifecycle_json(rel) and (root / rel).is_file()]

    # Determine pre-existing collections/prefixes repo-wide at base so moving,
    # renaming, or reusing an existing unlisted collection stays grandfathered.
    existing_collections: set[str] | None = None
    if changed_db_files:
        if base_collections is not None:
            existing_collections = set(base_collections)
        elif base_reader is not None:
            existing_collections = set()
            for rel in changed_db_files:
                base_text = base_reader(rel)
                if base_text is not None:
                    existing_collections.update(extract_firestore_collections(base_text))
        else:
            existing_collections = _base_wide_collections(root, base)

    existing_prefixes: set[str] | None = None
    if changed_lc_files:
        if base_gcs_prefixes is not None:
            existing_prefixes = set(base_gcs_prefixes)
        elif base_reader is not None:
            existing_prefixes = set()
            for rel in changed_lc_files:
                base_text = base_reader(rel)
                if base_text is not None:
                    existing_prefixes.update(extract_gcs_prefixes(base_text))
        else:
            existing_prefixes = _base_wide_gcs_prefixes(root, base)

    for rel in changed_db_files:
        current = extract_firestore_collections((root / rel).read_text(encoding="utf-8"))
        added = sorted(current - (existing_collections or set()))
        for col in added:
            if col not in registry["firestore_collections"]:
                errors.append(
                    f"{rel}: new Firestore collection {col!r} is missing from {REGISTRY_REL} "
                    f'(add `  {col}: {{"retention_class": "user_data | internal_ttl:<Nd> | coldline:<Nd>", "notes": "..."}}` '
                    "under `firestore_collections:`)"
                )

    for rel in changed_lc_files:
        current = extract_gcs_prefixes((root / rel).read_text(encoding="utf-8"))
        added = sorted(current - (existing_prefixes or set()))
        for prefix in added:
            if prefix not in registry["gcs_prefixes"]:
                errors.append(
                    f"{rel}: new GCS prefix {prefix!r} is missing from {REGISTRY_REL} "
                    f'(add `  {prefix}: {{"retention_class": "user_data | internal_ttl:<Nd> | coldline:<Nd>", "notes": "..."}}` '
                    "under `gcs_prefixes:`)"
                )

    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changed-files", help="newline-separated file listing changed paths")
    parser.add_argument("--base", default="origin/main", help="git base ref for diff-scoped comparison")
    parser.add_argument("--head", default="HEAD", help="git head ref fallback when --changed-files omitted")
    parser.add_argument("--root", default="", help="repo root override (defaults to git root / script parent)")
    parser.add_argument("--registry", default="", help="override path to storage_retention_registry.yaml")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[2]
    reg_path = Path(args.registry).resolve() if args.registry else (root / REGISTRY_REL)

    if args.changed_files:
        cf_path = Path(args.changed_files)
        files = [line.strip() for line in cf_path.read_text(encoding="utf-8").splitlines() if line.strip()] if cf_path.is_file() else []
    else:
        files = _git_changed_files(root, args.base, args.head)

    errors = check_changes(root, files, base=args.base, registry_path=reg_path)
    if reg_path.is_file() and (root / "backend").is_dir():
        base_blobs = _git_ls_tree_blobs(root, args.base, REGISTRY_REL)
        registry = parse_registry_yaml(reg_path.read_text(encoding="utf-8"))
        errors += check_owners(root, registry, base_blobs.get(REGISTRY_REL))
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print("OK: all newly added Firestore collections and GCS prefixes declare a valid retention_class.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
