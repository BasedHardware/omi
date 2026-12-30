package batchconv

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// merged reports whether a row was absorbed by another conversation. Such a row is marked deleted.
func merged(fields map[string]any) bool { return value[string](fields, mergedInto) != "" }

// givenAway also covers a merge that has copied this row's words and has yet to replace the row.
// Words written meanwhile would go with it.
func givenAway(fields map[string]any) bool {
	return merged(fields) || value[string](fields, "transcript_corrections_moved_to") != ""
}

// refused returns the speech a conversation must not gain, or nil when all of it may be published.
// The caller read the row in the transaction that would publish, so a concurrent merge or share
// either stops that write or sees its words already there.
func refused(tx *docstore.Tx, row session.Session, stored map[string]any, chunks []session.Chunk) error {
	published := value[int64](stored, "sync_batch_session_revision")
	closed := session.ClosedError{}
	switch {
	case givenAway(stored):
		gone, err := tx.ConversationDeleted(row.UID, row.ConversationID)
		if err != nil {
			return err
		}
		if gone {
			return session.ErrDeleted
		}
	case published >= row.Revision || !takesNoSpeech(stored, published):
		return nil
	default:
		closed.Untouched = published == 0
	}
	for _, c := range chunks {
		if c.ResultRevision <= published {
			continue
		}
		if !givenAway(stored) && row.Live && withinRecording(stored, row, c) {
			closed.Rest = true
			continue
		}
		if err := classifyRefusal(&closed, c); err != nil {
			return err
		}
	}
	if row.Live || closed.Rest {
		closed.Untouched = false
	}
	if len(closed.Keys) == 0 && len(closed.BlockedRetries) == 0 && !givenAway(stored) {
		return nil
	}
	return closed
}

// Python keeps new speech out of a row its owner has shared or edited. An edit of a row that shows
// no speech yet does not refuse the speech it was made for. A share always does. A stored zero is
// a row published before this upload was bound to it (bindLive); an absent revision is not.
func takesNoSpeech(stored map[string]any, published int64) bool {
	if visibility := value[string](stored, "visibility"); visibility != "" && visibility != "private" {
		return true
	}
	if published == 0 && (stored[sessionRevision] == nil || !truthy(stored["has_content"])) {
		return false
	}
	for _, field := range []string{"user_title", "starred", "folder_user_set", "has_transcript_corrections"} {
		if truthy(stored[field]) {
			return true
		}
	}
	return false
}

// A live recording already shows its own words, so their batch version may replace them. So may
// audio that names the recording.
func withinRecording(stored map[string]any, row session.Session, c session.Chunk) bool {
	if row.Metadata.ConversationID != "" {
		return true
	}
	start, finish := value[time.Time](stored, "started_at"), value[time.Time](stored, "finished_at")
	return !partTime(c.CaptureEnd).Before(start) && (finish.IsZero() || !partTime(c.CaptureStart).After(finish))
}

// Retried speech was authorized for this session only.
func classifyRefusal(closed *session.ClosedError, c session.Chunk) error {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return session.ErrInvalid
	}
	if meta.PhoneRetry {
		closed.BlockedRetries = append(closed.BlockedRetries, c.Key)
	} else {
		closed.Keys = append(closed.Keys, c.Key)
	}
	return nil
}
