"""Shared output-language prompt pin for topics, recaps, notifications and integrations.

Moved from ``config.episodes`` (SCA-5535); the env name is unchanged.
"""

from __future__ import annotations

from config.refactor_modes import default_on as modes_default_on

EPISODE_OUTPUT_LANGUAGE_PIN_ENV = 'EPISODE_OUTPUT_LANGUAGE_PIN'


def episode_output_language_pinned() -> bool:
    """Whether the shared output-language prompt pin is enabled.

    The kill switch also covers provisional conversation topics, daily recaps, voice
    answers, and proactive notification prompts so one setting rolls the prompt changes back.
    Unknown values stay on. Off restores each surface's legacy prompt wording and
    the former cohort-gated episode language behavior.
    """
    return modes_default_on(EPISODE_OUTPUT_LANGUAGE_PIN_ENV)
