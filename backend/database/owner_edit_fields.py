"""Conversation field names stamped by owner edits, shared across storage guards without secret/client imports."""

ACTION_ITEMS_EDIT_REVISION = 'user_action_items_revision'
EVENTS_EDIT_REVISION = 'user_events_revision'

# Fields whose presence means the owner acted on a row (or another conversation absorbed it).
OWNER_EDIT_FIELDS = (
    'user_title',
    'user_overview',
    'user_corrections',
    'has_transcript_corrections',
    'transcript_correction_overlay',
    'manual_speaker_assignments',
    'starred',
    'folder_user_set',
    'photos',
    'has_photos',
    'sync_relevance_user_kept',
    'v3_claims_transferred_to',
    ACTION_ITEMS_EDIT_REVISION,
    EVENTS_EDIT_REVISION,
)
