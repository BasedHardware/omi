// Package pushdowner reads what pushd needs to know about a socket's owner from Firestore:
// the private-cloud switches once per socket, and the deletion fence before every custody
// write. Both reads run in a read-only fenced transaction, so an owner being deleted, or an
// authority that cannot be read, is never mistaken for "allowed".
package pushdowner

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Errors a caller can match with errors.Is. docstore.ErrOwnerDeleting is returned as is.
var (
	// ErrRetained stops this capture before media creation.
	ErrRetained = errors.New("pushdowner: retained capture")
	// ErrDestructiveOperation means a running legal-hold deletion gate owns the account.
	ErrDestructiveOperation = errors.New("pushdowner: a destructive operation owns the account")
	// ErrConversationDeleted means the conversation has a deletion tombstone.
	ErrConversationDeleted = errors.New("pushdowner: conversation deleted")
	// ErrAuthority means a deletion authority document is malformed. It fails closed.
	ErrAuthority = errors.New("pushdowner: deletion authority is malformed")
)

// Firestore names and values from backend/database/legal_holds.py and
// conversation_tombstones.py.
const (
	gateCollection      = "legal_hold_deletion_gates"
	gateSchema          = "legal_hold_deletion_gate.v1"
	obsoleteGateKind    = "external_data_write"
	gateStaleAfter      = 6 * time.Hour
	tombstoneCollection = "deleted_conversations"
)

// Store reads owner settings and checks the write fence. It is safe for concurrent use and
// keeps no state between calls: a socket reads its settings once and every custody write
// reads the fence afresh, as Python does with its live-privacy lease off (the default).
type Store struct {
	Docs  *docstore.Store
	Clock clock.Clock
}

// Owner is what a pusher session reads once when its socket opens.
type Owner struct {
	// PrivateCloudSync is get_user_private_cloud_sync_enabled: true unless the profile says
	// otherwise.
	PrivateCloudSync bool
	// Encrypted is get_data_protection_level(uid) == 'enhanced', which encrypts custody
	// objects with the owner's key.
	Encrypted bool
}

// socket is the docstore.Live of one read for one owner. The caller's context bounds the
// read itself; the marker inside the transaction is the protection.
type socket string

func (s socket) Tenant() string { return string(s) }
func (socket) Err() error       { return nil }

// Owner reads the profile behind the owner's deletion marker in one snapshot.
func (s Store) Owner(ctx context.Context, uid string) (Owner, error) {
	profile, err := docstore.Doc("users", uid)
	if err != nil {
		return Owner{}, err
	}
	var owner Owner
	err = s.Docs.FencedRead(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var fields map[string]any
		exists, getErr := tx.Get(profile, &fields)
		if getErr != nil {
			return getErr
		}
		owner = ownerFrom(exists, fields)
		return nil
	})
	return owner, err
}

func ownerFrom(exists bool, fields map[string]any) Owner {
	owner := Owner{PrivateCloudSync: true, Encrypted: true}
	if !exists {
		return owner
	}
	if value, ok := fields["private_cloud_sync_enabled"]; ok {
		owner.PrivateCloudSync = truthy(value)
	}
	if value, ok := fields["data_protection_level"]; ok {
		level, isString := value.(string)
		owner.Encrypted = isString && level == "enhanced"
	}
	return owner
}

// CheckMedia shares the owner snapshot between retention and all pre-write
// authorities. A refusal needs only the owner and conversation reads.
func (s Store) CheckMedia(ctx context.Context, uid, cid string) error {
	ref, err := docstore.Doc("users", uid, "conversations", cid)
	if err != nil {
		return err
	}
	return s.Docs.FencedRead(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var fields map[string]any
		if _, readErr := tx.Get(ref, &fields); readErr != nil {
			return readErr
		}
		if _, marked := fields["retained_without_transcription_at"]; marked {
			return ErrRetained
		}
		return s.checkWrite(tx, uid, cid)
	})
}

// CheckWrite is the pre-write fence of archive_capture_bytes: the account deletion marker
// and legal-hold deletion gate (external_write_fence), then the conversation's tombstone
// when it has one. Any refusal or unreadable authority is an error.
func (s Store) CheckWrite(ctx context.Context, uid, conversationID string) error {
	return s.Docs.FencedRead(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		return s.checkWrite(tx, uid, conversationID)
	})
}

// WithWriteFence checks the same authorities as CheckWrite in the transaction
// that reserves or publishes a raw-live route.
func (s Store) WithWriteFence(ctx context.Context, uid, conversationID string, write func(*docstore.Tx) error) error {
	return s.Docs.Fenced(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		if err := s.checkWrite(tx, uid, conversationID); err != nil {
			return err
		}
		return write(tx)
	})
}

func (s Store) checkWrite(tx *docstore.Tx, uid, conversationID string) error {
	gate, err := docstore.Doc(gateCollection, uid)
	if err != nil {
		return err
	}
	var fields map[string]any
	exists, getErr := tx.Get(gate, &fields)
	if getErr != nil {
		return getErr
	}
	if blocked, gateErr := gateBlocks(exists, fields, s.Clock.Now()); gateErr != nil || blocked {
		return errors.Join(gateErr, blockedErr(blocked))
	}
	return tombstoned(tx, uid, conversationID)
}

// CheckCommitted is the post-write re-check. It reports true when the conversation was
// tombstoned or a rival legal-hold deletion gate became active during the upload, so the
// writer withholds the receipt and checks scoped erase authority. It returns an error when the account began
// deletion or the authority cannot be read: either way no receipt is issued.
func (s Store) CheckCommitted(ctx context.Context, uid, conversationID string) (bool, error) {
	err := s.CheckWrite(ctx, uid, conversationID)
	if errors.Is(err, ErrConversationDeleted) || errors.Is(err, ErrDestructiveOperation) {
		return true, nil
	}
	return false, err
}

func blockedErr(blocked bool) error {
	if blocked {
		return ErrDestructiveOperation
	}
	return nil
}

func tombstoned(tx *docstore.Tx, uid, conversationID string) error {
	if conversationID == "" {
		return nil
	}
	tombstone, err := docstore.Doc("users", uid, tombstoneCollection, conversationID)
	if err != nil {
		return err
	}
	var fields map[string]any
	exists, err := tx.Get(tombstone, &fields)
	if err != nil {
		return err
	}
	if exists {
		return ErrConversationDeleted
	}
	return nil
}

// gateBlocks is _validated_gate then _gate_blocks. pushd never owns a gate, so a running
// gate of another kind always belongs to a rival.
func gateBlocks(exists bool, gate map[string]any, now time.Time) (bool, error) {
	if !exists {
		return false, nil
	}
	started, err := validGate(gate)
	if err != nil {
		return false, err
	}
	if gate["state"] != "running" || gate["kind"] == obsoleteGateKind {
		return false, nil
	}
	age := now.Sub(started)
	if truthy(gate["remote_inflight"]) {
		// An erasure whose outcome is unknown may still land: only settlement clears it.
		return true, nil
	}
	if expires, ok := gate["expires_at"].(time.Time); ok && !now.Before(expires) {
		return false, nil
	}
	return age < gateStaleAfter, nil
}

func validGate(gate map[string]any) (time.Time, error) {
	if gate["schema_version"] != gateSchema {
		return time.Time{}, ErrAuthority
	}
	switch gate["state"] {
	case "running", "failed", "completed":
	default:
		return time.Time{}, ErrAuthority
	}
	for _, key := range []string{"uid", "kind", "token"} {
		if text, ok := gate[key].(string); !ok || strings.TrimSpace(text) == "" {
			return time.Time{}, ErrAuthority
		}
	}
	started, ok := gate["started_at"].(time.Time)
	if !ok {
		return time.Time{}, ErrAuthority
	}
	if expires, present := gate["expires_at"]; present && expires != nil {
		if _, isTime := expires.(time.Time); !isTime {
			return time.Time{}, ErrAuthority
		}
	}
	return started, nil
}

// truthy is Python's bool() of a Firestore value.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case int64:
		return v != 0
	case float64:
		return v != 0
	case string:
		return v != ""
	case []any:
		return len(v) > 0
	case map[string]any:
		return len(v) > 0
	default:
		return true
	}
}
