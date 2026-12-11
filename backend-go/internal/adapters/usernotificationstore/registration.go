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

// Register accepts a device registration and its schedule updates atomically.
func (s *Store) Register(ctx context.Context, call apix.Call, registration usernotifications.Registration) (bool, error) {
	uid := call.Tenant()
	device, err := docstore.Doc("users", uid, deviceCollection, registration.Device)
	if err != nil {
		return false, err
	}
	fallback, err := docstore.Doc("users", uid, deviceCollection, fallbackDevice)
	if err != nil {
		return false, err
	}

	var accepted bool
	err = s.write(ctx, call, func(tx *docstore.Tx, user docstore.Ref) error {
		var applyErr error
		accepted, applyErr = applyRegistration(tx, user, device, fallback, uid, registration)
		return applyErr
	})
	return err == nil && accepted, err
}

func applyRegistration(tx *docstore.Tx, user, device, fallback docstore.Ref, uid string, registration usernotifications.Registration) (bool, error) {
	if registration.Order != nil {
		var previous map[string]any
		if _, err := tx.Get(device, &previous); err != nil {
			return false, err
		}
		if order, ok := previous[orderField].(int64); ok && *registration.Order <= order {
			return *registration.Order == order && previous[tokenField] == registration.Token && previous[zoneField] == registration.Zone, nil
		}
	}

	var owner map[string]any
	exists, err := tx.Get(user, &owner)
	if err != nil {
		return false, err
	}
	if err := reconcileLegacy(tx, user, fallback, uid, registration, owner); err != nil {
		return false, err
	}

	token := tokenPatch(registration.Token, registration.Zone)
	if registration.Order != nil {
		token[orderField] = *registration.Order
	}
	if err := tx.Merge(device, token); err != nil {
		return false, err
	}

	fields := scheduleDefaults(owner)
	fields[zoneField] = registration.Zone
	if legacy, ok := owner[legacyField].(string); ok && legacy != "" {
		fields[legacyField] = docstore.DeleteField
	}
	if exists {
		return true, tx.Update(user, fields)
	}
	return true, tx.Create(user, fields)
}

func reconcileLegacy(tx *docstore.Tx, user, fallback docstore.Ref, uid string, registration usernotifications.Registration, owner map[string]any) error {
	if registration.Device == fallbackDevice {
		return nil
	}
	legacy, hasLegacy := owner[legacyField].(string)
	if hasLegacy && legacy != "" && legacy != registration.Token {
		migrate, err := migrateLegacy(tx, user, uid, registration.Device, legacy)
		if err != nil {
			return err
		}
		if migrate {
			zone := owner[zoneField]
			if registration.Order != nil {
				zone = registration.Zone
			}
			return tx.Merge(fallback, tokenPatch(legacy, zone))
		}
	}

	var oldFallback map[string]any
	if _, err := tx.Get(fallback, &oldFallback); err != nil {
		return err
	}
	if oldFallback[tokenField] == registration.Token {
		return tx.Delete(fallback)
	}
	return nil
}

func tokenPatch(token string, zone any) map[string]any {
	return map[string]any{tokenField: token, zoneField: zone, "created_at": docstore.ServerTimestamp}
}

func migrateLegacy(tx *docstore.Tx, user docstore.Ref, uid, device, legacy string) (bool, error) {
	// Only the target row can stop matching after this transaction.
	rows, err := tx.ScanChildren(user, docstore.GroupScan{
		Collection: deviceCollection, Fields: []string{tokenField}, Limit: 2,
		Filters: []docstore.Filter{{Field: tokenField, Operator: "==", Value: legacy}},
	})
	if err != nil {
		return false, err
	}
	target := "users/" + uid + "/" + deviceCollection + "/" + device
	for _, row := range rows {
		if row.Path != target {
			return false, nil
		}
	}
	return true, nil
}
