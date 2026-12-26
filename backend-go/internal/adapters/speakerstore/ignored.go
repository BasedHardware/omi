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
	var voices []speakers.IgnoredVoice
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var state fields
		if _, readErr := tx.Get([]string{"speaker_tag_prompts", "state"}, &state); readErr != nil {
			return readErr
		}
		raw, ok := state["ignored_voices"].(fields)
		if !ok && truthy(state["ignored_voices"]) {
			return speakers.ErrInvalidState
		}
		markers := ignoredMarkers(raw)
		visible, readErr := s.visibleConversations(tx, now, markers)
		if readErr != nil {
			return readErr
		}
		voices = make([]speakers.IgnoredVoice, 0, min(len(markers), 50))
		for _, marker := range markers {
			if row, exists := visible[marker.id]; exists {
				voice, err := marker.voice(row, now)
				if err != nil {
					return err
				}
				voices = append(voices, voice)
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
		// Python bool is a subclass of int.
		if flag, isBool := row["speaker_id"].(bool); isBool {
			ok = true
			if flag {
				speaker = 1
			}
		}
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
	return markers
}

func (s *Store) visibleConversations(tx docstore.TenantReadTx, now time.Time, markers []ignoredMarker) (map[string]fields, error) {
	ids := make([]string, 0, len(markers))
	seen := make(map[string]bool)
	for _, m := range markers {
		if !seen[m.id] && docstore.StorableID(m.id) {
			seen[m.id] = true
			ids = append(ids, m.id)
		}
	}
	rows, err := tx.GetMany(conversations, ids)
	if err != nil {
		return nil, err
	}
	result := make(map[string]fields, len(ids))
	visible := ids[:0]
	for i, row := range rows {
		ok, visibilityErr := s.Visible(row.Fields, now)
		if visibilityErr != nil {
			return nil, visibilityErr
		}
		if ok {
			result[ids[i]] = row.Fields
			visible = append(visible, ids[i])
		}
	}
	// As in conversation_markers.deleted_ids, a single empty probe
	// covers the entire batch when the owner has no deletion markers.
	if len(visible) >= 10 {
		probe, probeErr := tx.ScanChildren(nil, docstore.GroupScan{
			Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1,
		})
		if probeErr != nil {
			return nil, probeErr
		}
		if len(probe) == 0 {
			return result, nil
		}
	}
	deleted, err := tx.DeletedConversations(visible)
	if err != nil {
		return nil, err
	}
	for id, gone := range deleted {
		if gone {
			delete(result, id)
		}
	}
	return result, nil
}

func (m ignoredMarker) voice(row fields, now time.Time) (speakers.IgnoredVoice, error) {
	structured, ok := row["structured"].(fields)
	if !ok && truthy(row["structured"]) {
		return speakers.IgnoredVoice{}, speakers.ErrInvalidState
	}
	title, ok := structured["title"].(string)
	if !ok && truthy(structured["title"]) {
		return speakers.IgnoredVoice{}, speakers.ErrInvalidState
	}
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
		Title: strings.TrimSpace(title), StartedAt: startedAt,
	}, nil
}
