package speakerstore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// IgnoredVoices reads the marker state and its referenced conversations in one fenced snapshot.
func (s *Store) IgnoredVoices(ctx context.Context, call apix.Call, now time.Time) ([]speakers.IgnoredVoice, error) {
	owner := call.Tenant()
	ref, err := stateRef(owner)
	if err != nil {
		return nil, err
	}
	var voices []speakers.IgnoredVoice
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		var state fields
		if _, readErr := tx.Get(ref, &state); readErr != nil {
			return readErr
		}
		markers := ignoredMarkers(field[fields](state, "ignored_voices"))
		visible, readErr := s.visibleConversations(tx, owner, now, markers)
		if readErr != nil {
			return readErr
		}
		voices = make([]speakers.IgnoredVoice, 0, min(len(markers), 50))
		for _, marker := range markers {
			if row, exists := visible[marker.id]; exists {
				voices = append(voices, marker.voice(row, now))
			}
			if len(voices) == 50 {
				break
			}
		}
		return nil
	})
	return voices, err
}

type ignoredMarker struct {
	id        string
	speaker   int64
	ignoredAt time.Time
}

func ignoredMarkers(raw fields) []ignoredMarker {
	markers := make([]ignoredMarker, 0, len(raw))
	for _, value := range raw {
		row, ok := value.(fields)
		if !ok {
			continue
		}
		id := field[string](row, "conversation_id")
		speaker, ok := row["speaker_id"].(int64)
		if id != "" && ok {
			markers = append(markers, ignoredMarker{id: id, speaker: speaker, ignoredAt: timestamp(row["ignored_at"])})
		}
	}
	slices.SortFunc(markers, func(a, b ignoredMarker) int {
		if cmp := b.ignoredAt.Compare(a.ignoredAt); cmp != 0 {
			return cmp
		}
		if cmp := strings.Compare(a.id, b.id); cmp != 0 {
			return cmp
		}
		switch {
		case a.speaker < b.speaker:
			return -1
		case a.speaker > b.speaker:
			return 1
		default:
			return 0
		}
	})
	return markers[:min(len(markers), 200)]
}

func (s *Store) visibleConversations(tx *docstore.Tx, owner string, now time.Time, markers []ignoredMarker) (map[string]fields, error) {
	result := make(map[string]fields, len(markers))
	seen := make(map[string]bool, len(markers))
	for _, marker := range markers {
		if seen[marker.id] {
			continue
		}
		seen[marker.id] = true
		ref, err := docstore.Doc("users", owner, conversations, marker.id)
		if err != nil {
			continue
		}
		var row fields
		if _, err := tx.Get(ref, &row); err != nil {
			return nil, err
		}
		if !s.visible(row, now) {
			continue
		}
		if id, exists := row["id"]; !exists || id == marker.id {
			result[marker.id] = row
		}
	}
	return result, nil
}

func (m ignoredMarker) voice(row fields, now time.Time) speakers.IgnoredVoice {
	ignoredAt := m.ignoredAt
	if ignoredAt.IsZero() {
		ignoredAt = now
	}
	start := row["started_at"]
	if !truthy(start) {
		start = row["created_at"]
	}
	var startedAt *string
	if stamp := wireTime(timestamp(start)); stamp != "" {
		startedAt = &stamp
	}
	return speakers.IgnoredVoice{
		ConversationID: m.id, SpeakerID: m.speaker, IgnoredAt: wireTime(ignoredAt),
		Title: strings.TrimSpace(field[string](field[fields](row, "structured"), "title")), StartedAt: startedAt,
	}
}
