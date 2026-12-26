// Package listenlive replays one live provider epoch against a local emulator.
// A per-socket token fences writers independently of the recovery lease.
package listenlive

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// ErrFenced includes unsupported rows. Never retry these as an empty transcript.
var ErrFenced = errors.New("live replay fenced")

type row = map[string]any

// Binding is the fixed recording and capture origin for one synthetic connection.
type Binding struct {
	Owner, Conversation, Recording, Connection string
	// Predecessor is pinned by a trusted reconnect, never read from a client.
	Predecessor string
	Generation  int64
	Origin      time.Time
}

// Replay is driven serially, in wire order. Only a committed tail retains proof.
type Replay struct {
	custom      bool
	plusWarning bool
	terms       []string
	b           Binding
	store       *docstore.Store
	codec       crypt.Codec
	wall        clock.Clock
	policy      soniox.Policy
	current     func(time.Time) bool
	accepted    int64
	tail        proof
	token       string
	browser     *browserCapture
}

// OpenReplay accepts only the explicit zero policy and a loopback demo database.
// No production handler constructs one.
func OpenReplay(ctx context.Context, cfg docstore.Config, b Binding, secret string, wall clock.Clock, policy soniox.Policy, current func(time.Time) bool, accounting ...docstore.Accounting) (*Replay, error) {
	if cfg.Emulator == "" || !strings.HasPrefix(cfg.Project, "demo-") || cfg.Database != "" ||
		b.Owner == "" || b.Conversation == "" || b.Recording == "" || b.Connection == "" || b.Generation < 0 || b.Origin.IsZero() ||
		crypt.Check(secret) != nil || wall == nil || current == nil || !policy.Valid() || !current(wall.Now()) {
		return nil, ErrFenced
	}
	store, err := docstore.Open(ctx, cfg, accounting...)
	if err != nil {
		return nil, err
	}
	return &Replay{b: b, token: newID(), store: store, codec: crypt.New(secret), wall: wall, policy: policy, current: current}, nil
}

// Close releases the local emulator client.
func (r *Replay) Close() error { return r.store.Close() }

// Tenant scopes the fenced transaction to one recording owner.
func (r *Replay) Tenant() string { return r.b.Owner }

// Err guards both ends of each transaction against policy rotation.
func (r *Replay) Err() error {
	if !r.policy.Valid() || !r.current(r.wall.Now()) {
		return ErrFenced
	}
	return nil
}

func read(tx *docstore.Tx, collection, id string, parts ...string) (docstore.Ref, row, error) {
	ref, err := docstore.Doc(collection, id, parts...)
	if err != nil {
		return ref, nil, err
	}
	var data row
	exists, err := tx.Get(ref, &data)
	if err != nil || !exists {
		return ref, nil, err
	}
	if data == nil {
		return ref, nil, ErrFenced
	}
	return ref, data, nil
}

func (r *Replay) privacy(tx *docstore.Tx) error {
	b := r.b
	_, user, err := read(tx, "users", b.Owner)
	if err != nil {
		return err
	}
	if user["data_protection_level"] != "enhanced" || user["private_cloud_sync_enabled"] != (r.browser == nil || r.browser.archive != nil) || user["migration_status"] != nil {
		return ErrFenced
	}
	hash := sha256.Sum256([]byte(b.Owner))
	_, p, err := read(tx, "batch_pipeline_privacy", hex.EncodeToString(hash[:]))
	if err != nil {
		return err
	}
	gen, ok := p["generation"]
	if !ok {
		gen = int64(0)
	}
	if gen != b.Generation || !absentOrFalse(p, "blocked") || !absentOrFalse(p, "purging") {
		return ErrFenced
	}
	// A historical gate is unsupported too. Never infer expiry or bypass a tombstone.
	_, gate, err := read(tx, "legal_hold_deletion_gates", b.Owner)
	if err != nil {
		return err
	}
	_, deleted, err := read(tx, "users", b.Owner, "deleted_conversations", b.Conversation)
	if err != nil {
		return err
	}
	if gate != nil || deleted != nil {
		return ErrFenced
	}
	return nil
}

func absentOrFalse(data row, field string) bool {
	v, ok := data[field]
	return !ok || v == false
}

func (b Binding) validSession(s row) bool {
	seq, ok := s["lifecycle_sequence"].(int64)
	_, created := s["created_at"].(time.Time)
	_, updated := s["updated_at"].(time.Time)
	_, lease := s["lease_expires_at"].(time.Time)
	_, token := s["listen_producer_token"]
	return len(s) == 11 && created && updated && lease && !token && ok && seq >= 0 &&
		s["schema_version"] == int64(1) && s["lifecycle_version"] == int64(1) && s["uid"] == b.Owner &&
		s["recording_session_id"] == b.Recording && s["conversation_id"] == b.Conversation && s["lifecycle_phase"] == "in_progress"
}

// Bind creates or renews the Python recording_sessions lease. The conversation
// must already exist. A competing mapping is never silently redirected.
func (r *Replay) Bind(ctx context.Context) error {
	_, err := r.Claim(ctx)
	return err
}

// Claim reports whether any attempt reached the write boundary. A timeout
// or retry after that point cannot safely hand authority back to a proxy.
func (r *Replay) Claim(ctx context.Context) (attempted bool, err error) {
	err = r.transact(ctx, &attempted, nil)
	return attempted, err
}

// Renew cannot create, take over or revive an expired recording.
func (r *Replay) Renew(ctx context.Context) error { return r.transact(ctx, nil, nil) }

type appendFn func(*docstore.Tx, docstore.Ref, row, *transcript) error

func (r *Replay) transact(ctx context.Context, claim *bool, apply appendFn) error {
	b := r.b
	return r.store.Fenced(ctx, r, b.Owner, func(tx *docstore.Tx) error {
		if err := r.privacy(tx); err != nil {
			return err
		}
		session, s, err := read(tx, "users", b.Owner, "recording_sessions", b.Recording)
		if err != nil {
			return err
		}
		conv, d, err := read(tx, "users", b.Owner, "conversations", b.Conversation)
		if err != nil {
			return err
		}
		if !b.validPair(s, d) || !r.owns(s, claim != nil) {
			return ErrFenced
		}
		transcript, err := r.decode(d)
		if err != nil {
			return err
		}
		if claim != nil {
			*claim = true
			return r.bind(tx, session, conv, s, r.wall.Now().UTC())
		}
		if apply == nil {
			now := r.wall.Now().UTC()
			until, ok := s["lease_expires_at"].(time.Time)
			if !ok || !now.Before(until) {
				return ErrFenced
			}
			return r.bind(tx, session, conv, s, now)
		}
		return r.appendBeforeExpiry(tx, conv, s, d, transcript, apply)
	})
}

func (r *Replay) appendBeforeExpiry(tx *docstore.Tx, conv docstore.Ref, s, d row, transcript *transcript, apply appendFn) error {
	until, ok := s["lease_expires_at"].(time.Time)
	if !ok || !r.wall.Now().Before(until) {
		return ErrFenced
	}
	if err := apply(tx, conv, d, transcript); err != nil {
		return err
	}
	if !r.wall.Now().Before(until) {
		return ErrFenced
	}
	return nil
}

func (b Binding) validPair(session, conversation row) bool {
	return b.supported(conversation) && (session == nil) == (conversation["external_data"] == nil) && (session == nil || b.validSession(session))
}

// An initial claim can create a binding only on a marked, unbound row.
// A retry compares only its original predecessor or its own token. Never
// adopt a newer incumbent during Firestore retries or on lease expiration.
func (r *Replay) owns(session row, claim bool) bool {
	if session == nil {
		return claim && r.b.Predecessor == ""
	}
	token, ok := session["live_producer_token"].(string)
	if !ok || len(token) != 32 || strings.ToLower(token) != token {
		return false
	}
	if _, err := hex.DecodeString(token); err != nil {
		return false
	}
	return token == r.token || (claim && r.b.Predecessor == token)
}

func (r *Replay) bind(tx *docstore.Tx, session, conv docstore.Ref, s row, now time.Time) error {
	b := r.b
	lease := row{"live_producer_token": r.token, "lease_expires_at": now.Add(300 * time.Second), "updated_at": now}
	if s != nil {
		return tx.Update(session, lease)
	}
	lease["uid"], lease["created_at"] = b.Owner, now
	lease["conversation_id"], lease["recording_session_id"] = b.Conversation, b.Recording
	lease["schema_version"], lease["lifecycle_version"] = 1, 1
	lease["lifecycle_phase"], lease["lifecycle_sequence"] = "in_progress", 0
	if err := tx.Create(session, lease); err != nil {
		return err
	}
	return tx.Update(conv, row{"external_data": row{"recording_session_id": b.Recording}})
}

// CheckOwner also runs while a silent socket has no writes to fence.
func (r *Replay) CheckOwner(ctx context.Context) error {
	marker, err := r.store.ReadDeletionMarker(ctx, r.b.Owner)
	if err != nil {
		return err
	}
	if docstore.Blocks(marker != nil, marker["wipe_status"]) {
		return docstore.ErrOwnerDeleting
	}
	return nil
}

// Tombstoned checks the pinned client ID before decoder setup.
func (r *Replay) Tombstoned(ctx context.Context) (bool, error) {
	var gone bool
	err := r.store.FencedRead(ctx, r, r.b.Owner, func(tx *docstore.Tx) error {
		_, marker, err := read(tx, "users", r.b.Owner, "deleted_conversations", r.b.Conversation)
		gone = marker != nil
		return err
	})
	return gone, err
}
