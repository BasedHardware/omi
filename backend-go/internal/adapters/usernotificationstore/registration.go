package usernotificationstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	deviceCollection = "fcm_tokens"
	fallbackDevice   = "unknown_default"
	legacyField      = "fcm_token"
	orderField       = "registration_order"
	tokenField       = "token"
)

// Register commits ordered tokens before legacy migration. Unversioned clients
// migrate first, then write their device and finally fill the schedule defaults.
func (s *Store) Register(ctx context.Context, call apix.Call, r usernotifications.Registration) (bool, error) {
	uid := call.Tenant()
	device, err := docstore.Doc("users", uid, deviceCollection, r.Device)
	if err != nil {
		return false, err
	}
	fallback, err := docstore.Doc("users", uid, deviceCollection, fallbackDevice)
	if err != nil {
		return false, err
	}
	if r.Order != nil {
		accepted, writeErr := s.ordered(ctx, call, device, r)
		if writeErr != nil || !accepted {
			return false, writeErr
		}
	}
	if err = s.migrate(ctx, call, fallback, r); err != nil {
		return false, err
	}
	if r.Order != nil {
		return true, nil
	}
	if err = s.write(ctx, call, func(tx *docstore.Tx, _ docstore.Ref) error {
		return tx.Merge(device, tokenPatch(r.Token, r.Zone))
	}); err != nil {
		return false, err
	}
	err = s.write(ctx, call, func(tx *docstore.Tx, user docstore.Ref) error {
		var current map[string]any
		exists, readErr := tx.Get(user, &current)
		if readErr != nil {
			return readErr
		}
		fields := scheduleDefaults(current)
		fields[zoneField] = r.Zone
		return writeSchedule(tx, user, uid, exists, fields)
	})
	return err == nil, err
}

func (s *Store) ordered(ctx context.Context, call apix.Call, device docstore.Ref, r usernotifications.Registration) (bool, error) {
	var accepted bool
	err := s.write(ctx, call, func(tx *docstore.Tx, user docstore.Ref) error {
		var previous, owner map[string]any
		if _, err := tx.Get(device, &previous); err != nil {
			return err
		}
		order, err := storedOrder(previous[orderField])
		if err != nil {
			return err
		}
		if float64(*r.Order) <= order {
			accepted = float64(*r.Order) == order && previous[tokenField] == r.Token && previous[zoneField] == r.Zone
			return nil
		}
		if _, err := tx.Get(user, &owner); err != nil {
			return err
		}
		token := tokenPatch(r.Token, r.Zone)
		token[orderField] = *r.Order
		if err := tx.Merge(device, token); err != nil {
			return err
		}
		fields := scheduleDefaults(owner)
		fields[zoneField] = r.Zone
		accepted = true
		return tx.Merge(user, fields)
	})
	return accepted && err == nil, err
}

// Incoming orders are bounded to 2^53-1. Python also compares stored
// floats and booleans numerically, but fails on a string.
func storedOrder(value any) (float64, error) {
	switch n := value.(type) {
	case nil:
	case int64:
		return float64(n), nil
	case float64:
		return n, nil
	case bool:
		if n {
			return 1, nil
		}
	default:
		return 0, &apix.Error{Status: 500, Reason: usernotifications.InvalidStoredOrder, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return 0, nil
}

func hasLegacyToken(value any) bool {
	switch n := value.(type) {
	case nil:
		return false
	case string:
		return n != ""
	case bool:
		return n
	case int64:
		return n != 0
	case float64:
		return n != 0
	case []byte:
		return len(n) > 0
	case []any:
		return len(n) > 0
	case map[string]any:
		return len(n) > 0
	}
	return true
}

func (s *Store) migrate(ctx context.Context, call apix.Call, fallback docstore.Ref, r usernotifications.Registration) error {
	var migrate bool
	err := s.write(ctx, call, func(tx *docstore.Tx, user docstore.Ref) error {
		var owner map[string]any
		if _, err := tx.Get(user, &owner); err != nil {
			return err
		}
		legacy := owner[legacyField]
		migrate = hasLegacyToken(legacy)
		if !migrate || r.Order != nil && r.Device == fallbackDevice {
			return nil
		}
		rows, err := tx.ScanChildren(user, docstore.GroupScan{
			Collection: deviceCollection, Fields: []string{tokenField}, Limit: 1,
			Filters: []docstore.Filter{{Field: tokenField, Operator: "==", Value: legacy}},
		})
		if err != nil || len(rows) > 0 {
			return err
		}
		return tx.Merge(fallback, tokenPatch(legacy, owner[zoneField]))
	})
	if err != nil {
		return err
	}
	if migrate {
		if err := s.write(ctx, call, func(tx *docstore.Tx, user docstore.Ref) error {
			return tx.Update(user, map[string]any{legacyField: docstore.DeleteField})
		}); err != nil {
			return err
		}
	}
	if r.Device == fallbackDevice {
		return nil
	}
	return s.write(ctx, call, func(tx *docstore.Tx, _ docstore.Ref) error {
		var old map[string]any
		if _, err := tx.Get(fallback, &old); err != nil {
			return err
		}
		if old[tokenField] == r.Token {
			return tx.Delete(fallback)
		}
		return nil
	})
}

func tokenPatch(token, zone any) map[string]any {
	return map[string]any{tokenField: token, zoneField: zone, "created_at": docstore.ServerTimestamp}
}
