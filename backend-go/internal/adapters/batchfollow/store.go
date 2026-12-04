// Package batchfollow implements the guarded post-assignment effects for Go batch.
package batchfollow

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/objectlake"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var (
	// ErrConfiguration reports an unavailable required dependency.
	ErrConfiguration = errors.New("batch follow-up: missing configuration")
	// ErrAuthority reports an engine, privacy or content custody refusal.
	ErrAuthority = errors.New("batch follow-up: custody authority refused")
	// ErrRedirect reports a cycle or overlong chain.
	ErrRedirect = errors.New("batch follow-up: invalid redirect chain")
	// ErrPlaybackChanged asks the worker to reload its playback snapshot.
	ErrPlaybackChanged = errors.New("batch follow-up: playback changed")
)

// Store is bound to the same stage, content ledger and authority as assignment.
type Store struct {
	Docs              *docstore.Store
	OwnersCollection  string
	LedgerCollection  string
	PublishAudioFiles bool
	Clock             clock.Clock
	Codec             crypt.Codec
	Transcripts       *objectlake.Reader
	Audio             Audio
	Index             Index
	Tasks             Tasks
	Policy            EnrichmentPolicy
}

type document = map[string]any

func field[T any](row document, name string) T {
	if result, ok := row[name].(T); ok {
		return result
	}
	var zero T
	return zero
}

func digest(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

func unique(ids []string) []string {
	result := slices.Clone(ids)
	slices.Sort(result)
	return slices.Compact(result)
}

func get(tx *docstore.Tx, collection, id string, more ...string) (document, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, err
	}
	var doc document
	_, err = tx.Get(ref, &doc)
	return doc, err
}

func (s Store) ledger(part batch.FollowupPart) (docstore.Ref, error) {
	return docstore.Doc("users", part.ID.Authority.Owner.ID, s.LedgerCollection, part.ID.Authority.ContentID)
}

func (s Store) fenced(ctx context.Context, g queue.Guarded, part batch.FollowupPart, fn func(*docstore.Tx, docstore.Ref, document) error) error {
	auth := part.ID.Authority
	if s.Docs == nil || s.OwnersCollection == "" || auth.Owner.Epoch < 1 {
		return ErrConfiguration
	}
	ledger, err := s.ledger(part)
	if err != nil {
		return err
	}
	err = s.Docs.Fenced(ctx, g, auth.Owner.ID, func(tx *docstore.Tx) error {
		if fenceErr := s.checkAuthority(tx, part); fenceErr != nil {
			return fenceErr
		}
		row, readErr := readLedger(tx, ledger)
		if readErr != nil {
			return readErr
		}
		if custodyErr := boundLedger(row, auth); custodyErr != nil {
			return custodyErr
		}
		return fn(tx, ledger, row)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return batch.ErrFollowupGone
	}
	return err
}

// The write snapshot fences the same generation, pin and requested sources as
// assignment. A redirect tombstone is distinct from an explicit deletion.
func (s Store) checkAuthority(tx *docstore.Tx, part batch.FollowupPart) error {
	auth := part.ID.Authority
	uid := auth.Owner.ID
	key := digest(uid)
	pin, err := get(tx, s.OwnersCollection, key)
	if err != nil {
		return err
	}
	if pin["batch_engine"] != "go" || pin["batch_engine_epoch"] != auth.Owner.Epoch {
		return ErrAuthority
	}
	if privacyErr := s.checkPrivacy(tx, key, auth.PrivacyGeneration); privacyErr != nil {
		return privacyErr
	}
	user, err := get(tx, "users", uid)
	if err != nil {
		return err
	}
	if user == nil {
		return batch.ErrFollowupGone
	}
	level, ok := user["data_protection_level"]
	if !ok {
		level = "enhanced"
	}
	if user["migration_status"] != nil || level != "standard" && level != "enhanced" {
		return ErrAuthority
	}
	if part.Playback && (user["private_cloud_sync_enabled"] == false || level != part.Protection) {
		return ErrAuthority
	}
	for _, cid := range unique(part.SourceConversationIDs) {
		if _, _, err := resolve(tx, uid, cid, true); err != nil {
			return err
		}
	}
	for _, cid := range unique(auth.ConversationIDs) {
		// A bound target may have been absent at assignment. Its explicit
		// deletion marker still fences any later publication.
		if _, _, err := resolve(tx, uid, cid, false); err != nil {
			return err
		}
	}
	return nil
}

func (s Store) checkPrivacy(tx *docstore.Tx, key string, generation int64) error {
	global, err := get(tx, "batch_pipeline_privacy_global", "epoch")
	if err != nil {
		return err
	}
	epoch := field[string](global, "value")
	sequence, hasSequence := global["seq"].(int64)
	if len(epoch) < 16 || len(epoch) > 64 || !hasSequence || sequence < 0 || global["frozen"] != false {
		return ErrAuthority
	}
	row, err := get(tx, "batch_pipeline_privacy", key)
	if err != nil {
		return err
	}
	token := field[string](row, "memo_token")
	_, tokenErr := hex.DecodeString(token)
	if row["generation"] != generation || row["memo_schema"] != int64(1) || len(token) != 32 || tokenErr != nil ||
		row["blocked"] != false || row["purging"] != false ||
		row["memo_blocked"] != nil && row["memo_blocked"] != false {
		return ErrAuthority
	}
	return nil
}

func boundLedger(row document, auth batch.Authority) error {
	if row["status"] == "owner_cancelled" {
		return batch.ErrFollowupGone
	}
	goState := field[document](row, "batch_go")
	if row["engine"] != "go" || row["engine_epoch"] != auth.Owner.Epoch || row["privacy_generation"] != auth.PrivacyGeneration ||
		row["job_id"] != auth.UploadID || field[string](goState, "admission_digest") == "" ||
		field[time.Time](goState, "accepted_at").IsZero() {
		return ErrAuthority
	}
	return nil
}

func resolve(tx *docstore.Tx, uid, cid string, required bool) (string, document, error) {
	visited := make(map[string]bool)
	for len(visited) < 16 && !visited[cid] {
		visited[cid] = true
		tombstone, err := get(tx, "users", uid, "deleted_conversations", cid)
		if err != nil {
			return "", nil, err
		}
		row, err := get(tx, "users", uid, "conversations", cid)
		if err != nil {
			return "", nil, err
		}
		redirect := field[string](row, "sync_merged_into")
		if tombstone != nil || row == nil && (required || len(visited) > 1) || row["deleted"] == true && redirect == "" {
			return "", nil, batch.ErrFollowupGone
		}
		if redirect == "" {
			return cid, row, nil
		}
		cid = redirect
	}
	return "", nil, ErrRedirect
}

// ResolveRedirect follows the current committed redirect chain
// (backend/utils/sync/bridge.py:292-321, :448-465).
func (s Store) ResolveRedirect(ctx context.Context, g queue.Guarded, part batch.FollowupPart, from string) (string, error) {
	uid := g.Tenant()
	var canonical string
	err := s.fenced(ctx, g, part, func(tx *docstore.Tx, _ docstore.Ref, _ document) error {
		var err error
		canonical, _, err = resolve(tx, uid, from, true)
		return err
	})
	return canonical, err
}

func epochSeconds(t time.Time) float64 {
	return float64(t.Unix()) + float64(t.Nanosecond())/float64(time.Second)
}
