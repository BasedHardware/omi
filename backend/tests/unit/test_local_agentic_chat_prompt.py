"""Tests for the repository-managed local agentic chat system prompt."""

import builtins
import hashlib
import sys

from utils.observability import langsmith_prompts

EXPECTED_TEMPLATE_SHA256 = "8fb8e7a926d56b1c38c39824c68da567c33f209670cdce2a837e6d621ea93bc2"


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


def test_local_prompt_matches_exact_template_digest():
    """Local prompt text stays byte-identical to the promoted production template."""
    langsmith_prompts.clear_prompt_cache()
    template = langsmith_prompts.get_agentic_system_prompt_template().template_text
    assert hashlib.sha256(template.encode("utf-8")).hexdigest() == EXPECTED_TEMPLATE_SHA256


def test_local_prompt_renders_all_optional_sections():
    """All template placeholders render cleanly across empty and populated section variants."""
    langsmith_prompts.clear_prompt_cache()
    template = langsmith_prompts.get_agentic_system_prompt_template().template_text
    base_vars = {
        "user_name": "Alice",
        "tz": "America/New_York",
        "current_datetime_str": "Friday, December 25, 2026 at 02:30 PM EST",
        "current_datetime_iso": "2026-12-25T14:30:00-05:00",
    }

    empty_rendered = langsmith_prompts.render_prompt(template, base_vars)
    assert "Alice" in empty_rendered
    assert "2026-12-25T14:30:00-05:00" in empty_rendered

    full_rendered = langsmith_prompts.render_prompt(
        template,
        {
            **base_vars,
            "goal_section": "<user_goals>Ship release</user_goals>",
            "file_context_section": "<file_context>notes.txt</file_context>",
            "context_section": "<current_context>Weekly sync</current_context>",
            "plugin_section": "<plugin_instructions>Stay brief.</plugin_instructions>",
            "plugin_instruction_hint": "- Regard the <plugin_instructions>",
            "plugin_personality_hint": "- Reflect Coach's personality",
        },
    )
    assert "<user_goals>Ship release</user_goals>" in full_rendered
    assert "<file_context>notes.txt</file_context>" in full_rendered
    assert "<current_context>Weekly sync</current_context>" in full_rendered
    assert "<plugin_instructions>Stay brief.</plugin_instructions>" in full_rendered
