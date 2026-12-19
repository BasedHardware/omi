// Package pushdrecord holds the pushd side of the mixed-engine record barrier.
package pushdrecord

import (
	"context"
	"errors"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	sessionsField = "record_upload_sessions"
	markerField   = "record_pushd_tokens_held"
	revisionField = "record_upload_revision"
	closedField   = "record_audio_closed"
	partialField  = "record_audio_partial"
)

var (
	// ErrCapacity means the row already holds 128 producer tokens.
	ErrCapacity = errors.New("pushdrecord: record upload session budget exceeded")
	// ErrToken means the requested token cannot be used by this producer.
	ErrToken = errors.New("pushdrecord: producer token is invalid or currently unavailable")
	// ErrRetained forbids audio custody as well as metadata transitions.
	ErrRetained = errors.New("pushdrecord: capture retained without transcription")
	// ErrRecord means the conversation cannot admit a custody transition.
	ErrRecord = errors.New("pushdrecord: record unavailable")
	// ErrSchema means required persisted or runtime configuration is invalid.
	ErrSchema = errors.New("pushdrecord: incompatible record metadata")
)

// SealOutcome is the Python seal refusal, with an empty value for success.
type SealOutcome string

// Seal outcomes use the shared Python refusal vocabulary.
const (
	Sealed          SealOutcome = ""
	ProducerPending SealOutcome = "producer_pending"
	UploadFailed    SealOutcome = "upload_failed"
	NotBatchOwner   SealOutcome = "not_batch_owner"
	Deleted         SealOutcome = "deleted"
)

// Store performs the mixed-engine producer barrier transactions.
type Store struct {
	Docs     *docstore.Store
	Clock    clock.Clock
	Producer Producer
	Leases   LeaseSettings
	Config   Config
}

// Config contains the existing seal flags and shared batch stage policy.
type Config struct {
	Stage                string // Shared sync stage, either prod or dev.
	RefusedStamp         bool
	NativeWake           bool
	LedgerTTL            time.Duration // Zero when PIPELINE_LEDGER is disabled.
	ObserveSeal          func(context.Context, Observation)
	ObserveLedgerFailure func()
	RecoveryPolicy       func(uid string, pending bool) map[string]any
}

// Observation reports a committed transition. The observer is separate from
// the custody transaction, like Python's pipeline ledger.
type Observation struct {
	UID, CID string
	Outcome  SealOutcome
	Revision int64
	At       float64
}

type row = map[string]any

type owner string

func (o owner) Tenant() string { return string(o) }
func (owner) Err() error       { return nil }

// Lease returns the frame lease settings and serve membership for uid.
func (s Store) Lease(uid string) Lease { return s.Leases.forOwner(uid) }

func (s Store) identity() row {
	return row{"pod": s.Producer.Pod, "process_started_at": s.Producer.StartedAt, "producer_engine": "pushd"}
}

func (s Store) owned(value any) (row, bool) {
	producer, ok := value.(map[string]any)
	return producer, ok && producer["producer_engine"] == "pushd" && producer["pod"] == s.Producer.Pod &&
		timestamp(producer["process_started_at"]) == s.Producer.StartedAt
}

func (s Store) tokenValid(token string) error {
	if token == "" {
		return ErrToken
	}
	if strings.TrimSpace(s.Producer.Pod) == "" || s.Producer.StartedAt <= 0 ||
		math.IsNaN(s.Producer.StartedAt) || math.IsInf(s.Producer.StartedAt, 0) {
		return ErrIdentity
	}
	return nil
}

func (s Store) transaction(ctx context.Context, uid, cid string, body func(*docstore.Tx, docstore.Ref, row, int64) error) error {
	ref, err := docstore.Doc("users", uid, "conversations", cid)
	if err != nil {
		return err
	}
	tombstone, err := docstore.Doc("users", uid, "deleted_conversations", cid)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		var marker, fields row
		exists, readErr := tx.Get(tombstone, &marker)
		if readErr != nil {
			return readErr
		}
		if exists {
			return body(tx, ref, nil, 0)
		}
		version, readErr := tx.GetVersion(ref, &fields)
		if readErr != nil {
			return readErr
		}
		if _, retained := fields["retained_without_transcription_at"]; retained {
			return ErrRetained
		}
		if truthy(fields["deleted"]) {
			fields = nil
		}
		return body(tx, ref, fields, version.UnixMicro())
	})
}

func mayRegister(fields row) bool {
	switch fields["record_lane_owner"] {
	case nil, "batch_live_v1", "batch_sync_v1":
		return fields != nil
	default:
		return false
	}
}

func uploadSessions(fields row) (row, error) {
	raw := fields[sessionsField]
	if raw == nil {
		return row{}, nil
	}
	sessions, ok := raw.(map[string]any)
	if !ok {
		return nil, ErrSchema
	}
	return sessions, nil
}

func updateSessions(fields, patch, sessions row) {
	patch[sessionsField] = sessions
	for _, value := range sessions {
		if producer, ok := value.(map[string]any); ok && producer["producer_engine"] == "pushd" {
			patch[markerField] = true
			return
		}
	}
	if _, present := fields[markerField]; present {
		patch[markerField] = docstore.DeleteField
	}
}

func nextRevision(fields row) int64 {
	if revision, ok := fields[revisionField].(int64); ok {
		return revision + 1
	}
	return int64(number(fields[revisionField])) + 1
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
	case map[string]any:
		return len(v) != 0
	case []any:
		return len(v) != 0
	default:
		return true
	}
}

// CheckRetention checks a cached registration or buffered window without
// extending a lease or changing the producer token. Storage still fences
// conversation deletion and legal holds independently.
func (s Store) CheckRetention(ctx context.Context, uid, cid string) error {
	ref, err := docstore.Doc("users", uid, "conversations", cid)
	if err != nil {
		return err
	}
	return s.Docs.FencedRead(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		var fields row
		if _, err := tx.Get(ref, &fields); err != nil {
			return err
		}
		if _, marked := fields["retained_without_transcription_at"]; marked {
			return ErrRetained
		}
		return nil
	})
}

// Begin persists custody before any linked frame can be buffered.
func (s Store) Begin(ctx context.Context, uid, cid, token string) (registered, late bool, err error) {
	if err = s.tokenValid(token); err != nil {
		return false, false, err
	}
	lease := s.Lease(uid)
	err = s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, _ int64) error {
		registered, late = false, false
		if !mayRegister(fields) {
			return nil
		}
		sessions, readErr := uploadSessions(fields)
		if readErr != nil {
			return readErr
		}
		if value, present := sessions[token]; present {
			var replayErr error
			registered, late, replayErr = s.replayBegin(value)
			return replayErr
		}
		if len(sessions) >= 128 {
			return ErrCapacity
		}
		now := epoch(s.Clock.Now())
		producer, observed := s.newToken(fields, sessions, lease, now)
		late = observed
		revision := nextRevision(fields)
		patch := row{closedField: false, revisionField: revision}
		if lease.Serving {
			recovered, recoveryErr := s.prepareRecovery(tx, uid, cid, fields, patch, revision, now)
			if recoveryErr != nil {
				return recoveryErr
			}
			late = late || recovered
		}
		if lease.Active {
			producer["append_late"] = late
		}
		sessions[token] = producer
		updateSessions(fields, patch, sessions)
		registered = true
		return tx.Update(ref, patch)
	})
	return registered && err == nil, late && err == nil, err
}

func (s Store) replayBegin(value any) (registered, late bool, err error) {
	producer, owned := s.owned(value)
	if _, stopped := producer["abandoned_at"]; !owned || stopped {
		return false, false, ErrToken
	}
	return true, truthy(producer["append_late"]), nil
}

func (s Store) newToken(fields, sessions row, lease Lease, now float64) (row, bool) {
	producer := s.identity()
	if !lease.Active {
		return producer, false
	}
	producer["last_signal_at"], producer["lease_expires_at"], producer["signal_source"] = now, now+lease.Seconds, "frames"
	if truthy(fields[closedField]) || truthy(fields[partialField]) {
		return producer, true
	}
	for _, value := range sessions {
		if entry, ok := value.(map[string]any); ok {
			signal, expiry := s.clocks(entry, fields, lease.Seconds)
			if lapsed(now, signal, expiry, lease.Seconds) {
				return producer, true
			}
		}
	}
	return producer, false
}

// Renew refreshes exactly this socket’s frame lease.
func (s Store) Renew(ctx context.Context, uid, cid, token string) (late bool, err error) {
	if err = s.tokenValid(token); err != nil {
		return false, err
	}
	lease := s.Lease(uid)
	if !lease.Active {
		return false, nil
	}
	err = s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, _ int64) error {
		late = false
		if !mayRegister(fields) {
			return ErrRecord
		}
		sessions, readErr := uploadSessions(fields)
		if readErr != nil {
			return readErr
		}
		var renewErr error
		late, renewErr = s.renewToken(tx, ref, uid, cid, token, fields, sessions, lease)
		return renewErr
	})
	return late && err == nil, err
}

func (s Store) renewToken(tx *docstore.Tx, ref docstore.Ref, uid, cid, token string, fields, sessions row, lease Lease) (bool, error) {
	closed, partial := truthy(fields[closedField]), truthy(fields[partialField])
	producer, owned := s.owned(sessions[token])
	_, exists := sessions[token]
	if _, stopped := producer["abandoned_at"]; stopped || (exists && !owned) {
		return false, ErrToken
	}
	if closed && !lease.Serving {
		if !owned {
			return false, ErrToken
		}
		return true, nil // Observes a seal without mutating it.
	}
	if !exists {
		if len(sessions) >= 128 {
			return false, ErrCapacity
		}
		producer = s.identity() // Restore only the caller's socket after an expiry.
	}
	now := epoch(s.Clock.Now())
	signal, expiry := s.clocks(producer, fields, lease.Seconds)
	elapsed := lapsed(now, signal, expiry, lease.Seconds)
	signal = max(now, signal)
	producer["last_signal_at"], producer["lease_expires_at"], producer["signal_source"] = signal, max(expiry, signal+lease.Seconds), "frames"
	sessions[token] = producer
	patch := row{}
	if partial || elapsed || !exists || closed {
		revision := nextRevision(fields)
		patch[revisionField] = revision
		if lease.Serving {
			if _, err := s.prepareRecovery(tx, uid, cid, fields, patch, revision, now); err != nil {
				return false, err
			}
			patch[closedField] = false
		}
	}
	updateSessions(fields, patch, sessions)
	return closed || partial || elapsed || !exists, tx.Update(ref, patch)
}

// Clear releases this producer after a successful drain. A missing exact
// token is an idempotent success. An attested stop remains repair-owned.
func (s Store) Clear(ctx context.Context, uid, cid, token string) error {
	_, err := s.finishToken(ctx, uid, cid, token, false)
	return err
}

// Abandon records a settled stop. The token remains in the inventory.
func (s Store) Abandon(ctx context.Context, uid, cid, token string) (bool, error) {
	return s.finishToken(ctx, uid, cid, token, true)
}

func (s Store) finishToken(ctx context.Context, uid, cid, token string, abandon bool) (changed bool, err error) {
	if err = s.tokenValid(token); err != nil {
		return false, err
	}
	err = s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, _ int64) error {
		changed = false
		if fields == nil {
			return nil
		}
		sessions, readErr := uploadSessions(fields)
		if readErr != nil {
			return readErr
		}
		value, present := sessions[token]
		if !present {
			return nil
		}
		producer, owned := s.owned(value)
		if !owned {
			return ErrToken
		}
		_, stopped := producer["abandoned_at"]
		if stopped {
			changed = abandon
			if abandon {
				return nil
			}
			return ErrToken
		}
		if abandon {
			producer["abandoned_at"] = max(epoch(s.Clock.Now()), s.Producer.StartedAt)
		} else {
			delete(sessions, token)
		}
		patch := row{}
		updateSessions(fields, patch, sessions)
		changed = true
		return tx.Update(ref, patch)
	})
	return changed && err == nil, err
}

// MarkFailed persists a sticky failure and advances the repair revision.
func (s Store) MarkFailed(ctx context.Context, uid, cid string) error {
	return s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, _ int64) error {
		if !mayRegister(fields) {
			return ErrRecord
		}
		return tx.Update(ref, row{
			"record_upload_failed": true, "record_upload_failed_at": epoch(s.Clock.Now()),
			closedField: false, revisionField: nextRevision(fields),
		})
	})
}
