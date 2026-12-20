package authfences

import (
	"context"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// StateStore reads one tenant's BYOK enrolment. A missing enrolment yields zero State.
// The returned state is an immutable snapshot.
type StateStore interface {
	BYOKState(ctx context.Context, live docstore.Live) (rules.State, error)
}

// TenantReader binds the read to the live tenant and its deletion fence.
type TenantReader interface {
	ReadTenant(context.Context, docstore.Live, func(docstore.TenantReadTx) error) error
}

var _ TenantReader = (*docstore.Store)(nil)

type tenantStateStore struct {
	root TenantReader
}

func (s tenantStateStore) BYOKState(ctx context.Context, live docstore.Live) (rules.State, error) {
	var fields map[string]any
	var found bool
	err := s.root.ReadTenant(ctx, live, func(tx docstore.TenantReadTx) error {
		var err error
		found, err = tx.Get(nil, &fields)
		return err
	})
	if err != nil || !found {
		return rules.State{}, err
	}
	value, exists := fields["byok"]
	if !exists {
		return rules.State{}, nil
	}
	return decodeState(value), nil
}

func decodeState(value any) rules.State {
	fields, ok := value.(map[string]any)
	if !ok {
		return rules.State{Malformed: true}
	}
	lastSeen, hasLastSeen := fields["last_seen_at"].(time.Time)
	state := rules.State{Active: truthy(fields["active"]), LastSeen: lastSeen, HasLastSeen: hasLastSeen}
	raw, exists := fields["fingerprints"]
	if !exists {
		return state
	}
	fingerprints, ok := raw.(map[string]any)
	if !ok {
		return rules.State{Malformed: true}
	}
	if len(fingerprints) > 0 {
		state.Fingerprints = make(map[string]rules.Fingerprint, len(fingerprints))
	}
	for provider, value := range fingerprints {
		fp, ok := value.(string)
		if !ok || !ascii(fp) {
			return rules.State{Malformed: true}
		}
		state.Fingerprints[provider] = rules.Fingerprint(fp)
	}
	return state
}

func ascii(value string) bool {
	for i := range len(value) {
		if value[i] >= utf8.RuneSelf {
			return false
		}
	}
	return true
}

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
		return len(v) != 0
	case []byte:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true // timestamps, references and other Firestore objects
	}
}
