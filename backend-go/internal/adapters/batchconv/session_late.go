package batchconv

import (
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// lateCardLimit bounds the cards read around a late recording. Past it a recording is shown
// rather than hidden.
const lateCardLimit = 16

// lateSpeech is what a session needs to publish speech too old for automatic notes: the
// lines Home's cards already carry at its time, on the session's clock.
type lateSpeech struct{ carried []rules.AssignmentRow }

func (l *lateSpeech) publish(fields, stored map[string]any) {
	if l != nil && fields["has_content"] == true {
		rules.PublishLateSession(fields, stored, l.carried)
	}
}

// isLate reports whether this flush settles a late recording: the session's own row, at its
// first text or while it still has only the server's stand-in title. A row that is being
// processed again, or that has notes, belongs to someone else.
func (s SessionWriter) isLate(row session.Session, stored map[string]any) bool {
	if row.Live || row.ConversationID != row.ID || row.Metadata.UntrustedCapture ||
		!rules.LateSession(stored, partTime(row.CaptureStart), s.Clock.Now()) {
		return false
	}
	blocked := value[string](stored, "summary_blocked_reason")
	standIn := stored["status"] == "completed" && summaryStandIn(stored) &&
		(blocked == "" || blocked == "historical_on_open")
	return openPlaceholder(stored) || standIn
}

// summaryStandIn reports whether a row still has only the server's stand-in for notes.
func summaryStandIn(row map[string]any) bool {
	return value[string](asMap(row["structured"]), "title_provenance") == "server_minimum" &&
		!truthy(row["summary_output_present"]) && row["summary_completed_at"] == nil
}

// readLate reads the lines of the cards Home shows during the recording. A card it cannot
// read carries nothing, so the recording is shown.
func (s SessionWriter) readLate(tx *docstore.Tx, row session.Session) (*lateSpeech, error) {
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return nil, err
	}
	cards, err := tx.ScanChildren(user, docstore.GroupScan{Collection: "conversations", Limit: lateCardLimit,
		Filters: []docstore.Filter{{Field: "started_at", Operator: "<=", Value: partTime(row.CaptureEnd)}},
		Orders:  []docstore.ScanOrder{{Field: "started_at", Descending: true}}, FullDocument: true})
	s.count("flush", "read", max(1, len(cards)))
	if err != nil {
		return nil, err
	}
	start := partTime(row.CaptureStart)
	late := &lateSpeech{}
	for _, card := range cards {
		id := relativeConversation(card.Path)
		if id == row.ID || !cardShown(card.Fields) || value[time.Time](card.Fields, "finished_at").Before(start) {
			continue
		}
		stored, _, err := s.readParts(tx, row.UID, id, card.Fields)
		if err == nil {
			stored, err = decode(s.Codec, row.UID, stored)
		}
		if errors.Is(err, crypt.ErrUnreadable) || errors.Is(err, ErrPartsUnavailable) {
			continue
		}
		if err != nil {
			return nil, err
		}
		late.carried = append(late.carried, rules.SessionClock(
			value[[]any](stored, transcriptField), value[time.Time](card.Fields, "started_at"), start)...)
	}
	return late, nil
}

// cardShown reports whether Home already shows a conversation's words for good. Anything
// that may still leave Home does not count.
func cardShown(row map[string]any) bool {
	return row["status"] == "completed" && !truthy(row["deleted"]) && !truthy(row["discarded"]) && row["recording"] != true &&
		!truthy(row["home_hidden"]) && row["home_list_visible"] != false && !isPrePairingQuarantined(row) &&
		asMap(row["relevance_decision"])["verdict"] != "discard" && row["summary_blocked_reason"] != "content_below_floor" &&
		!summaryStandIn(row)
}
