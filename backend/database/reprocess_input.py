"""Bind a reprocess to both the captured speech and the owner's view of it."""

from dataclasses import dataclass, field

from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable

from database import review_store
from database.conversations_v3_fence import ProcessingPersistenceFenced


class ReprocessEditsUnavailable(ProcessingPersistenceFenced):
    stage = 'transcript_edits_unavailable'


@dataclass(frozen=True)
class ReprocessInput:
    scope: str
    captured: str
    projected: str | None
    correction_version: str | None
    speakers: str
    # Lists the save kept from the stored row. The caller's notes must follow them.
    retained: dict = field(default_factory=dict, compare=False, repr=False, init=False)

    @classmethod
    def capture(cls, uid, row):
        from utils.agent_capabilities.transcripts import originals
        from utils.conversations.speaker_resolution_inputs import transcript_membership

        scope = review_store.fingerprint((uid, row['id']))
        speakers = review_store.fingerprint(row.get('manual_speaker_assignments') or {})
        segments = row.get('transcript_segments') or []
        if not row.get('has_transcript_corrections'):
            return cls(scope, transcript_membership(segments), None, None, speakers)
        # A failed projection deliberately falls back to uncorrected text for display.
        # Never use that fallback as input to the notes model.
        if not segments or any('original_text' not in segment for segment in segments):
            raise review_store.ReviewConflict('Correction projection unavailable')
        overlay = row.get('transcript_correction_overlay')
        if overlay is None:
            from utils.agent_capabilities.transcripts import load_overlay_document

            overlay = load_overlay_document(uid, row['id'])
        return cls(
            scope,
            transcript_membership(originals(segments)),
            transcript_membership(segments),
            review_store.fingerprint(overlay),
            speakers,
        )

    def matches(self, uid, existing, current, transaction):
        from utils.agent_capabilities.transcripts import apply_entries, load_overlay_document
        from utils.conversations.speaker_resolution_inputs import transcript_membership

        if self.captured != transcript_membership(current):
            return False
        if self.projected is None:
            return True
        overlay = existing.get('transcript_correction_overlay')
        if overlay is None:
            try:
                overlay = load_overlay_document(uid, existing['id'], transaction=transaction)
            except (review_store.ReviewConflict, DeadlineExceeded, ServiceUnavailable) as error:
                raise ReprocessEditsUnavailable('transcript_edits_unavailable') from error
        if self.correction_version != review_store.fingerprint(overlay):
            return False
        # The read projection can fall back to uncorrected speech. Never certify that
        # fallback as the user's input. Legacy rows keep the edits in a separate doc.
        entries = review_store.require_doc(uid, overlay)['source']
        return self.projected == transcript_membership(apply_entries(current, entries))

    def accepts(self, uid, incoming, existing, transaction):
        from database.conversations import decode_manual_speaker_assignments, decode_transcript_segments_verified

        self.retained.clear()  # A transaction retry decides again.
        if self.scope != review_store.fingerprint((uid, incoming['id'])):
            return False
        if bool(existing.get('has_transcript_corrections')) != (self.projected is not None):
            return False
        speakers = decode_manual_speaker_assignments(
            uid, existing.get('manual_speaker_assignments'), bool(existing.get('manual_speaker_assignments_compressed'))
        )
        if self.speakers != review_store.fingerprint(speakers):
            return False
        current = decode_transcript_segments_verified(
            uid, existing.get('transcript_segments', []), bool(existing.get('transcript_segments_compressed'))
        )
        if not self.matches(uid, existing, current, transaction):
            return False
        if self.projected is None:
            return True
        # A speaker pass on the projected text can only certify the exact projection
        # it consumed. Persist the matching original receipt alongside the original words.
        resolution = incoming.get('speaker_resolution') or {}
        expected = resolution.get('input_membership_sha256')
        if expected:
            if expected not in (self.projected, self.captured):
                return False
            resolution['input_membership_sha256'] = self.captured
        return True
