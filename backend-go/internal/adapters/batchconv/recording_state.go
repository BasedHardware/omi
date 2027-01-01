package batchconv

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func stampTranscript(fields map[string]any, sid string, segments int) {
	state := "words_saved"
	if segments == 0 {
		state = "silent"
	}
	stampRecording(fields, state, sid)
}

func stampRecording(fields map[string]any, state, sid string) {
	fields["go_recording_state"], fields["go_recording_session"], fields["allowance_held"] = state, sid, state == "held"
	if state == "held" {
		fields["transcription_admission"] = "allowance_held"
	}
	if state == "words_saved" || state == "silent" {
		fields["transcription_admission"] = nil
	}
	if state == "failed" {
		fields["transcription_admission"] = nil
		fields["status"], fields["tile_state"], fields["home_step"] = "completed", "failed", "failed"
	}
}

// RecordingState preserves the binding for retry, even when no words survived.
func (s SessionWriter) RecordingState(ctx context.Context, a queue.Admitting, row session.Session, state string) error {
	if a.Tenant() != row.UID {
		return docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", row.ConversationID)
	if err != nil {
		return err
	}
	return s.tx(ctx, a, "recording_state", func(tx *docstore.Tx) error {
		var m map[string]any
		found, err := s.read(tx, "recording_state", ref, &m)
		if err != nil {
			return err
		}
		if !found || truthy(m["deleted"]) || truthy(m["discarded"]) || merged(m) || session.RetainedCapture(m) || truthy(m["legal_hold"]) {
			return session.ErrDeleted
		}
		if row.Kind != session.NativeRecord && m[sessionBinding] != row.ID {
			return session.ErrDeleted
		}
		if truthy(m["has_content"]) || truthy(m["summary_output_present"]) {
			return session.ErrInvalid
		}
		fields := map[string]any{}
		stampRecording(fields, state, row.ID)
		if state == "transcribing" {
			if m["go_recording_session"] != row.ID {
				return session.ErrDeleted
			}
			fields["status"], fields["tile_state"], fields["home_step"] = "processing", "live", "transcribing"
		}
		return tx.Update(ref, fields)
	})
}
