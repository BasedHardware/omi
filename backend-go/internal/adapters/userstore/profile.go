// Package userstore projects only documented fields from older profile documents.
package userstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ReadProfile selects the fields exposed by the profile response.
func (s *Store) ReadProfile(ctx context.Context, call apix.Call) (*users.Profile, error) {
	var fields map[string]any
	if err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		_, err := tx.Get(nil, &fields)
		return err
	}); err != nil {
		return nil, err
	}
	if len(fields) == 0 {
		return nil, users.ErrProfileMissing
	}
	var migration, onboarding map[string]any
	if stored := storedValue[map[string]any](fields, "migration_status"); stored != nil {
		migration = *stored
	}
	if stored := storedValue[map[string]any](fields, "onboarding"); stored != nil {
		onboarding = *stored
	}
	created := storedValue[time.Time](fields, "created_at")
	if raw := storedValue[string](fields, "created_at"); raw != nil {
		if parsed, err := time.Parse(time.RFC3339Nano, *raw); err == nil {
			created = &parsed
		}
	}
	return &users.Profile{
		Language:                 storedValue[string](fields, "language"),
		StoreRecordingPermission: storedValue[bool](fields, "store_recording_permission"),
		UID:                      storedValue[string](fields, "uid"), Email: storedValue[string](fields, "email"),
		Name: storedValue[string](fields, "name"), TimeZone: storedValue[string](fields, "time_zone"),
		Motivation: storedValue[string](fields, "motivation"), UseCase: storedValue[string](fields, "use_case"),
		Job: storedValue[string](fields, "job"), Company: storedValue[string](fields, "company"),
		DataProtectionLevel: storedValue[string](fields, "data_protection_level"),
		CreatedAt:           created, MigrationStatus: migration, Onboarding: onboarding,
	}, nil
}

func storedValue[T any](fields map[string]any, key string) *T {
	value, ok := fields[key].(T)
	if !ok {
		return nil
	}
	return &value
}
