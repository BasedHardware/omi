"""Default-off switches for low-reach background LLM work (Margin deletion audit, 2026-12-17). No IO at import.

Each switch is off unless its env value is exactly ``true`` (trimmed, case-folded), read per call.
Off skips only the automatic background LLM call; the user-facing CRUD and explicit routes stay intact.
"""

import os

# Automatic folder assignment after conversation processing (Features.CONVERSATION_FOLDER).
AUTO_FOLDER = 'OMI_AUTO_FOLDER_ENABLED'
# Background goal-progress extraction after conversation processing and after each chat message.
GOALS_LLM = 'OMI_GOALS_LLM_ENABLED'


def _on(name: str) -> bool:
    return os.getenv(name, 'false').strip().lower() == 'true'


def auto_folder_enabled() -> bool:
    return _on(AUTO_FOLDER)


def goals_background_llm_enabled() -> bool:
    return _on(GOALS_LLM)
