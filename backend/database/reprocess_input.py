"""Bind a reprocess to both the captured speech and the owner's view of it."""

from dataclasses import dataclass

from database import review_store


@dataclass(frozen=True)
class ReprocessInput:
    scope: str
    captured: str | None
    projected: str | None
    correction_version: str | None
    speakers: str

    @classmethod
    def capture(cls, uid, row):
        from utils.agent_capabilities.transcripts import originals
        from utils.conversations.speaker_resolution_inputs import transcript_membership

        scope = review_store.fingerprint((uid, row['id']))
        speakers = review_store.fingerprint(row.get('manual_speaker_assignments') or {})
        if not row.get('has_transcript_corrections'):
            return cls(scope, None, None, None, speakers)
        segments = row['transcript_segments']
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
        overlay = existing.get('transcript_correction_overlay')
        if overlay is None:
            overlay = load_overlay_document(uid, existing['id'], transaction=transaction)
        if self.correction_version != review_store.fingerprint(overlay):
            return False
        # The read projection can fall back to uncorrected speech. Never certify that
        # fallback as the user's input. Legacy rows keep the edits in a separate doc.
        entries = review_store.require_doc(uid, overlay)['source']
        return self.projected == transcript_membership(apply_entries(current, entries))
