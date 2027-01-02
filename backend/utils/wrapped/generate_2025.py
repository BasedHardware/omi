"""
Wrapped 2025 generation logic.

Computes analytics from user's 2025 data and generates LLM-based insights.
"""

from utils.generated_compute import generated_compute_allowed, generated_compute_scoped

from collections import Counter
from datetime import datetime, timezone, tzinfo, date
from typing import List, Dict, Any, Optional, Set, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import database.wrapped as wrapped_db
import database.conversations as conversations_db
import database.action_items as action_items_db
import database.notifications as notification_db
from database.wrapped import WrappedStatus
from models.conversation import Conversation
from utils.action_item_visibility import TASK_SOURCE_FIELDS
from utils.conversations import generation_disclosure
from utils.conversations.duration import conversation_duration_seconds
from utils.conversations.factory import deserialize_conversations
from utils.llm.clients import get_llm
from utils.notifications import send_notification
import json
import logging

logger = logging.getLogger(__name__)


# Default UTC bounds for 2025 (kept for callers/tests referencing or patching these constants).
_DEFAULT_YEAR_2025_START = datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
_DEFAULT_YEAR_2025_END = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
YEAR_2025_START = _DEFAULT_YEAR_2025_START
YEAR_2025_END = _DEFAULT_YEAR_2025_END

# Prompt budgets for the conversation list. The decision style section has the smallest.
DECISION_STYLE_CONTEXT_CHARS = 300000
TOP_PHRASES_CONTEXT_CHARS = 400000
DEFAULT_CONTEXT_CHARS = 800000

# Common phrases to look for (safe, non-sensitive)
SIGNATURE_PHRASES = [
    "let's do this",
    "sounds good",
    "makes sense",
    "i think",
    "we should",
    "let me",
    "i need to",
    "we need to",
    "that's interesting",
    "exactly",
    "absolutely",
    "definitely",
    "basically",
    "actually",
    "honestly",
    "you know",
    "i mean",
    "right",
    "okay",
    "got it",
]

# Decision style archetypes
DECISION_ARCHETYPES = [
    {
        "name": "Reflective Executor",
        "description": "You think deeply, then move decisively.",
        "traits": ["high_completion_rate", "moderate_conversation_length", "balanced_categories"],
    },
    {
        "name": "Fast Iterative Thinker",
        "description": "You process quickly through many short conversations.",
        "traits": ["high_conversation_count", "short_conversations", "high_action_items"],
    },
    {
        "name": "Collaborative Planner",
        "description": "You work through ideas with others before acting.",
        "traits": ["long_conversations", "work_or_business_focus", "moderate_action_items"],
    },
    {
        "name": "Independent Builder",
        "description": "You work autonomously, focusing on execution.",
        "traits": ["high_completion_rate", "technology_or_business_focus", "consistent_timing"],
    },
    {
        "name": "Strategic Questioner",
        "description": "You ask the right questions before committing.",
        "traits": ["diverse_categories", "thoughtful_pacing", "quality_over_quantity"],
    },
]


class WrappedSectionUnavailable(Exception):
    """A section has no real content, so the whole Wrapped must fail rather than show invented content."""


def _require_section(section: Any) -> Any:
    if section is None:
        raise WrappedSectionUnavailable()
    return section


def _content_str(response: Any) -> str:
    """Extract the text of an LLM response whose content is a string or a list of blocks."""
    content: Any = response.content
    if not isinstance(content, list):
        return content if isinstance(content, str) else ''
    parts: List[str] = []
    for block in cast(List[Any], content):
        text: Any = (block.get('text') or block.get('content')) if isinstance(block, dict) else block
        if isinstance(text, str):
            parts.append(text)
    return ''.join(parts)


def _as_object(loaded: Any) -> Dict[str, Any]:
    """A section's JSON object, which the model sometimes wraps in a list."""
    if isinstance(loaded, list) and loaded:
        loaded = cast(Any, loaded[0])
    if not isinstance(loaded, dict) or not loaded:
        raise ValueError('expected a JSON object')
    return cast(Dict[str, Any], loaded)


def _as_list_of(loaded: Any, item_type: type) -> List[Any]:
    if not isinstance(loaded, list) or not all(isinstance(item, item_type) for item in cast(List[Any], loaded)):
        raise ValueError('expected a JSON list')
    return cast(List[Any], loaded)


def _update_progress(uid: str, year: int, step: str, pct: float, generation_id: Optional[str] = None):
    """Update generation progress."""
    wrapped_db.update_wrapped_progress(uid, year, {"step": step, "pct": pct}, generation_id=generation_id)


def _user_timezone(uid: str) -> tzinfo:
    try:
        return ZoneInfo(notification_db.get_user_time_zone(uid) or 'UTC')
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return timezone.utc


def _local_time(value: datetime, user_tz: tzinfo) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(user_tz)


def _find_signature_phrases(conversations: List[Conversation], sample_size: int = 50) -> Dict[str, int]:
    """Find signature phrases in user's conversations (sample for performance)."""
    phrase_counts: Counter[str] = Counter()

    unlocked = [c for c in conversations if not getattr(c, "is_locked", False)]
    # Sample conversations
    sampled = unlocked[:sample_size] if len(unlocked) > sample_size else unlocked

    for conv in sampled:
        # Only look at user segments
        user_text = " ".join(seg.text.lower() for seg in conv.transcript_segments if seg.is_user and seg.text)

        for phrase in SIGNATURE_PHRASES:
            count = user_text.count(phrase)
            if count > 0:
                phrase_counts[phrase] += count

    return dict(phrase_counts)


def _determine_archetype_with_llm(
    conversations: List[Conversation], stats: Dict[str, Any], user_tz: tzinfo = timezone.utc
) -> Optional[Dict[str, str]]:
    """Use Gemini to determine decision style archetype based on conversation patterns."""
    logger.info("[Wrapped]   - Starting decision style analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, DECISION_STYLE_CONTEXT_CHARS, user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        archetypes_str = "\n".join([f"- {a['name']}: {a['description']}" for a in DECISION_ARCHETYPES])

        prompt = f"""Analyze these conversation summaries and determine this person's DECISION STYLE and PERSONALITY archetype.

CONVERSATIONS:
{context}

STATS:
- Total conversations: {stats.get('total_conversations', 0)}
- Total hours: {stats.get('total_time_hours', 0)}
- Action item completion rate: {round(stats.get('action_items_completion_rate', 0) * 100)}%
- Top categories: {', '.join(stats.get('top_categories', [])[:3])}

Based on HOW they talk, WHAT they discuss, and their patterns, pick ONE archetype that fits best:
{archetypes_str}

Return as JSON (no markdown):
{{
    "name": "Archetype Name",
    "description": "A personalized 1-sentence description of their style based on actual conversation patterns"
}}

Make the description specific to THIS person based on what you see in their conversations, not generic."""

        logger.info("[Wrapped]     - Calling Gemini for decision style...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        result = _as_object(json.loads(content))

        logger.info(f"[Wrapped]     - Decision style: {result.get('name')}")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in decision style analysis: {type(e).__name__}")
        return None


def _find_top_phrases_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[List[Dict[str, Any]]]:
    """Use Gemini to find the user's top 5 most used phrases."""
    logger.info("[Wrapped]   - Starting top phrases analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, TOP_PHRASES_CONTEXT_CHARS, user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation summaries and identify this person's TOP 5 MOST USED PHRASES or expressions.

CONVERSATIONS:
{context}

Look for:
- Repeated phrases they use often
- Catchphrases or verbal habits
- Common expressions in their speech
- Things they say frequently when making points
- Signature ways they start or end statements

Return as JSON (no markdown):
{{
    "phrases": [
        {{"phrase": "the phrase", "context": "when/how they use it"}},
        {{"phrase": "another phrase", "context": "when/how they use it"}},
        {{"phrase": "third phrase", "context": "when/how they use it"}},
        {{"phrase": "fourth phrase", "context": "when/how they use it"}},
        {{"phrase": "fifth phrase", "context": "when/how they use it"}}
    ]
}}

Be specific with actual phrases from their conversations. Avoid generic filler words like "um", "like", "you know"."""

        logger.info("[Wrapped]     - Calling Gemini for top phrases...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        loaded: Any = json.loads(content)
        phrases = _as_list_of(loaded.get("phrases") if isinstance(loaded, dict) else loaded, dict)

        logger.info(f"[Wrapped]     - Found {len(phrases)} top phrases")
        return phrases[:5]

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in top phrases analysis: {type(e).__name__}")
        return None


def _build_conversations_context(
    conversations: List[Conversation], max_chars: int = DEFAULT_CONTEXT_CHARS, user_tz: tzinfo = timezone.utc
) -> tuple[str, bool]:
    """Build the conversation list for Gemini (title + overview, for broad coverage).

    Returns the text and whether it had to be sampled to fit max_chars. Sampling takes every nth
    conversation and always the first and last, so the model still sees the whole year.
    """
    entries: List[str] = []
    for conv in conversations:
        if getattr(conv, "is_locked", False) or not conv.created_at:
            continue

        date_str = _local_time(conv.created_at, user_tz).strftime("%Y-%m-%d %H:%M")
        title = conv.structured.title if conv.structured else "Untitled"
        overview = conv.structured.overview if conv.structured else ""
        entries.append(f"[{date_str}] {title}: {overview}\n")

    context = "\n".join(entries)
    if len(context) <= max_chars:
        return context, False

    stride = 1
    picked = entries
    while len(context) > max_chars and len(picked) > 2:
        stride += 1
        picked = entries[:-1:stride] + entries[-1:]
        context = "\n".join(picked)
    if len(context) > max_chars:
        # Even the two ends do not fit: shorten each instead of dropping one.
        share = max_chars // len(picked) - 1
        context = "\n".join(entry[:share] for entry in picked)
    return context, True


def _analyze_memorable_days_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[Dict[str, Any]]:
    """Use Gemini to analyze and find the most memorable days of the year."""
    logger.info("[Wrapped]   - Starting memorable days analysis with Gemini...")

    try:
        # Build context from all conversations
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars from {len(conversations)} conversations")

        prompt = f"""Analyze these conversation transcripts from someone's year and identify the most memorable days.

CONVERSATIONS:
{context}

Based on the emotional content, topics, and events discussed, identify:

1. **MOST FUN DAY**: A day where the conversations show joy, excitement, celebration, laughter, or fun activities (parties, games, trips, achievements celebrated, etc.)

2. **MOST PRODUCTIVE DAY**: A day with conversations about accomplishments, completing tasks, making progress, closing deals, shipping features, finishing projects, etc.

3. **MOST STRESSFUL DAY**: A day where conversations reveal stress, pressure, deadlines, problems, conflicts, or challenging situations.

Return your analysis as JSON (no markdown):
{{
    "most_fun_day": {{
        "date": "Month Day" (e.g. "March 15"),
        "title": "Short catchy title for this day (3-5 words)",
        "description": "Brief description - MUST be 15-20 words max",
        "emoji": "Single relevant emoji"
    }},
    "most_productive_day": {{
        "date": "Month Day",
        "title": "Short catchy title (3-5 words)",
        "description": "Brief description - MUST be 15-20 words max",
        "emoji": "Single relevant emoji"
    }},
    "most_stressful_day": {{
        "date": "Month Day",
        "title": "Short catchy title (3-5 words)",
        "description": "Brief description (keep it light/empathetic) - MUST be 15-20 words max",
        "emoji": "Single relevant emoji"
    }}
}}

IMPORTANT: Each description MUST be exactly 15-20 words. No more, no less.
Be specific and reference actual events from the conversations. Make titles catchy and memorable."""

        logger.info("[Wrapped]     - Calling Gemini for memorable days...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        # Parse JSON
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        result = _as_object(json.loads(content))
        logger.info("[Wrapped]     - Successfully parsed memorable days")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in memorable days analysis: {type(e).__name__}")
        return None


def _find_funniest_event_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[Dict[str, Any]]:
    """Use Gemini to find the funniest event/moment from the year."""
    logger.info("[Wrapped]   - Starting funniest event analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation transcripts and find the FUNNIEST moment or event from this person's year.

CONVERSATIONS:
{context}

Look for:
- Funny stories they told
- Embarrassing but hilarious situations
- Jokes or witty moments
- Absurd situations
- Unexpected funny outcomes
- Self-deprecating humor
- Amusing mishaps

Return the single funniest event as JSON (no markdown):
{{
    "date": "Month Day" (e.g. "June 22"),
    "title": "Catchy funny title (3-6 words)",
    "story": "Brief retelling of the funny moment - MUST be 20-30 words max",
    "emoji": "Single funny emoji"
}}

IMPORTANT: The story MUST be exactly 20-30 words. No more, no less.
Pick something genuinely funny and retell it in an entertaining way. Make the user smile when they read it!"""

        logger.info("[Wrapped]     - Calling Gemini for funniest event...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        result = _as_object(json.loads(content))
        logger.info("[Wrapped]     - Successfully parsed funniest event")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in funniest event analysis: {type(e).__name__}")
        return None


def _find_most_embarrassing_event_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[Dict[str, Any]]:
    """Use Gemini to find the most embarrassing moment from the year."""
    logger.info("[Wrapped]   - Starting most embarrassing event analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation transcripts and find the MOST EMBARRASSING moment or event from this person's year.

CONVERSATIONS:
{context}

Look for:
- Awkward social situations
- Mistakes or blunders they made
- Cringeworthy moments they mentioned
- Times they felt embarrassed
- Foot-in-mouth moments
- Funny fails
- Moments of "I can't believe I did that"

Return the most embarrassing event as JSON (no markdown):
{{
    "date": "Month Day" (e.g. "August 5"),
    "title": "Catchy empathetic title (3-6 words)",
    "story": "Brief retelling of the embarrassing moment - MUST be 20-30 words max, keep it light and relatable",
    "emoji": "Single appropriate emoji"
}}

IMPORTANT: The story MUST be exactly 20-30 words. No more, no less.
Frame it in a lighthearted, relatable way - we've all been there! Make it funny rather than cruel."""

        logger.info("[Wrapped]     - Calling Gemini for most embarrassing event...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        result = _as_object(json.loads(content))
        logger.info("[Wrapped]     - Successfully parsed embarrassing event")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in embarrassing event analysis: {type(e).__name__}")
        return None


def _find_top_buddies_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[List[Dict[str, Any]]]:
    """Use Gemini to find the top 5 people the user interacted with most."""
    logger.info("[Wrapped]   - Starting top buddies analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation transcripts and identify the TOP 5 PEOPLE this person interacted with, talked about, or mentioned most frequently throughout the year.

CONVERSATIONS:
{context}

Look for:
- People they had conversations with or about
- Friends, family members, colleagues, partners
- People mentioned by name or relationship (mom, dad, best friend, etc.)
- Recurring people in their stories and daily life

Return the top 5 people as JSON array (no markdown):
[
    {{
        "name": "First name or relationship (e.g. 'Sarah', 'Mom', 'Best Friend Jake')",
        "relationship": "Brief relationship descriptor (e.g. 'Best Friend', 'Colleague', 'Partner', 'Family')",
        "context": "One fun/memorable thing about their interactions - 10-15 words max",
        "emoji": "Single emoji that represents this relationship"
    }},
    ...
]

IMPORTANT: 
- Return exactly 5 people, ranked by how frequently/meaningfully they appear
- Use first names when available, otherwise use relationship titles
- The context should be specific and memorable, not generic
- Each context MUST be 10-15 words max"""

        logger.info("[Wrapped]     - Calling Gemini for top buddies...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        loaded: Any = json.loads(content)
        if isinstance(loaded, dict) and loaded:
            loaded = [loaded]

        # Ensure we have exactly 5
        result = _as_list_of(loaded, dict)[:5]

        logger.info(f"[Wrapped]     - Successfully parsed {len(result)} buddies")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in top buddies analysis: {type(e).__name__}")
        return None


def _find_obsessions_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[Dict[str, Any]]:
    """Find what shows, movies, books, celebrities, and food the user couldn't stop talking about."""
    logger.info("[Wrapped]   - Starting obsessions analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation summaries and find what this person COULDN'T STOP TALKING ABOUT in 2025.

CONVERSATIONS:
{context}

Identify specific things they mentioned multiple times or with enthusiasm:

1. **SHOW**: A TV show or series they talked about (Netflix, HBO, etc.)
2. **MOVIE**: A movie they discussed or recommended
3. **BOOK**: A book they read or mentioned
4. **CELEBRITY**: Any famous person - actor, entrepreneur, athlete, musician, influencer, etc.
5. **FOOD**: A food, drink, cuisine, or restaurant they mentioned enjoying or craving

Return as JSON (no markdown):
{{
    "show": "Name of the show",
    "movie": "Name of the movie", 
    "book": "Name of the book",
    "celebrity": "Name of the celebrity",
    "food": "Name of the food/drink/cuisine"
}}

Be specific with actual names. If something isn't clearly mentioned, make your best inference or use "Not mentioned"."""

        logger.info("[Wrapped]     - Calling Gemini for obsessions...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        result = _as_object(json.loads(content))

        logger.info(f"[Wrapped]     - Obsessions found: {len(result)}")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in obsessions analysis: {type(e).__name__}")
        return None


def _find_movie_recommendations_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[List[str]]:
    """Find 5 movies the user would recommend to friends based on their conversations."""
    logger.info("[Wrapped]   - Starting movie recommendations analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation summaries and determine 5 MOVIES this person would recommend to friends.

CONVERSATIONS:
{context}

Based on:
- Movies they explicitly mentioned liking or recommending
- Their interests, tastes, and personality
- Topics they care about

Return as JSON (no markdown):
{{
    "movies": ["Movie 1", "Movie 2", "Movie 3", "Movie 4", "Movie 5"]
}}

Include a mix of movies they mentioned AND movies that match their vibe/interests. Use actual movie titles."""

        logger.info("[Wrapped]     - Calling Gemini for movie recommendations...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        loaded: Any = json.loads(content)
        movies = _as_list_of(loaded.get("movies") if isinstance(loaded, dict) else loaded, str)
        logger.info(f"[Wrapped]     - Movie recommendations: {len(movies)}")
        return movies[:5]

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in movie recommendations: {type(e).__name__}")
        return None


def _find_struggles_and_wins_with_llm(
    conversations: List[Conversation], user_tz: tzinfo = timezone.utc
) -> Optional[Dict[str, Any]]:
    """Find the biggest struggle and personal win of the year."""
    logger.info("[Wrapped]   - Starting struggles and wins analysis with Gemini...")

    try:
        context, _ = _build_conversations_context(conversations, user_tz=user_tz)
        logger.info(f"[Wrapped]     - Built context: {len(context)} chars")

        prompt = f"""Analyze these conversation summaries and identify the most significant STRUGGLE and WIN from this person's year.

CONVERSATIONS:
{context}

Identify:

1. **BIGGEST STRUGGLE**: The thing they struggled with most - could be health, relationships, work, mental health, a project, a decision, etc. What kept coming up as difficult?

2. **BIGGEST PERSONAL WIN**: A personal achievement or positive life event - relationship milestone, health goal, personal growth, family moment, hobby achievement, career milestone, etc.

Return as JSON (no markdown):
{{
    "struggle": {{
        "title": "Short title (3-5 words)",
        "description": "One sentence describing the struggle"
    }},
    "personal_win": {{
        "title": "Short title (3-5 words)",
        "description": "One sentence describing the win"
    }}
}}

Be specific and empathetic. These should feel personal and meaningful."""

        logger.info("[Wrapped]     - Calling Gemini for struggles and wins...")
        response = get_llm('wrapped_analysis').invoke(prompt)
        content = _content_str(response).strip()
        logger.info(f"[Wrapped]     - Gemini response received: {len(content)} chars")

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()

        result = _as_object(json.loads(content))

        logger.info("[Wrapped]     - Struggles and wins found")
        return result

    except Exception as e:
        logger.error(f"[Wrapped]     - ERROR in struggles and wins analysis: {type(e).__name__}")
        return None


@generated_compute_scoped
def generate_wrapped_2025(uid: str, year: int = 2025, generation_id: Optional[str] = None):
    """
    Generate Wrapped 2025 for a user.

    This fetches all 2025 data, computes analytics, generates LLM insights,
    and stores the result in Firestore.
    """
    if not generated_compute_allowed(uid, 'wrapped_analysis', allow_byok=False):
        wrapped_db.update_wrapped_status(
            uid,
            year,
            WrappedStatus.ERROR,
            error="Wrapped generation is currently unavailable.",
            generation_id=generation_id,
        )
        return
    import time

    start_time = time.time()

    try:
        logger.info(f"[Wrapped] ========== Starting Wrapped 2025 generation for user {uid} ==========")
        user_tz = _user_timezone(uid)
        year_start = (
            YEAR_2025_START
            if year == 2025 and YEAR_2025_START != _DEFAULT_YEAR_2025_START
            else datetime(year, 1, 1, tzinfo=user_tz).astimezone(timezone.utc)
        )
        year_end = (
            YEAR_2025_END
            if year == 2025 and YEAR_2025_END != _DEFAULT_YEAR_2025_END
            else datetime(year + 1, 1, 1, tzinfo=user_tz).astimezone(timezone.utc)
        )
        logger.info(f"[Wrapped] Date range: {year_start} to {year_end}")

        # Step 1: Fetch conversations
        step_start = time.time()
        _update_progress(uid, year, "Fetching conversations...", 0.1, generation_id)
        logger.info("[Wrapped] Step 1: Fetching conversations...")

        conversations_data = conversations_db.get_conversations_without_photos(
            uid=uid,
            limit=10000,  # Get all conversations for the year
            offset=0,
            include_discarded=False,
            statuses=["completed"],
            start_date=year_start,
            end_date=year_end,
        )
        conversations_data = generation_disclosure.context(uid, conversations_data, raise_on_unavailable=True)

        conversations = [c for c in deserialize_conversations(conversations_data) if not getattr(c, "is_locked", False)]
        logger.info(
            f"[Wrapped] Step 1 complete: Found {len(conversations)} conversations for 2025 (took {time.time() - step_start:.2f}s)"
        )

        if conversations:
            logger.info(f"[Wrapped]   - First conversation date: {conversations[0].created_at}")
            logger.info(f"[Wrapped]   - Last conversation date: {conversations[-1].created_at}")

        # Step 2: Fetch action items
        step_start = time.time()
        _update_progress(uid, year, "Fetching action items...", 0.2, generation_id)
        logger.info("[Wrapped] Step 2: Fetching action items...")

        listed_items = action_items_db.get_action_items(
            uid=uid,
            start_date=year_start,
            end_date=year_end,
            limit=10000,
            extra_fields=TASK_SOURCE_FIELDS,
        )
        unlocked_items = [item for item in listed_items if not item.get("is_locked")]
        action_items = generation_disclosure.sourced(uid, unlocked_items, tasks=True, raise_on_unavailable=True)
        logger.info(
            f"[Wrapped] Step 2 complete: Found {len(action_items)} action items for 2025 (took {time.time() - step_start:.2f}s)"
        )

        total_tasks, completed_tasks = len(action_items), _completed(action_items)
        action_items_capped = len(listed_items) >= int(getattr(action_items_db, '_ACTION_ITEMS_LIST_HARD_MAX', 2000))
        logger.info(f"[Wrapped]   - Completed: {completed_tasks}, Pending: {total_tasks - completed_tasks}")

        # Step 3: Compute basic stats
        step_start = time.time()
        _update_progress(uid, year, "Computing statistics...", 0.3, generation_id)
        logger.info("[Wrapped] Step 3: Computing statistics...")

        result = _compute_all_stats(conversations, total_tasks, completed_tasks, user_tz)
        result["action_items_capped"] = action_items_capped
        # Every section reads the same list, so if any is sampled the one with the smallest budget is.
        _, sampled = _build_conversations_context(conversations, DECISION_STYLE_CONTEXT_CHARS, user_tz)
        result["context_coverage"] = "sampled" if sampled else "complete"
        logger.info(f"[Wrapped] Step 3 complete: Statistics computed (took {time.time() - step_start:.2f}s)")
        logger.info(f"[Wrapped]   - Total hours: {result.get('total_time_hours', 0)}")
        logger.info(f"[Wrapped]   - Top categories: {result.get('top_categories', [])}")

        # Step 4: Determine decision style with Gemini
        step_start = time.time()
        _update_progress(uid, year, "Analyzing your personality...", 0.50, generation_id)
        logger.info("[Wrapped] Step 4: Analyzing decision style with Gemini...")

        decision_style = _require_section(_determine_archetype_with_llm(conversations, result, user_tz))
        result["decision_style"] = decision_style
        logger.info(f"[Wrapped] Step 4 complete: Decision style analyzed (took {time.time() - step_start:.2f}s)")
        logger.info(f"[Wrapped]   - Archetype: {decision_style.get('name')}")

        # Step 5: Find top phrases with Gemini
        step_start = time.time()
        _update_progress(uid, year, "Finding your catchphrases...", 0.58, generation_id)
        logger.info("[Wrapped] Step 5: Finding top phrases with Gemini...")

        top_phrases = _require_section(_find_top_phrases_with_llm(conversations, user_tz))
        result["top_phrases"] = top_phrases
        logger.info(f"[Wrapped] Step 5 complete: Top phrases found (took {time.time() - step_start:.2f}s)")
        logger.info(f"[Wrapped]   - Top phrases: {len(top_phrases)} found")

        # Step 6: Analyze memorable days with Gemini
        step_start = time.time()
        _update_progress(uid, year, "Finding your memorable days...", 0.65, generation_id)
        logger.info("[Wrapped] Step 6: Analyzing memorable days with Gemini...")

        memorable_days = _require_section(_analyze_memorable_days_with_llm(conversations, user_tz))
        result["memorable_days"] = memorable_days
        logger.info(f"[Wrapped] Step 6 complete: Memorable days analyzed (took {time.time() - step_start:.2f}s)")

        # Step 7: Find funniest event with Gemini
        step_start = time.time()
        _update_progress(uid, year, "Finding your funniest moment...", 0.72, generation_id)
        logger.info("[Wrapped] Step 7: Finding funniest event with Gemini...")

        funniest_event = _require_section(_find_funniest_event_with_llm(conversations, user_tz))
        result["funniest_event"] = funniest_event
        logger.info(f"[Wrapped] Step 7 complete: Funniest event found (took {time.time() - step_start:.2f}s)")

        # Step 8: Find most embarrassing event with Gemini
        step_start = time.time()
        _update_progress(uid, year, "Finding your most cringe moment...", 0.78, generation_id)
        logger.info("[Wrapped] Step 8: Finding most embarrassing event with Gemini...")

        embarrassing_event = _require_section(_find_most_embarrassing_event_with_llm(conversations, user_tz))
        result["most_embarrassing_event"] = embarrassing_event
        logger.info(f"[Wrapped] Step 8 complete: Embarrassing event found (took {time.time() - step_start:.2f}s)")

        # Step 9: Find top buddies with Gemini
        step_start = time.time()
        _update_progress(uid, year, "Finding your top buddies...", 0.80, generation_id)
        logger.info("[Wrapped] Step 9: Finding top buddies with Gemini...")

        top_buddies = _require_section(_find_top_buddies_with_llm(conversations, user_tz))
        result["top_buddies"] = top_buddies
        logger.info(f"[Wrapped] Step 9 complete: Top buddies found (took {time.time() - step_start:.2f}s)")
        logger.info(f"[Wrapped]   - Top buddies: {len(top_buddies)} found")

        # Step 10: Find obsessions (shows, movies, books, celebrities, food)
        step_start = time.time()
        _update_progress(uid, year, "Finding your obsessions...", 0.86, generation_id)
        logger.info("[Wrapped] Step 10: Finding obsessions with Gemini...")

        obsessions = _require_section(_find_obsessions_with_llm(conversations, user_tz))
        result["obsessions"] = obsessions
        logger.info(f"[Wrapped] Step 10 complete: Obsessions found (took {time.time() - step_start:.2f}s)")

        # Step 11: Find movie recommendations
        step_start = time.time()
        _update_progress(uid, year, "Generating movie recommendations...", 0.90, generation_id)
        logger.info("[Wrapped] Step 11: Finding movie recommendations with Gemini...")

        movie_recs = _require_section(_find_movie_recommendations_with_llm(conversations, user_tz))
        result["movie_recommendations"] = movie_recs
        logger.info(f"[Wrapped] Step 11 complete: Movie recommendations found (took {time.time() - step_start:.2f}s)")

        # Step 12: Find struggles and wins
        step_start = time.time()
        _update_progress(uid, year, "Finding your wins and struggles...", 0.94, generation_id)
        logger.info("[Wrapped] Step 12: Finding struggles and wins with Gemini...")

        struggles_wins = _require_section(_find_struggles_and_wins_with_llm(conversations, user_tz))
        result["struggle"] = struggles_wins.get("struggle") or {}
        result["personal_win"] = struggles_wins.get("personal_win") or {}
        logger.info(f"[Wrapped] Step 12 complete: Struggles and wins found (took {time.time() - step_start:.2f}s)")

        # Step 13: Save result
        step_start = time.time()
        _update_progress(uid, year, "Saving your Wrapped...", 0.98, generation_id)
        logger.info("[Wrapped] Step 13: Saving result to Firestore...")

        if not wrapped_db.update_wrapped_status(
            uid, year, WrappedStatus.DONE, result=result, generation_id=generation_id
        ):
            logger.warning(f"[Wrapped] Result for user {uid} not saved: another generation owns the document")
            return
        logger.info(f"[Wrapped] Step 13 complete: Result saved (took {time.time() - step_start:.2f}s)")

        # Step 14: Send notification
        step_start = time.time()
        logger.info("[Wrapped] Step 14: Sending notification...")
        _send_wrapped_ready_notification(uid)
        logger.info(f"[Wrapped] Step 14 complete: Notification sent (took {time.time() - step_start:.2f}s)")

        total_time = time.time() - start_time
        logger.info(f"[Wrapped] ========== Wrapped 2025 generation completed for user {uid} ==========")
        logger.info(f"[Wrapped] Total generation time: {total_time:.2f}s")

    except Exception as e:
        total_time = time.time() - start_time
        logger.error(f"[Wrapped] ========== ERROR generating Wrapped 2025 for user {uid} ==========")
        logger.error(f"[Wrapped] Error after {total_time:.2f}s: {type(e).__name__}")
        wrapped_db.update_wrapped_status(
            uid,
            year,
            WrappedStatus.ERROR,
            error="Failed to generate Wrapped. Please try again later.",
            generation_id=generation_id,
        )


def _completed(action_items: List[Dict[str, Any]]) -> int:
    return sum(1 for item in action_items if item.get("completed", False))


def _compute_all_stats(
    conversations: List[Conversation], total_action_items: int, completed_items: int, user_tz: tzinfo
) -> Dict[str, Any]:
    """Compute all analytics stats from conversations and action item counts."""
    logger.info(
        f"[Wrapped]   - Computing stats from {len(conversations)} conversations, {total_action_items} action items"
    )
    result: Dict[str, Any] = {}

    # === Section 1: Your Year in Numbers ===
    logger.info("[Wrapped]   - Section 1: Year in Numbers...")
    total_conversations = len(conversations)
    result["total_conversations"] = total_conversations

    # Days active (unique days with conversations)
    active_days: Set[date] = set()
    for conv in conversations:
        if conv.created_at:
            active_days.add(_local_time(conv.created_at, user_tz).date())
    result["days_active"] = len(active_days)
    logger.info(f"[Wrapped]     - Days active: {len(active_days)}")

    # Total time
    total_seconds = sum(conversation_duration_seconds(c) or 0.0 for c in conversations)
    result["total_time_hours"] = round(total_seconds / 3600, 1)
    logger.info(
        f"[Wrapped]     - Total time: {result['total_time_hours']} hours across {total_conversations} conversations"
    )

    # === Section 2: What You Talked About ===
    logger.info("[Wrapped]   - Section 2: Topics & Categories...")
    category_counts: Counter[str] = Counter()

    for conv in conversations:
        cat = conv.structured.category.value if conv.structured and conv.structured.category else "other"
        category_counts[cat] += 1

    # Top categories
    top_cats = category_counts.most_common(5)
    result["top_categories"] = [cat for cat, _ in top_cats]
    result["category_breakdown"] = [{"category": cat, "count": count} for cat, count in top_cats]

    # === Section 3: Conversations → Actions ===
    logger.info("[Wrapped]   - Section 3: Action Items...")
    logger.info(f"[Wrapped]     - {completed_items}/{total_action_items} action items completed")

    result["total_action_items"] = total_action_items
    result["completed_action_items"] = completed_items
    result["action_items_completion_rate"] = completed_items / total_action_items if total_action_items > 0 else 0

    # === Section 4: Voice Patterns ===
    logger.info("[Wrapped]   - Section 4: Voice Patterns...")
    # Signature phrases
    phrase_counts = _find_signature_phrases(conversations)
    logger.info(f"[Wrapped]     - Found {len(phrase_counts)} signature phrases")
    if phrase_counts:
        top_phrase = max(phrase_counts.items(), key=lambda x: x[1])
        result["signature_phrase"] = {
            "phrase": top_phrase[0],
            "count": top_phrase[1],
        }
    else:
        result["signature_phrase"] = None

    # Note: Decision style and top phrases computed via LLM in main function

    logger.info("[Wrapped]   - All stats computed successfully")
    return result


def _send_wrapped_ready_notification(uid: str):
    """Send push notification that Wrapped is ready."""
    try:
        send_notification(
            user_id=uid,
            title="omi",
            body="Your Wrapped 2025 is ready! 🎁",
            data={
                "type": "wrapped_ready",
                "year": "2025",
                "navigate_to": "/wrapped/2025",
            },
        )
        logger.info(f"[Wrapped] Notification sent successfully to user {uid}")
    except Exception as e:
        logger.error(f"[Wrapped] ERROR: Failed to send notification to user {uid}: {type(e).__name__}")
