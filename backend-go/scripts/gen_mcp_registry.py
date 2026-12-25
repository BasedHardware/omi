#!/usr/bin/env python3
"""Generate the Go MCP tool registry and scope table from the Python sources.

Python is the source of truth for hosted MCP tools and scopes. This script imports it and writes:

- ``backend-go/internal/api/mcpoauth/registry_gen.json``: server instructions and every ``ToolSpec``
  (name, scope, lifecycle, and its ``list_entry()`` document with the ``_guidance`` schema patch).
- ``backend-go/internal/api/mcpoauth/rules/scopes_gen.go``: the one Go scope table.

Usage, from the repository root (needs the backend virtualenv, no credentials and no network):

  backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py           # rewrite both files
  backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py --check   # exit 1 when either is stale

``backend/tests/unit/test_mcp_go_registry_gen.py`` runs the same comparison in CI.
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import json
import os
import pathlib
import sys
from typing import Any, Dict, Iterator, List

REPO = pathlib.Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
REGISTRY_JSON = REPO / "backend-go" / "internal" / "api" / "mcpoauth" / "registry_gen.json"
SCOPES_GO = REPO / "backend-go" / "internal" / "api" / "mcpoauth" / "rules" / "scopes_gen.go"
REGEN_COMMAND = "backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py"

# Tools that Python's tools/list hides unless a runtime flag is on
# (backend/utils/mcp_server/transport.py _tools_for_scopes). The unit test
# proves this matches transport's behavior; Go hides a gated tool until the
# flag is wired there.
GATED = {"process_recent_conversations": "DEMAND_PROCESSING_TOOL_ENABLED"}

# list_entry() reads this at call time; generate with the released default.
_REQUEST_TIME_ENV = ("MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS",)

# Optional on every success branch (DESIGN go-first-mcp-design-2026-12-14, ToolLifecycle).
GUIDANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "code": {"type": "string"},
        "hint": {"type": "string"},
        "replacement": {"type": "string"},
    },
}
# Optional on the shared error branch, for retired-tool tombstones.
TOMBSTONE_ERROR_PROPERTIES = {"replacement": {"type": "string"}, "migration_hint": {"type": "string"}}


class GenerationError(Exception):
    pass


@contextlib.contextmanager
def _released_defaults() -> Iterator[None]:
    saved = {name: os.environ.pop(name) for name in _REQUEST_TIME_ENV if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def guidance_output_schema(name: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    """Return ``schema`` with ``_guidance`` on success branches and tombstone fields on the error branch."""
    schema = copy.deepcopy(schema)
    branches = schema.get("anyOf")
    if schema.get("type") != "object" or not isinstance(branches, list):
        raise GenerationError(f"{name}: outputSchema is not an object with anyOf branches")
    errors = [branch for branch in branches if branch.get("required") == ["error"]]
    if len(errors) != 1 or len(branches) < 2:
        raise GenerationError(f"{name}: outputSchema needs one shared error branch and a success branch")
    for branch in branches:
        properties = branch.setdefault("properties", {})
        if branch is errors[0]:
            error_properties = properties["error"]["properties"]
            for key, value in TOMBSTONE_ERROR_PROPERTIES.items():
                error_properties.setdefault(key, copy.deepcopy(value))
            continue
        if branch.get("type") != "object" or "_guidance" in properties:
            raise GenerationError(f"{name}: success branch must be an object that does not declare _guidance")
        properties["_guidance"] = copy.deepcopy(GUIDANCE_SCHEMA)
    return schema


def scope_table(mcp_scopes: Any, tool_scopes: List[str]) -> Dict[str, Any]:
    default = list(mcp_scopes.MCP_DEFAULT_API_KEY_SCOPES)
    opt_in = list(mcp_scopes.MCP_OPT_IN_SCOPES)
    supported = list(mcp_scopes.MCP_SUPPORTED_SCOPES)
    if supported != default + opt_in or len(set(supported)) != len(supported):
        raise GenerationError("MCP_SUPPORTED_SCOPES must be MCP_DEFAULT_API_KEY_SCOPES + MCP_OPT_IN_SCOPES, no repeats")
    # David, 2026-12-14: read-only keys and connectors get every default *.read scope.
    read_only = [scope for scope in default if scope.endswith(".read")]
    if not set(mcp_scopes.MCP_READ_ONLY_API_KEY_SCOPES) <= set(read_only):
        raise GenerationError("MCP_READ_ONLY_API_KEY_SCOPES holds a scope outside the default *.read set")
    unknown = sorted(set(tool_scopes) - set(supported))
    if unknown:
        raise GenerationError(f"tool scopes missing from MCP_SUPPORTED_SCOPES: {unknown}")
    connectors = {}
    for name, entry in mcp_scopes.CONNECTOR_ACCESS_REGISTRY.items():
        row = {"client_ids": list(entry["client_ids"])}
        for field in ("required_scopes", "default_scopes"):
            scopes = set(entry[field])
            if not scopes <= set(read_only):
                raise GenerationError(f"connector {name} {field} is not a subset of the default *.read scopes")
            row[field] = list(read_only) if scopes else []
        connectors[name] = row
    return {
        "default": default,
        "opt_in": opt_in,
        "supported": supported,
        "read_only": read_only,
        "connectors": connectors,
    }


def registry_document(specs: Any, instructions: str, sunset_date: str) -> Dict[str, Any]:
    tools = []
    with _released_defaults():
        for spec in specs:
            entry = spec.list_entry()
            entry["outputSchema"] = guidance_output_schema(spec.name, entry["outputSchema"])
            row: Dict[str, Any] = {"name": spec.name, "scope": spec.scope, "lifecycle": "active"}
            if spec.name in GATED:
                row["gate"] = GATED[spec.name]
            if spec.retired:
                row |= {"lifecycle": "retired", "replacement": spec.replacement, "sunset_date": sunset_date}
            row["entry"] = entry
            tools.append(row)
    missing = sorted(set(GATED) - {tool["name"] for tool in tools})
    if missing:
        raise GenerationError(f"GATED names tools that are not registered: {missing}")
    return {
        "generated_by": "backend-go/scripts/gen_mcp_registry.py; edit the Python sources and regenerate",
        "instructions": instructions,
        "tools": tools,
    }


def _go_list(values: List[str]) -> str:
    return "[]string{" + ", ".join(json.dumps(value) for value in values) + "}"


def scopes_go(table: Dict[str, Any]) -> str:
    width = max(len(json.dumps(name)) for name in table["connectors"]) + 1  # gofmt aligns map values
    connectors = "".join(
        f"\t\t{(json.dumps(name) + ':').ljust(width)} {{ClientIDs: {_go_list(row['client_ids'])}, "
        f"RequiredScopes: {_go_list(row['required_scopes'])}, DefaultScopes: {_go_list(row['default_scopes'])}}},\n"
        for name, row in table["connectors"].items()
    )
    return f"""// Code generated by backend-go/scripts/gen_mcp_registry.py from backend/config/mcp_scopes.py. DO NOT EDIT.

// Package rules is the MCP scope table, generated from backend/config/mcp_scopes.py.
package rules

// DefaultScopes is MCP_DEFAULT_API_KEY_SCOPES: granted to every MCP API key without an explicit list.
func DefaultScopes() []string {{
\treturn {_go_list(table["default"])}
}}

// OptInScopes is MCP_OPT_IN_SCOPES: never granted implicitly.
func OptInScopes() []string {{
\treturn {_go_list(table["opt_in"])}
}}

// SupportedScopes is MCP_SUPPORTED_SCOPES: DefaultScopes, then OptInScopes.
func SupportedScopes() []string {{
\treturn {_go_list(table["supported"])}
}}

// ReadOnlyScopes is every *.read scope in DefaultScopes: the read-only key and connector default
// (David, 2026-12-14).
func ReadOnlyScopes() []string {{
\treturn {_go_list(table["read_only"])}
}}

// Connector is one CONNECTOR_ACCESS_REGISTRY entry.
type Connector struct {{
\tClientIDs, RequiredScopes, DefaultScopes []string
}}

// ConnectorNames lists CONNECTOR_ACCESS_REGISTRY in source order.
func ConnectorNames() []string {{
\treturn {_go_list(list(table["connectors"]))}
}}

// Connectors is CONNECTOR_ACCESS_REGISTRY with its read scopes set to ReadOnlyScopes.
func Connectors() map[string]Connector {{
\treturn map[string]Connector{{
{connectors}\t}}
}}
"""


def render() -> Dict[pathlib.Path, str]:
    """Import the Python sources and return each generated file's expected text."""
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from config import mcp_scopes
    from utils.mcp_context import MCP_SERVER_INSTRUCTIONS
    from utils.mcp_server.registry import RETIRED_TOOL_SUNSET, TOOL_SPECS

    document = registry_document(TOOL_SPECS, MCP_SERVER_INSTRUCTIONS, RETIRED_TOOL_SUNSET)
    table = scope_table(mcp_scopes, [tool["scope"] for tool in document["tools"]])
    return {
        REGISTRY_JSON: json.dumps(document, indent=1, ensure_ascii=False) + "\n",
        SCOPES_GO: scopes_go(table),
    }


def main(argv: List[str]) -> int:
    # Importing the registry pulls in modules that need these at import time. The generator reads
    # constants only: a placeholder key, and credentials that refuse any accidental client.
    os.environ.setdefault("ENCRYPTION_SECRET", "omi_mcp_registry_generator_32_bytes")  # pragma: allowlist secret
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.devnull
    try:
        files = render()
    except GenerationError as error:
        print(f"gen_mcp_registry: {error}", file=sys.stderr)
        return 2
    stale = []
    for path, text in files.items():
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current == text:
            continue
        stale.append(path)
        if "--check" in argv:
            relative = str(path.relative_to(REPO))
            sys.stdout.writelines(
                difflib.unified_diff(
                    current.splitlines(True), text.splitlines(True), relative, relative + " (expected)", n=1
                )
            )
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(REPO)}")
    if stale and "--check" in argv:
        print(f"\nGo MCP registry is stale. Regenerate: {REGEN_COMMAND}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
