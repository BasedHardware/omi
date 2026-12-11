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

type orderDecision uint8

const (
	acceptRegistration orderDecision = iota
	retryRegistration
	rejectRegistration
)

func checkOrder(tx *docstore.Tx, device docstore.Ref, registration usernotifications.Registration) (orderDecision, error) {
	if registration.Order == nil {
		return acceptRegistration, nil
	}
	var previous map[string]any
	if _, err := tx.Get(device, &previous); err != nil {
		return rejectRegistration, err
	}
	order, ordered := previous[orderField].(int64)
	if !ordered || *registration.Order > order {
		return acceptRegistration, nil
	}
	if *registration.Order == order && previous[tokenField] == registration.Token && previous[zoneField] == registration.Zone {
		return retryRegistration, nil
	}
	return rejectRegistration, nil
}

func applyRegistration(tx *docstore.Tx, user, device, fallback docstore.Ref, uid string, registration usernotifications.Registration) (bool, error) {
	decision, err := checkOrder(tx, device, registration)
	if err != nil || decision == rejectRegistration {
		return false, err
	}
	retry := decision == retryRegistration

	var owner map[string]any
	exists, err := tx.Get(user, &owner)
	if err != nil {
		return false, err
	}
	if err := reconcileLegacy(tx, user, fallback, uid, registration, owner, retry); err != nil {
		return false, err
	}

	legacy := legacyToken(owner)
	if retry {
		if legacy != "" {
			return true, tx.Update(user, map[string]any{legacyField: docstore.DeleteField})
		}
		return true, nil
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
	if legacy != "" {
		fields[legacyField] = docstore.DeleteField
	}
	if registration.Order != nil {
		if legacy == "" {
			return true, tx.Merge(user, fields)
		}
		// An ordered registration's owner upsert rotates the privacy memo.
		// Preserve that rotation when the same transaction deletes a legacy field.
		if err := tx.RotateBatchPrivacyToken(uid); err != nil {
			return false, err
		}
	}
	return true, writeSchedule(tx, user, uid, exists, fields)
}

func reconcileLegacy(tx *docstore.Tx, user, fallback docstore.Ref, uid string, registration usernotifications.Registration, owner map[string]any, retry bool) error {
	if registration.Device == fallbackDevice {
		return nil
	}
	legacy := legacyToken(owner)
	if legacy != "" && legacy != registration.Token {
		migrate, err := migrateLegacy(tx, user, uid, registration, legacy)
		if err != nil {
			return err
		}
		if migrate {
			zone := owner[zoneField]
			if registration.Order != nil && !retry {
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

func legacyToken(owner map[string]any) string {
	if token, ok := owner[legacyField].(string); ok {
		return token
	}
	return ""
}

func tokenPatch(token string, zone any) map[string]any {
	return map[string]any{tokenField: token, zoneField: zone, "created_at": docstore.ServerTimestamp}
}

func migrateLegacy(tx *docstore.Tx, user docstore.Ref, uid string, registration usernotifications.Registration, legacy string) (bool, error) {
	// Python scans after writing an ordered target, but before writing an unversioned target.
	// In the ordered case, only the target's prior row can stop matching.
	rows, err := tx.ScanChildren(user, docstore.GroupScan{
		Collection: deviceCollection, Fields: []string{tokenField}, Limit: 2,
		Filters: []docstore.Filter{{Field: tokenField, Operator: "==", Value: legacy}},
	})
	if err != nil {
		return false, err
	}
	target := "users/" + uid + "/" + deviceCollection + "/" + registration.Device
	for _, row := range rows {
		if registration.Order == nil || row.Path != target {
			return false, nil
		}
	}
	return true, nil
}
