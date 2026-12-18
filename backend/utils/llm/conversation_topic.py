"""Backend-owned fast topic line (emoji + short title) for a finished conversation.

Desktop clients used to build this prompt themselves and call Anthropic Haiku so a
just-saved conversation would not sit untitled while full processing ran. The prompt,
the model and the output contract now live here, behind ``get_llm('conv_structure')``.
"""

from typing import Any, Optional, cast, Sequence, Mapping
from config.llm_spend import topic_deterministic_short_enabled
from config.output_language import episode_output_language_pinned
from config.refactor_modes import serving_for
from utils.llm.byok_errors import CONVERSATION_TOPIC_TAG
from utils.llm.gateway_error_contract import (
    BYOK_QUOTA_FAILURE_CLASS,
    classify_conversation_topic_byok_failure,
    log_byok_provider_failure,
)
from utils.llm.output_language import language_preference, normalize_language
from utils.llm.notes_language_inputs import in_profile_segments
from utils.llm.notes_short_clip import NOTES_MIN_WORDS
from utils.conversations.deterministic_minimum import first_sentence, truncate_on_word_boundary
from utils.conversations.relevance_rules import transcript_word_count

from prometheus_client import Counter

from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field

from utils.llm.usage_tracker import Features, track_usage
from .clients import get_llm
import logging

logger = logging.getLogger(__name__)

MAX_TRANSCRIPT_CHARS = 4_000

DETERMINISTIC_ANSWERS = Counter(
    'conversation_topic_deterministic_total',
    'Topic requests answered without a model call, by bounded reason',
    ['reason'],
)


class ConversationTopic(BaseModel):
    emoji: str = Field(description="One emoji that captures the topic", default="")
    title: str = Field(description="Short title, at most 5 words", default="")


class ConversationTopicByokInvalidKeyError(Exception):
    """The caller's provider account rejected the key used to generate the topic."""


class ConversationTopicByokQuotaError(Exception):
    """OpenRouter or the gateway reported exhausted quota on the caller's key."""


_CONVERSATION_TOPIC_PROMPT = """Summarize this conversation as a topic.
Output only structured data matching the format instructions.

RULES:
- emoji: exactly one emoji that vividly reflects the core subject, mood or outcome. Prefer specific over generic.
- title: at most 5 words, no trailing punctuation, no quotes.
- Do not invent participants or topics that are not in the transcript.

TRANSCRIPT:
{transcript}

{format_instructions}
"""


def generate_conversation_topic(
    uid: str,
    transcript: str,
    *,
    conversation_language: str | None = None,
    segments: Sequence[Mapping[str, Any]] | None = None,
) -> Optional[ConversationTopic]:
    """Generate a provisional emoji and short title through ``get_llm('conv_structure')``.

    Returns an empty topic for an empty transcript. Raises
    ``ConversationTopicByokInvalidKeyError`` for a classified Gemini BYOK key rejection
    or ``ConversationTopicByokQuotaError`` for OpenRouter or gateway BYOK quota failures.
    Returns ``None`` for other model-call failures or when parsing fails.
    """
    if serving_for('NOTES_PACKET_V2_MODE', uid) and segments is not None:
        transcript = ' '.join(str(segment.get('text') or '') for segment in in_profile_segments(segments))
    language_pin_enabled = episode_output_language_pinned()
    capture_language = normalize_language(conversation_language) if language_pin_enabled else ''
    preference = language_preference(uid) if language_pin_enabled else ''
    output_language = (preference or capture_language or 'en') if language_pin_enabled else ''
    text = (transcript or "").strip()
    if not text:
        return ConversationTopic(emoji="", title="")
    if (
        (serving_for('NOTES_PACKET_V2_MODE', uid) or topic_deterministic_short_enabled())
        and transcript_word_count(text) < NOTES_MIN_WORDS
        and (
            not language_pin_enabled or capture_language == output_language or (not capture_language and not preference)
        )
    ):
        # An under-a-dozen-word transcript cannot earn its emoji-plus-title model
        # call: the deterministic first sentence is the same answer the notes
        # pipeline already serves for short clips, and full processing overwrites
        # this provisional title anyway.
        DETERMINISTIC_ANSWERS.labels(reason='short_transcript').inc()
        return ConversationTopic(emoji='', title=truncate_on_word_boundary(first_sentence(text)))
    text = text[:MAX_TRANSCRIPT_CHARS]

    try:
        parser = PydanticOutputParser(pydantic_object=ConversationTopic)
        prompt = _CONVERSATION_TOPIC_PROMPT.format(
            transcript=text,
            format_instructions=parser.get_format_instructions(),
        )
        if language_pin_enabled:
            prompt = f'Write all output in {output_language}. Keep names and quoted words verbatim.\n\n' + prompt
        with track_usage(uid, Features.CONVERSATION_STRUCTURE):
            response = get_llm('conv_structure').invoke(prompt, config={'tags': [CONVERSATION_TOPIC_TAG]})
        try:
            parsed = parser.parse(cast(str, cast(Any, response).content))
        except Exception as e:
            logger.error("Error parsing conversation topic: %s", type(e).__name__)
            return None
    except Exception as error:
        failure = classify_conversation_topic_byok_failure(error)
        if failure:
            log_byok_provider_failure(failure, route=CONVERSATION_TOPIC_TAG)
            if failure.failure_class == BYOK_QUOTA_FAILURE_CLASS:
                raise ConversationTopicByokQuotaError() from None
            raise ConversationTopicByokInvalidKeyError() from None
        logger.exception("Error generating conversation topic for uid=%s", uid)
        return None

    emoji = parsed.emoji.strip()
    title = parsed.title.strip()
    return ConversationTopic(emoji=emoji, title=title)
