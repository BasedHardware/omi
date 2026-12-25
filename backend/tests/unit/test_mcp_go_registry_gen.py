"""The Go MCP registry and scope table are generated from these Python sources and must not drift.

Regenerate with ``backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py``.
"""

import importlib.util
import pathlib
from unittest.mock import patch

import pytest

# Imported directly so the changed-file selector runs this test when any of them, or what they import, changes.
from config import demand_processing, mcp_scopes  # noqa: F401
from utils import mcp_context  # noqa: F401
from utils.mcp_server import registry, transport

GENERATOR = pathlib.Path(__file__).resolve().parents[3] / "backend-go" / "scripts" / "gen_mcp_registry.py"


@pytest.fixture(scope="module")
def generator():
    spec = importlib.util.spec_from_file_location("gen_mcp_registry", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_go_files_match_python_sources(monkeypatch, generator):
    monkeypatch.setenv("MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS", "7")  # generation pins the released default
    for path, expected in generator.render().items():
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        assert current == expected, f"{path.relative_to(generator.REPO)} is stale. Run: {generator.REGEN_COMMAND}"


def test_gated_tools_are_the_ones_transport_hides_by_default(generator):
    every_scope = list(mcp_scopes.MCP_SUPPORTED_SCOPES)
    with patch.object(demand_processing, "tool_enabled", return_value=False):
        hidden = {spec.name for spec in registry.TOOL_SPECS if not spec.retired} - {
            tool["name"] for tool in transport._tools_for_scopes(every_scope)
        }
    with patch.object(demand_processing, "tool_enabled", return_value=True):
        listed = [tool["name"] for tool in transport._tools_for_scopes(every_scope)]
        assert listed == [spec.name for spec in registry.TOOL_SPECS if not spec.retired]
    assert hidden == set(generator.GATED)


def test_retired_tools_name_a_listed_replacement(generator):
    document = generator.registry_document(registry.TOOL_SPECS, "instructions", registry.RETIRED_TOOL_SUNSET)
    rows = {row["name"]: row for row in document["tools"]}
    retired = {name: row["replacement"] for name, row in rows.items() if row["lifecycle"] == "retired"}
    assert retired == {spec.name: spec.replacement for spec in registry.TOOL_SPECS if spec.retired}
    assert all(rows[name]["lifecycle"] == "active" for name in retired.values())


def test_guidance_patch_refuses_unexpected_output_schema(generator):
    error = registry.TOOL_ERROR_OUTPUT_SCHEMA
    success = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    patched = generator.guidance_output_schema("t", {"type": "object", "anyOf": [success, error]})
    assert patched["anyOf"][0]["properties"]["_guidance"] == generator.GUIDANCE_SCHEMA
    assert set(patched["anyOf"][1]["properties"]["error"]["properties"]) >= {"replacement", "migration_hint"}
    assert "_guidance" not in success["properties"] and "replacement" not in error["properties"]["error"]["properties"]
    for bad in (success, {"type": "object", "anyOf": [success]}, {"type": "object", "anyOf": [error, error]}):
        with pytest.raises(generator.GenerationError):
            generator.guidance_output_schema("t", bad)


def test_read_only_scopes_are_every_default_read_scope(generator):
    table = generator.scope_table(mcp_scopes, [spec.scope for spec in registry.TOOL_SPECS])
    reads = [scope for scope in mcp_scopes.MCP_DEFAULT_API_KEY_SCOPES if scope.endswith(".read")]
    assert table["read_only"] == reads
    assert {spec.scope for spec in registry.TOOL_SPECS if spec.scope.endswith(".read")} <= set(reads)
