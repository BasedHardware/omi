// Package speakerstore implements the speakers unit's Firestore and signed-URL ports.
package speakerstore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type fields = map[string]any

const conversations = "conversations"

// Store owns speaker metadata under one fenced user subtree.
type Store struct {
	docs             *docstore.Store
	Visible          func(map[string]any, time.Time) (bool, error)
	hideSettlingRows bool
}

// New uses the configured HOME_HIDE_BELOW_FLOOR_ROWS value for conversation visibility.
func New(docs *docstore.Store, hideSettlingRows bool) *Store {
	s := &Store{docs: docs, hideSettlingRows: hideSettlingRows}
	s.Visible = func(row fields, now time.Time) (bool, error) { return s.visible(row, now), nil }
	return s
}

func stateRef(owner string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "speaker_tag_prompts", "state")
}

// Settings reads the two settings from the root snapshot, with Python's default-true behavior.
func (s *Store) Settings(ctx context.Context, call apix.Call) (speakers.VoiceSettings, error) {
	var row fields
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		_, readErr := tx.Get(nil, &row)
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

func truthy(value any) bool { return pyvalue.Truthy(value) }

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
