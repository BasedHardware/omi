package batchconv

import (
	"encoding/hex"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type snapshot struct {
	fields  map[string]any
	version time.Time
}

// Reader is valid only during the current projection attempt. It caches both
// hits and misses, including those loaded by the privacy fence.
type Reader struct {
	now         time.Time
	summaryLane string
	level       string
	tx          *docstore.Tx
	owner       string
	codec       crypt.Codec
	counts      map[string]int
	readRows    map[docstore.Ref]snapshot
}

func newReader(tx *docstore.Tx, owner string, codec crypt.Codec, counts map[string]int, now time.Time, lane string) *Reader {
	return &Reader{tx: tx, now: now, summaryLane: lane, owner: owner, codec: codec, counts: counts, readRows: make(map[docstore.Ref]snapshot)}
}

func (r *Reader) read(ref docstore.Ref, caller string) (snapshot, error) {
	if row, ok := r.readRows[ref]; ok {
		return row, nil
	}
	r.counts[caller]++
	var row snapshot
	version, err := r.tx.GetVersion(ref, &row.fields)
	if err != nil {
		return snapshot{}, err
	}
	row.version = version
	r.readRows[ref] = row
	return row, nil
}

func (r *Reader) conversation(id string) (snapshot, error) {
	ref, err := r.child("conversations", id)
	if err != nil {
		return snapshot{}, err
	}
	return r.read(ref, "utils.sync.assignment.load")
}

// Tombstoned checks the per-conversation deletion authority.
func (r *Reader) Tombstoned(id string) (bool, error) {
	ref, err := r.child("deleted_conversations", id)
	if err != nil {
		return false, err
	}
	row, err := r.read(ref, "utils.sync.assignment.tombstoned")
	return !row.version.IsZero(), err
}

func (r *Reader) child(collection, id string) (docstore.Ref, error) {
	return docstore.Doc("users", r.owner, collection, id)
}

func (r *Reader) checkAccount(auth batch.Authority, refs partRefs) error {
	user, err := r.read(refs.owner, "projection.user_policy")
	if err != nil {
		return err
	}
	level, present := user.fields["data_protection_level"]
	if user.fields == nil || (present && level != "standard" && level != "enhanced") ||
		user.fields["migration_status"] != nil {
		return ErrPrivacy
	}
	r.level = value[string](user.fields, "data_protection_level")
	if r.level == "" {
		r.level = "enhanced"
	}
	if privacyErr := r.checkPrivacy(refs, auth.PrivacyGeneration); privacyErr != nil {
		return privacyErr
	}
	pin, err := r.read(refs.pin, "projection.pin")
	if err != nil {
		return err
	}
	if value[string](pin.fields, "batch_engine") != "go" || value[int64](pin.fields, "batch_engine_epoch") != auth.Owner.Epoch {
		return ErrPin
	}
	return nil
}

// Match the K8 batchledger receiver fence, including its global restore epoch.
func (r *Reader) checkPrivacy(refs partRefs, expected int64) error {
	global, err := r.read(refs.global, "projection.privacy_global")
	if err != nil {
		return err
	}
	epoch := value[string](global.fields, "value")
	sequence, hasSequence := global.fields["seq"].(int64)
	frozen, hasFrozen := global.fields["frozen"].(bool)
	if len(epoch) < 16 || len(epoch) > 64 || !hasSequence || sequence < 0 || !hasFrozen || frozen {
		return ErrPrivacy
	}
	row, err := r.read(refs.privacy, "projection.privacy")
	if err != nil {
		return err
	}
	token := value[string](row.fields, "memo_token")
	_, tokenErr := hex.DecodeString(token)
	generation, hasGeneration := row.fields["generation"].(int64)
	blocked, hasBlocked := row.fields["blocked"].(bool)
	purging, hasPurging := row.fields["purging"].(bool)
	memoBlocked, hasMemoBlocked := row.fields["memo_blocked"].(bool)
	_, hasMemoField := row.fields["memo_blocked"]
	if value[int64](row.fields, "memo_schema") != 1 || len(token) != 32 || tokenErr != nil ||
		!hasGeneration || !hasBlocked || !hasPurging || (hasMemoField && !hasMemoBlocked) ||
		generation != expected || blocked || purging || memoBlocked {
		return ErrPrivacy
	}
	return nil
}

func (r *Reader) checkIDs(ids []string) error {
	verified := make(map[string]bool)
	for _, id := range ids {
		if err := r.checkChain(id, verified); err != nil {
			return err
		}
	}
	return nil
}

// Mirrors the deletion/redirect walk in backend/database/batch_pipeline_privacy.py:868–932.
func (r *Reader) checkChain(id string, verified map[string]bool) error {
	seen := make(map[string]bool)
	for next := id; ; {
		if next == "" {
			return ErrTombstone
		}
		if _, cycle := seen[next]; cycle || len(next) > 256 || len(seen)+len(verified) >= 256 {
			return ErrPrivacy
		}
		if exists, ok := verified[next]; ok {
			if next != id && !exists {
				return ErrPrivacy
			}
			break
		}
		row, err := r.unerased(next)
		if err != nil {
			return err
		}
		if next != id && row.fields == nil {
			return ErrPrivacy
		}
		seen[next] = row.fields != nil
		if !truthy(row.fields["deleted"]) {
			break
		}
		next = value[string](row.fields, "sync_merged_into")
	}
	maps.Copy(verified, seen)
	return nil
}

func (r *Reader) unerased(id string) (snapshot, error) {
	deleted, err := r.Tombstoned(id)
	if err != nil {
		return snapshot{}, err
	}
	if deleted {
		return snapshot{}, ErrTombstone
	}
	row, err := r.conversation(id)
	level := value[string](row.fields, "data_protection_level")
	if value[string](row.fields, "record_lane_owner") == "batch_live_v1" || truthy(row.fields["uses_custom_stt"]) ||
		(level != "" && level != "standard" && level != "enhanced") {
		return snapshot{}, ErrPrivacy
	}
	return row, err
}

func truthy(raw any) bool {
	switch v := raw.(type) {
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
	case map[string]any:
		return len(v) != 0
	case []any:
		return len(v) != 0
	default:
		return true
	}
}
