package pushdowner

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const eraseKind = "pushd_audio_erasure"

func eraseKey(e pushd.CustodyErase) string {
	return pushd.CustodyEraseKey(e.Bucket, e.Path, strconv.FormatInt(e.Generation, 10))
}

func eraseRef(uid string, e pushd.CustodyErase) (docstore.Ref, error) {
	return docstore.Doc("custody_erase_owners", uid, "pending_custody_erases", eraseKey(e))
}

// StageErase records work, never permission. A replay cannot recreate a
// missing row. Staging and both publishers transactionally read each other.
func (s Store) StageErase(ctx context.Context, uid string, e pushd.CustodyErase, replay bool) error {
	ref, err := eraseRef(uid, e)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var prior pushd.CustodyErase
		exists, err := tx.Get(ref, &prior)
		if err != nil {
			return err
		}
		if exists && prior != e || replay && !exists {
			return ErrAuthority
		}
		if exists {
			return nil
		}
		signal := s.checkWrite(tx, uid, e.ConversationID)
		if !errors.Is(signal, ErrConversationDeleted) && !errors.Is(signal, ErrDestructiveOperation) {
			return ErrAuthority
		}
		if err = unpublished(tx, uid, e); err != nil {
			return err
		}
		return tx.Create(ref, e)
	})
}

func unpublished(tx *docstore.Tx, uid string, e pushd.CustodyErase) error {
	key := sha256.Sum256([]byte(strings.TrimSuffix(e.MediaPath, ".enc")))
	ref, err := docstore.Doc("users", uid, "raw_live_routes", hex.EncodeToString(key[:]))
	if err != nil {
		return err
	}
	var route map[string]any
	exists, err := tx.Get(ref, &route)
	if err != nil {
		return err
	}
	if exists && (route["receipt"] != nil || route["published_for"] != nil || route["path"] != e.MediaPath || route["bucket"] != e.Bucket || route["conversation_id"] != e.ConversationID) {
		return ErrAuthority
	}
	return nil
}

// BeginErase claims the same remote-inflight fence checked by legal hold
// placement. No transient account-wide gate confers audio deletion authority.
func (s Store) BeginErase(ctx context.Context, uid string, e pushd.CustodyErase) error {
	return s.changeErase(ctx, uid, e, false)
}

// ResolveErase releases the claim only after the exact generation is absent.
func (s Store) ResolveErase(ctx context.Context, uid string, e pushd.CustodyErase) error {
	return s.changeErase(ctx, uid, e, true)
}

func (s Store) changeErase(ctx context.Context, uid string, e pushd.CustodyErase, settle bool) error {
	ref, err := eraseRef(uid, e)
	if err != nil {
		return err
	}
	gate, err := docstore.Doc(gateCollection, uid)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var prior pushd.CustodyErase
		exists, err := tx.Get(ref, &prior)
		if err != nil {
			return err
		}
		if !exists || prior != e {
			return ErrAuthority
		}
		if err = audioAuthority(tx, uid, e); err != nil {
			return err
		}
		accepted, err := audioJob(tx, uid, e.ConversationID)
		if err != nil {
			return err
		}
		return s.claim(tx, gate, ref, uid, e, accepted, settle)
	})
}

func audioAuthority(tx *docstore.Tx, uid string, e pushd.CustodyErase) error {
	scope := "/" + uid + "/" + e.ConversationID + "/"
	if e.ConversationID == "" || e.Generation <= 0 || !strings.HasPrefix(e.MediaPath, pushd.CustodyMediaPrefix+scope) ||
		e.Path != e.MediaPath && !strings.HasPrefix(e.Path, pushd.CustodyManifestPrefix+scope) {
		return ErrAuthority
	}
	tomb, err := docstore.Doc("users", uid, tombstoneCollection, e.ConversationID)
	if err != nil {
		return err
	}
	var fields map[string]any
	exists, err := tx.Get(tomb, &fields)
	if err != nil {
		return err
	}
	if !exists || !validAudioTombstone(fields, e.ConversationID) {
		return ErrAuthority
	}
	hold, err := docstore.Doc("legal_holds", uid)
	if err != nil {
		return err
	}
	var state docstore.DeletionState
	if _, err = tx.Get(hold, &state.Hold); err != nil {
		return err
	}
	if !state.HoldClear() {
		return ErrAuthority
	}
	return unpublished(tx, uid, e)
}

func validAudioTombstone(fields map[string]any, cid string) bool {
	if fields["conversation_id"] != cid || fields["legal_hold_deferred"] != nil && fields["legal_hold_deferred"] != false || fields["erasure_armed"] != nil && fields["erasure_armed"] != true {
		return false
	}
	at, ok := fields["deleted_at"].(time.Time)
	return ok && !at.IsZero()
}

// A non-cascade deletion also hides the conversation. Require the distinct
// audio erasure obligation written by conversation_tombstones.accept_deletion.
func audioJob(tx *docstore.Tx, uid, cid string) (time.Time, error) {
	digest := sha256.Sum256([]byte("erasure\x00" + uid + "\x00" + cid))
	ref, err := docstore.Doc("conversation_erasure_jobs", hex.EncodeToString(digest[:20]))
	if err != nil {
		return time.Time{}, err
	}
	var row map[string]any
	exists, err := tx.Get(ref, &row)
	if err != nil {
		return time.Time{}, err
	}
	accepted, ok := row["accepted_at"].(time.Time)
	if !exists || !ok || accepted.IsZero() || row["uid"] != uid || row["conversation_id"] != cid {
		return time.Time{}, ErrAuthority
	}
	return accepted, nil
}

func (s Store) claim(tx *docstore.Tx, gate, ref docstore.Ref, uid string, e pushd.CustodyErase, accepted time.Time, settle bool) error {
	var g map[string]any
	exists, err := tx.Get(gate, &g)
	if err != nil {
		return err
	}
	key := eraseKey(e)
	if exists {
		if _, err = validGate(g); err != nil || g["uid"] != uid {
			return ErrAuthority
		}
		if g["state"] == "running" || g["remote_inflight"] != nil && g["remote_inflight"] != false {
			if !ownsErase(g, key, e.ConversationID) || g["erase_accepted_at"] != accepted {
				return ErrAuthority
			}
			if !settle {
				return nil
			}
			if err = tx.Delete(ref); err != nil {
				return err
			}
			return tx.Update(gate, map[string]any{"state": "completed", "remote_inflight": false, "finished_at": s.Clock.Now()})
		}
	}
	if settle {
		return ErrAuthority
	}
	now := s.Clock.Now()
	return tx.Set(gate, map[string]any{"uid": uid, "schema_version": gateSchema, "kind": eraseKind, "state": "running", "token": key, "started_at": now,
		"remote_inflight": true, "remote_inflight_at": now, "remote_target": key, "remote_unit": e.ConversationID, "erase_accepted_at": accepted})
}

func ownsErase(g map[string]any, key, cid string) bool {
	return g["state"] == "running" && g["kind"] == eraseKind && g["remote_inflight"] == true &&
		g["remote_target"] == key && g["remote_unit"] == cid && g["token"] == key
}

// CheckReusable blocks a duplicate upload from acknowledging an object still
// awaiting erasure, even if the original deletion gate has since expired.
func (s Store) CheckReusable(ctx context.Context, uid string, e pushd.CustodyErase) error {
	ref, err := eraseRef(uid, e)
	if err != nil {
		return err
	}
	return s.Docs.FencedRead(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var pending pushd.CustodyErase
		exists, readErr := tx.Get(ref, &pending)
		if readErr != nil {
			return readErr
		}
		if exists {
			return ErrAuthority
		}
		return nil
	})
}
