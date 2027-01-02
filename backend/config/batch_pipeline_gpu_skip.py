"""Kill switches for skipping batch GPU work that cannot change output.

Read at the call boundary. Speech-only diarization ships on (unset is on; only
``false`` disables it). The short single-speaker skip ships OFF: only ``true``
enables it, after the prod-revision qualification in batch_pipeline_runtime.md.
"""

from config.refactor_modes import default_on


def diarize_speech_only_enabled() -> bool:
    """Diarize padded VAD/word evidence only, mapped back to capture clocks."""
    return default_on('BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED')
