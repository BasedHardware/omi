// Package speakerstore implements the speakers unit's Firestore and signed-URL ports.
package speakerstore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type fields = map[string]any

const conversations = "conversations"

// Store owns speaker metadata under one fenced user subtree.
type Store struct {
	docs             *docstore.Store
	hideSettlingRows bool
}

// New uses the configured HOME_HIDE_BELOW_FLOOR_ROWS value for conversation visibility.
func New(docs *docstore.Store, hideSettlingRows bool) *Store {
	return &Store{docs: docs, hideSettlingRows: hideSettlingRows}
}

func stateRef(owner string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "speaker_tag_prompts", "state")
}

// Settings reads the two settings from the root snapshot, with Python's default-true behavior.
func (s *Store) Settings(ctx context.Context, call apix.Call) (speakers.VoiceSettings, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return speakers.VoiceSettings{}, err
	}
	var row fields
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &row)
		return readErr
	})
	return speakers.VoiceSettings{
		PromptsEnabled: defaultTrue(row["speaker_tag_prompts_enabled"]),
		SaveOther:      defaultTrue(row["save_other_voice_profiles"]),
	}, err
}

func defaultTrue(value any) bool { return value == nil || truthy(value) }

func field[T any](row fields, key string) T {
	if value, ok := row[key].(T); ok {
		return value
	}
	return *new(T)
}

func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) != 0
	case fields:
		return len(v) != 0
	default:
		return true
	}
}

func timestamp(value any) time.Time {
	switch v := value.(type) {
	case time.Time:
		return v
	case string:
		raw := strings.TrimSpace(v)
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02 15:04:05Z07:00", "2006-01-02T15:04:05", "2006-01-02 15:04:05", time.DateOnly} {
			if parsed, err := time.Parse(layout, raw); err == nil {
				return parsed
			}
		}
	}
	return time.Time{}
}

func wireTime(value time.Time) string {
	if value.IsZero() {
		return ""
	}
	if value.Nanosecond()/1000 != 0 {
		return value.Format("2006-01-02T15:04:05.000000Z07:00")
	}
	return value.Format(time.RFC3339)
}

func updateState(tx *docstore.Tx, ref docstore.Ref, exists bool, update fields) error {
	if exists {
		return tx.Update(ref, update)
	}
	return tx.Create(ref, update)
}
