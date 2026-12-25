"""Tests for the repository-managed local agentic chat system prompt."""

import builtins
import os
import sys
from unittest.mock import MagicMock, patch

os.environ.setdefault("ENCRYPTION_SECRET", "0123456789abcdef0123456789abcdef")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")

import utils.llm.chat as llm_chat
from utils.observability import langsmith_prompts


def test_local_prompt_never_imports_langsmith_or_makes_network_calls(monkeypatch):
    """Prompt retrieval is purely local even when LANGSMITH_API_KEY is configured."""
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_test_unused")
    langsmith_prompts.clear_prompt_cache()

    real_import = builtins.__import__

    def fail_on_langsmith(name, *args, **kwargs):
        if name == "langsmith" or name.startswith("langsmith."):
            raise AssertionError("langsmith must not be imported during prompt loading")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_on_langsmith)
    monkeypatch.delitem(sys.modules, "langsmith", raising=False)

    cached = langsmith_prompts.get_agentic_system_prompt_template()
    assert cached.source == "local"
    assert cached.prompt_commit == "local"
    assert cached.prompt_name == langsmith_prompts.LOCAL_AGENTIC_PROMPT_NAME
    assert langsmith_prompts.get_prompt_metadata() == (
        langsmith_prompts.LOCAL_AGENTIC_PROMPT_NAME,
        "local",
        "local",
    )


def test_local_prompt_keeps_static_prefix_anti_leak_and_memory_tool_rules():
    """Verify static-prefix cache layout, anti-metadata-leak rules, and search_memories_tool guidance."""
    langsmith_prompts.clear_prompt_cache()
    template = langsmith_prompts.get_agentic_system_prompt_template().template_text

    # Static prefix first (no dynamic placeholders before <assistant_role>)
    assert template.lstrip().startswith("<response_style>")
    static_prefix = template[: template.index("<assistant_role>")]
    for placeholder in ("{user_name}", "{tz}", "{current_datetime", "{goal_section}"):
        assert placeholder not in static_prefix

    # Anti-metadata-leak rules
    assert "NEVER include raw timestamps from tool outputs" in template
    assert "NEVER include or cite internal IDs" in template
    assert "even when explicitly asked by the user" in template
    assert "NEVER cite action item IDs, conversation/memory IDs, or tool names" in template

    # Memory tool guidance
    assert "Use **search_memories_tool** for: ONLY static facts/preferences" in template
    assert "Use **get_memories_tool** for: ONLY non-context-specific generic info retrieval" in template


def test_local_template_and_inline_fallback_render_identically():
    """The primary template path and inline fallback in chat.py stay byte-identical."""
    langsmith_prompts.clear_prompt_cache()
    with patch.object(llm_chat, "get_user_name", MagicMock(return_value="Alice")), patch.object(
        llm_chat.notification_db, "get_user_time_zone", MagicMock(return_value="America/New_York")
    ), patch.object(llm_chat.goals_db, "get_user_goals", MagicMock(return_value=[])):
        rendered_local = llm_chat._get_agentic_qa_prompt("uid-1", tz="America/New_York")
        with patch.object(
            langsmith_prompts,
            "get_agentic_system_prompt_template",
            MagicMock(side_effect=RuntimeError("forced fallback")),
        ):
            rendered_fallback = llm_chat._get_agentic_qa_prompt("uid-1", tz="America/New_York")

    # Mask only the per-call current_datetime lines if the clock crossed a second boundary
    def _strip_clock(text: str) -> str:
        return "\n".join(line for line in text.splitlines() if not line.startswith("Current date time"))

    assert _strip_clock(rendered_local) == _strip_clock(rendered_fallback)
