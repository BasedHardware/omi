"""Backend-owned synthesis of the AI user profile.

``utils.ai_profile_refresh`` selects the sources, runs this synthesis and owns the
stored ``users/{uid}.ai_user_profile``; clients only read and edit it. The return-only
``/v1/users/ai-profile/synthesize`` route still calls this for released desktop builds.

Inspired by the ContextAgent paper (arXiv:2505.14668): a once-daily, LLM-synthesized
"what we know about this user" document injected as grounding context into other AI
pipelines — not a raw memories list.
"""

from typing import Any, List, Optional, cast

from pydantic import BaseModel, Field

from utils import memory_receipts
from utils.llm.byok_errors import classify_byok_llm_error
from utils.llm.usage_tracker import Features, track_usage
from utils.observability.ai_profile import INSUFFICIENT_CREDITS
from config.llm_spend import memory_model_call_reuse_enabled
from utils.observability import memory_call_reuse
from utils.log_sanitizer import error_type
from .clients import get_llm
import logging

logger = logging.getLogger(__name__)

# Whole-profile synthesis can exceed the shared 15-second memories deadline.
PROFILE_SYNTHESIS_TIMEOUT_SECONDS = 60.0

# Hard safety-truncate cap on a synthesized profile. The prompts ask for <2000 chars;
# the enforced ceiling is generous so a slight overshoot is not cut mid-sentence.
MAX_PROFILE_CHARS = 10_000

# Provider allowances are checked against prompt + advertised completion tokens before
# the call runs (OpenRouter: "You requested up to N tokens, but can only afford M").
# Without a cap the request advertises the model's 65,535-token ceiling for a profile
# that asks for <2,000 characters, so a shrinking balance rejects every call at once.
MAX_OUTPUT_TOKENS = 2_048
# Bound the request text too: 500 lines per source at 1,000 chars each is millions of
# characters, and a prompt that big would not fit the allowance the output cap protects.
MAX_PROMPT_CHARS = 32_000
# Past profiles are stored at up to MAX_PROFILE_CHARS; keep the stage-2 merge inside
# MAX_PROMPT_CHARS (fresh profile + up to five past) while retaining both ends of each.
MAX_PAST_PROFILE_CHARS = 4_000
_PAST_PROFILE_OMISSION_MARKER = "\n[...middle omitted...]\n"

MAX_LINES_PER_SOURCE = 500
MAX_LINE_CHARS = 1_000
MAX_PAST_PROFILES = 5

SOURCE_ORDER = ('memories', 'tasks', 'goals', 'conversations', 'messages')

_SOURCE_HEADERS = {
    'memories': 'Memories about the user',
    'tasks': 'Recent tasks',
    'goals': 'Active goals',
    'conversations': 'Recent conversations (past 7 days)',
    'messages': 'Recent AI chat messages',
}

_STAGE1_SYSTEM_PROMPT = """You are generating a structured user profile that will be injected as context into AI pipelines (task extraction, goal extraction, memory extraction) that analyze the user's screen and audio activity.

OUTPUT FORMAT:
- A flat list of factual statements, one per line, prefixed with "- "
- Each statement must be a concrete fact directly supported by the provided data
- No prose, no paragraphs, no headers, no markdown formatting
- No adjectives like "passionate", "dedicated", "impressive"
- Write in third person ("User works at...", not "You work at...")

WHAT TO INCLUDE (only if clearly supported by the data):
- Full name, role, company, industry
- Current projects and what tools/apps they use for each
- Key people they interact with (names, roles, relationship)
- Active goals and their progress
- Recurring meetings, deadlines, routines
- Communication platforms they use (Slack, email, iMessage, etc.)
- Technical stack, programming languages, frameworks
- Topics they frequently discuss or research
- Pending tasks and commitments to others
- Time zone, work schedule patterns

CRITICAL RULES:
- ONLY include facts that are directly evidenced in the provided data
- If a category has no supporting data, skip it entirely — do not guess or infer
- Do NOT hallucinate names, roles, companies, or relationships not present in the data
- Do NOT add personality descriptions or subjective assessments
- When uncertain, omit rather than speculate
- NEVER fabricate email addresses, phone numbers, URLs, or contact information
- If you cannot find a piece of information verbatim in the data, do not include it

The output MUST be under 2000 characters total."""

_STAGE2_SYSTEM_PROMPT = """You are merging a newly generated user profile with historical profiles to create one holistic, up-to-date user profile. This profile is injected as context into AI pipelines (task extraction, goal extraction, memory extraction) that analyze the user's screen and audio activity.

OUTPUT FORMAT:
- A flat list of factual statements, one per line, prefixed with "- "
- Each statement must be a concrete fact
- No prose, no paragraphs, no headers, no markdown formatting
- No adjectives or subjective assessments
- Write in third person

MERGE RULES:
- The NEW profile reflects today's data and takes priority for current state
- Past profiles provide historical context — retain facts that are still relevant
- If a fact from the past contradicts the new profile, use the new one
- Remove outdated information (completed tasks, past deadlines, old routines)
- Keep stable facts (name, role, company, key relationships, tech stack)
- Accumulate knowledge: if past profiles mention people, projects, or patterns not in today's data, keep them if they seem ongoing
- A past profile marked "edited by the user" holds the user's own corrections: keep its statements unless the NEW profile clearly shows they are no longer true, and never reintroduce a fact the user removed
- Do NOT hallucinate — only include facts present in the provided profiles
- Do NOT add commentary about changes or evolution over time

The output MUST be under 2000 characters total."""

_STAGE1_USER_PREAMBLE = """Generate a factual user profile from the following data. Output a flat list of concrete facts (one per line, prefixed with "- "). This profile will be used as context for AI pipelines that analyze the user's screen and audio activity to extract tasks, goals, and memories. Focus on facts that help identify who is who, what projects are active, and what the user's current priorities are. Under 2000 characters."""

_STAGE2_USER_PREAMBLE = """Merge the following into one holistic user profile. Under 2000 characters."""


class ProfileSources(BaseModel):
    # Aligned with nonempty backend memory lines. Never include IDs in the prompt.
    source_memory_ids: List[str] = Field(default_factory=list, exclude=True)
    memories: List[str] = Field(default_factory=list)
    tasks: List[str] = Field(default_factory=list)
    goals: List[str] = Field(default_factory=list)
    conversations: List[str] = Field(default_factory=list)
    messages: List[str] = Field(default_factory=list)

    def cleaned(self) -> "ProfileSources":
        def clean(lines: List[str]) -> List[str]:
            return [line.strip()[:MAX_LINE_CHARS] for line in lines if line.strip()][:MAX_LINES_PER_SOURCE]

        return ProfileSources(
            memories=clean(self.memories),
            tasks=clean(self.tasks),
            goals=clean(self.goals),
            conversations=clean(self.conversations),
            messages=clean(self.messages),
        )

    def lines_for(self, source: str) -> List[str]:
        return cast(List[str], getattr(self, source))

    def total_items(self) -> int:
        return sum(len(self.lines_for(source)) for source in SOURCE_ORDER)

    def used_source_names(self) -> List[str]:
        return [source for source in SOURCE_ORDER if self.lines_for(source)]


class ProfileSynthesis(BaseModel):
    profile_text: str
    data_sources_used: List[str]
    item_count: int
    memory_count: int = Field(default=0, exclude=True)


class ProfileSynthesisInsufficientCredits(Exception):
    """The provider refused the request because its allowance cannot fund it.

    Raised instead of returning ``None`` so callers can record a distinct outcome:
    retrying the same request cannot succeed, and the profile write is skipped.
    """


def _bounded(text: str, cap: int) -> str:
    if cap <= 0:
        return ''
    return text if len(text) <= cap else text[:cap].rstrip()


def _bounded_past_profile(text: str) -> str:
    text = text.strip()
    if len(text) <= MAX_PAST_PROFILE_CHARS:
        return text

    content_chars = MAX_PAST_PROFILE_CHARS - len(_PAST_PROFILE_OMISSION_MARKER)
    prefix_chars = (content_chars + 1) // 2
    suffix_chars = content_chars - prefix_chars
    return f"{text[:prefix_chars].rstrip()}" f"{_PAST_PROFILE_OMISSION_MARKER}" f"{text[-suffix_chars:].lstrip()}"


def _is_insufficient_credits_error(error: Exception) -> bool:
    """Return whether the provider or managed gateway reported exhausted quota."""
    return classify_byok_llm_error(error) == 'quota'


def _stage1_user_prompt(sources: ProfileSources, max_chars: int = MAX_PROMPT_CHARS) -> tuple[str, int]:
    """Assemble stage 1 within ``max_chars``, sharing the budget across used sources.

    A per-source budget keeps one source with 500 long lines from crowding out every
    other source before ``_invoke`` applies its own whole-prompt bound.
    """
    used = [source for source in SOURCE_ORDER if sources.lines_for(source)]
    preamble = f"{_STAGE1_USER_PREAMBLE}\n\n"
    if not used:
        return preamble.rstrip(), 0

    headers = sum(len(f"## {_SOURCE_HEADERS[source]}\n") for source in used)
    separators = 2 * (len(used) - 1)
    per_source = max(0, (max_chars - len(preamble) - headers - separators) // len(used))

    memory_count = 0
    sections = []
    for source in used:
        kept: List[str] = []
        used_chars = 0
        for line in sources.lines_for(source):
            if used_chars + len(line) + 1 > per_source:
                break
            kept.append(line)
            used_chars += len(line) + 1
        if source == 'memories':
            memory_count = len(kept)
        if kept:
            sections.append(f"## {_SOURCE_HEADERS[source]}\n" + "\n".join(kept))
    return preamble + "\n\n".join(sections), memory_count


def _stage2_user_prompt(fresh_profile: str, past_profiles: List[str], *, latest_past_user_edited: bool = False) -> str:
    def header(i: int) -> str:
        if latest_past_user_edited and i == len(past_profiles) - 1:
            return f"--- Profile {i + 1} (edited by the user) ---"
        return f"--- Profile {i + 1} ---"

    past_section = "\n\n".join(f"{header(i)}\n{text}" for i, text in enumerate(past_profiles))
    return (
        f"{_STAGE2_USER_PREAMBLE}\n\n"
        "=== NEW PROFILE (generated today from latest data) ===\n"
        f"{fresh_profile}\n\n"
        "=== PAST PROFILES (oldest to newest, up to 5) ===\n"
        f"{past_section}"
    )


def _invoke(uid: str, system_prompt: str, user_prompt: str) -> str:
    # Both halves of the advertised worst case are bounded: the model's completion
    # ceiling and the prompt text. A provider that still refuses for lack of credit
    # raises the typed error instead of being retried unchanged.
    bounded_prompt = _bounded(user_prompt, MAX_PROMPT_CHARS - len(system_prompt))
    try:
        with track_usage(uid, Features.MEMORIES):
            model = get_llm('memories', request_timeout=PROFILE_SYNTHESIS_TIMEOUT_SECONDS).bind(
                max_tokens=MAX_OUTPUT_TOKENS
            )
            response = model.invoke([("system", system_prompt), ("human", bounded_prompt)])
    except Exception as error:
        if _is_insufficient_credits_error(error):
            INSUFFICIENT_CREDITS.inc()
            logger.warning(
                'event=ai_profile_synthesis outcome=insufficient_credits uid=%s max_tokens=%d prompt_chars=%d',
                uid,
                MAX_OUTPUT_TOKENS,
                len(bounded_prompt),
            )
            raise ProfileSynthesisInsufficientCredits(
                'provider allowance cannot fund the bounded profile request'
            ) from error
        raise
    return cast(str, cast(Any, response).content or "").strip()


def enforce_char_cap(text: str, cap: int = MAX_PROFILE_CHARS) -> str:
    if len(text) <= cap:
        return text
    return text[:cap].rstrip()


@memory_receipts.observe('memories')
def synthesize_ai_user_profile(
    uid: str,
    sources: ProfileSources,
    *,
    past_profiles: Optional[List[str]] = None,
    latest_past_user_edited: bool = False,
) -> Optional[ProfileSynthesis]:
    """Two-stage AI user profile synthesis through get_llm('memories') (OpenRouter Luna).

    Stage 1 synthesizes today's profile from the raw source lines; stage 2 consolidates it
    with up to five past profiles (oldest first) so knowledge accumulates. With
    ``latest_past_user_edited`` the newest past profile is the user's own edit and is
    merged as a correction. Returns ``None`` when the model call fails or returns
    nothing, so callers keep the previous profile rather than storing an empty one.
    Raises ``ProfileSynthesisInsufficientCredits`` when the provider refuses the
    bounded request for lack of credit so callers can record that outcome distinctly.
    """
    cleaned = sources.cleaned()
    item_count = cleaned.total_items()
    if item_count == 0:
        return None

    past = [_bounded_past_profile(p) for p in (past_profiles or []) if p.strip()][:MAX_PAST_PROFILES]

    memory_receipts.quality('memories', 'stage1_failed')
    try:
        prompt, memory_count = _stage1_user_prompt(cleaned, MAX_PROMPT_CHARS - len(_STAGE1_SYSTEM_PROMPT))
        profile_text = _invoke(uid, _STAGE1_SYSTEM_PROMPT, prompt)
    except ProfileSynthesisInsufficientCredits:
        raise
    except Exception as e:
        logger.error("Error synthesizing AI user profile stage 1: %s", error_type(e))
        return None
    if not profile_text:
        logger.error("AI user profile stage 1 returned empty content")
        return None
    # Bound the text the stage-2 merge receives; the stored profile is capped the
    # same way, so this only trims a wild stage-1 overshoot.
    profile_text = enforce_char_cap(profile_text)
    # The daily refresh supplies a single previous profile. When today's
    # entire short profile reproduces it exactly there is no history to add.
    # Never infer equality from a truncated profile or skip an edit merge.
    if not past:
        outcome = 'no_history'
    elif latest_past_user_edited or len(past) != 1:
        outcome = 'edited_or_multiple'
    elif past[0] != profile_text:
        outcome = 'different_profile'
    elif len(profile_text) >= 2000 or not all(line.startswith('- ') for line in profile_text.splitlines()):
        outcome = 'ineligible_format'
    else:
        outcome = 'reused' if memory_model_call_reuse_enabled() else 'disabled'
    memory_call_reuse.record('memories', outcome)
    if past and outcome != 'reused':
        memory_receipts.quality('memories', 'merge_failed')
        try:
            consolidated = _invoke(
                uid,
                _STAGE2_SYSTEM_PROMPT,
                _stage2_user_prompt(profile_text, past, latest_past_user_edited=latest_past_user_edited),
            )
        except ProfileSynthesisInsufficientCredits:
            # Stage 1 omits history and may replace a user-edited profile. Let the
            # refresh boundary record the failure and preserve the stored profile.
            raise
        except Exception as e:
            logger.error("Error synthesizing AI user profile stage 2: %s", error_type(e))
            return None
        else:
            if consolidated:
                profile_text = consolidated
            else:
                logger.warning("event=ai_profile_synthesis outcome=stage2_empty_preserving_past_profiles")
                return None

    memory_receipts.quality('memories', 'synthesized')
    return ProfileSynthesis(
        profile_text=enforce_char_cap(profile_text),
        data_sources_used=cleaned.used_source_names(),
        item_count=item_count,
        memory_count=memory_count,
    )
