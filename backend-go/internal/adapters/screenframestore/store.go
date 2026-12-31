// Package screenframestore persists screen activity and frame custody metadata.
package screenframestore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"path"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Store is the owner-fenced Firestore adapter for screen activity and frame metadata.
type Store struct {
	Docs  *docstore.Store
	Clock clock.Clock
	Codec crypt.Codec
}

func (s Store) now() time.Time { return s.Clock.Now().UTC().Truncate(time.Microsecond) }

func ownerRef(owner string, suffix ...string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, suffix...)
}

func tenantRow(tx docstore.TenantReadTx, path ...string) (map[string]any, error) {
	var row map[string]any
	_, err := tx.Get(path, &row)
	return row, err
}

func tenantConversation(tx docstore.TenantReadTx, id string) (map[string]any, error) {
	row, err := tenantRow(tx, "conversations", id)
	if err != nil {
		return nil, err
	}
	if missingConversation(row) {
		return nil, screenframes.ErrMissing
	}
	markers, err := tx.GetMany(deletedConversations, docstore.ConversationMarkerIDs(id, row))
	if err != nil {
		return nil, err
	}
	for _, marker := range markers {
		if marker.Exists {
			return nil, screenframes.ErrMissing
		}
	}
	return row, nil
}

// deletedConversations holds the markers of deleted conversations. A marker outlives a row that a
// late writer brings back, so the row alone does not show that the conversation still exists.
const deletedConversations = "deleted_conversations"

func missingConversation(row map[string]any) bool {
	return row == nil || playback.Quarantined(row) || (row["deleted"] != nil && row["deleted"] != false)
}

func (s Store) write(ctx context.Context, call apix.Call, fn func(*docstore.Tx, string) error) error {
	owner := call.Tenant()
	return s.Docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error { return fn(tx, owner) })
}

func load(tx *docstore.Tx, ref docstore.Ref) (map[string]any, error) {
	var row map[string]any
	_, err := tx.Get(ref, &row)
	return row, err
}

func field[T any](fields map[string]any, name string) T {
	value, ok := fields[name].(T)
	if !ok {
		var zero T
		return zero
	}
	return value
}

func text(fields map[string]any, name string) string { return field[string](fields, name) }

func integer(fields map[string]any, name string) int64 { return field[int64](fields, name) }

func boolField(fields map[string]any, name string, fallback bool) bool {
	if fields[name] == nil {
		return fallback
	}
	return field[bool](fields, name)
}

func digest(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}

func generation(tx *docstore.Tx, owner string, expected int64) error {
	ref, err := ownerRef(owner, "account_cutover", "state")
	if err != nil {
		return err
	}
	row, err := load(tx, ref)
	return checkGeneration(row, err, owner, expected)
}

func readGeneration(tx docstore.TenantReadTx, owner string, expected int64) error {
	row, err := tenantRow(tx, "account_cutover", "state")
	return checkGeneration(row, err, owner, expected)
}

func checkGeneration(row map[string]any, err error, owner string, expected int64) error {
	if err != nil {
		return screenframes.ErrGeneration
	}
	if row == nil && expected == 0 {
		return nil
	}
	if row == nil || !validGeneration(row, owner, expected) {
		return screenframes.ErrGeneration
	}
	return nil
}

func validGeneration(row map[string]any, owner string, expected int64) bool {
	if text(row, "uid") != owner || expected < 0 {
		return false
	}
	if version := row["schema_version"]; version != nil && version != int64(1) {
		return false
	}
	switch text(row, "state") {
	case "", "legacy", "migrating", "new", "migrated", "rolled_back_stranded":
	default:
		return false
	}
	value, exists := row["account_generation"]
	return (!exists && expected == 0) || value == expected
}

// Generation checks the currently authoritative account generation.
func (s Store) Generation(ctx context.Context, call apix.Call, expected int64) error {
	owner := call.Tenant()
	return s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error { return readGeneration(tx, owner, expected) })
}

func conversation(tx *docstore.Tx, owner, id string) (docstore.Ref, map[string]any, error) {
	ref, err := ownerRef(owner, "conversations", id)
	if err != nil {
		return ref, nil, err
	}
	row, err := load(tx, ref)
	if err != nil {
		return ref, nil, err
	}
	if missingConversation(row) {
		return ref, nil, screenframes.ErrMissing
	}
	for _, key := range docstore.ConversationMarkerIDs(id, row) {
		marker, err := ownerRef(owner, deletedConversations, key)
		if err != nil {
			return ref, nil, err
		}
		gone, err := tx.Get(marker, &struct{}{})
		if err != nil {
			return ref, nil, err
		}
		if gone {
			return ref, nil, screenframes.ErrMissing
		}
	}
	return ref, row, nil
}

func documentID(row docstore.ScanRow) string { return path.Base(row.Path) }

// updateConversation invalidates Home's projection in the same transaction as
// the source update. The generations are opaque versions, not timestamps.
func updateConversation(tx *docstore.Tx, owner, id string, ref docstore.Ref, fields map[string]any) error {
	const controlID = "home_feed_control"
	source, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	control, err := ownerRef(owner, "episode_links", controlID)
	if err != nil {
		return err
	}
	fields["home_source_version"] = hex.EncodeToString(source[:])
	fields["home_list_transcript"] = docstore.DeleteField
	fields["home_list_transcript_source_version"] = docstore.DeleteField
	if err := tx.Update(ref, fields); err != nil {
		return err
	}
	state := map[string]any{"ready": false, "generation": hex.EncodeToString(generation[:])}
	if id == controlID {
		state["home_dirty"] = true
	} else {
		link, err := ownerRef(owner, "episode_links", id)
		if err != nil {
			return err
		}
		if err := tx.Merge(link, map[string]any{"home_dirty": true}); err != nil {
			return err
		}
	}
	return tx.Merge(control, state)
}
