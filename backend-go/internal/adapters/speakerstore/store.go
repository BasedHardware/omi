// Package speakerstore implements the speakers unit's Firestore and signed-URL ports.
package speakerstore

import (
	"context"
	"time"

	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type fields = map[string]any

const conversations = "conversations"

// Store owns speaker metadata under one fenced user subtree.
type Store struct {
	docs              *docstore.Store
	Visible           func(map[string]any, time.Time) (bool, error)
	PrepareTitles     func(docstore.TenantReadTx, map[string]fields, time.Time, string, string, string)
	FreeHistory       func(context.Context, apix.Call) (string, bool)
	hideSettlingRows  bool
	EmbeddingBucket   string
	EmbeddingStorage  func() (*storage.Service, error)
	MatchThreshold    float64
	CheckGate         func(map[string]any, string, time.Time) error
	Clock             clock.Clock
	Codec             crypt.Codec
	DisableAutoEnroll bool
	Reveal            func(crypt.Codec, string, any, bool) (any, error)
	StageConversation func(*docstore.Tx, finalization.Ref, docstore.Ref, map[string]any, time.Time) error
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

func updateState(tx *docstore.Tx, ref docstore.Ref, exists bool, update fields) error {
	if exists {
		return tx.Update(ref, update)
	}
	return tx.Create(ref, update)
}

func timestamp(value any) time.Time {
	t, _ := pyvalue.Timestamp(value)
	return t
}
