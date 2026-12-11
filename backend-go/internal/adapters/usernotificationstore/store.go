// Package usernotificationstore persists notification state under the account fence.
package usernotificationstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	enabledField   = "notifications_enabled"
	frequencyField = "notification_frequency"
	mentorField    = "mentor_notification_frequency"
	summaryEnabled = "daily_summary_enabled"
	summaryHour    = "daily_summary_hour_local"
	summaryDepth   = "daily_summary_depth"
	zoneField      = "time_zone"
)

// Store persists notification preferences and tokens.
type Store struct {
	docs *docstore.Store
}

// New constructs a notification store.
func New(docs *docstore.Store) *Store { return &Store{docs: docs} }

func (s *Store) read(ctx context.Context, call apix.Call) (map[string]any, error) {
	ref, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	err = s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &fields)
		return readErr
	})
	return fields, err
}

func (s *Store) write(ctx context.Context, call apix.Call, fn func(*docstore.Tx, docstore.Ref) error) error {
	ref, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		return fn(tx, ref)
	})
}

func preferences(fields map[string]any) usernotifications.Preferences {
	enabled, ok := fields[enabledField].(bool)
	return usernotifications.Preferences{Enabled: !ok || enabled, Frequency: integer(fields[frequencyField], 0)}
}

func integer(value any, fallback int) int {
	switch n := value.(type) {
	case int64:
		return int(n)
	case float64:
		if n >= -0x1p63 && n < 0x1p63 {
			return int(n)
		}
	}
	return fallback
}

// ReadPreferences reads proactive notification settings with legacy defaults.
func (s *Store) ReadPreferences(ctx context.Context, call apix.Call) (usernotifications.Preferences, error) {
	fields, err := s.read(ctx, call)
	return preferences(fields), err
}

// UpdatePreferences merges requested settings into an existing user and returns the result.
func (s *Store) UpdatePreferences(ctx context.Context, call apix.Call, patch usernotifications.PreferencePatch) (usernotifications.Preferences, error) {
	updates := make(map[string]any, 2)
	if patch.Enabled != nil {
		updates[enabledField] = *patch.Enabled
	}
	if patch.Frequency != nil {
		updates[frequencyField] = *patch.Frequency
	}
	if len(updates) == 0 {
		return s.ReadPreferences(ctx, call)
	}
	var result usernotifications.Preferences
	err := s.write(ctx, call, func(tx *docstore.Tx, ref docstore.Ref) error {
		var current map[string]any
		exists, err := tx.Get(ref, &current)
		if err != nil {
			return err
		}
		if !exists {
			return docstore.ErrMissing
		}
		result = preferences(current)
		if patch.Enabled != nil {
			result.Enabled = *patch.Enabled
		}
		if patch.Frequency != nil {
			result.Frequency = *patch.Frequency
		}
		return tx.Update(ref, updates)
	})
	return result, err
}

// ReadMentorFrequency reads the current mentor preference without a local cache.
func (s *Store) ReadMentorFrequency(ctx context.Context, call apix.Call) (int, error) {
	fields, err := s.read(ctx, call)
	if enabled, ok := fields[mentorField].(bool); ok && enabled {
		return 1, err
	}
	return integer(fields[mentorField], 0), err
}

// UpdateMentorFrequency upserts the mentor frequency.
func (s *Store) UpdateMentorFrequency(ctx context.Context, call apix.Call, frequency int) error {
	return s.write(ctx, call, func(tx *docstore.Tx, ref docstore.Ref) error {
		return tx.Merge(ref, map[string]any{mentorField: frequency})
	})
}

// ReadSchedule reads daily summary preferences from one consistent snapshot.
func (s *Store) ReadSchedule(ctx context.Context, call apix.Call) (usernotifications.Schedule, error) {
	fields, err := s.read(ctx, call)
	depth := "brief"
	if stored, ok := fields[summaryDepth].(string); ok && (stored == "normal" || stored == "deep") {
		depth = stored
	}
	return usernotifications.Schedule{
		Enabled: fields[summaryEnabled] == nil || truthy(fields[summaryEnabled]),
		Hour:    integer(fields[summaryHour], 22),
		Depth:   depth,
	}, err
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
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true
	}
}

func scheduleDefaults(fields map[string]any) map[string]any {
	patch := make(map[string]any, 3)
	if _, ok := fields[summaryEnabled].(bool); !ok {
		patch[summaryEnabled] = true
	}
	switch fields[summaryHour].(type) {
	case int64, float64:
	default:
		patch[summaryHour] = 22
	}
	return patch
}

// UpdateSchedule applies all supplied daily preferences in one transaction.
func (s *Store) UpdateSchedule(ctx context.Context, call apix.Call, patch usernotifications.SchedulePatch) error {
	if patch.Enabled == nil && patch.Hour == nil && patch.Depth == nil {
		return nil
	}
	owner := call.Tenant()
	return s.write(ctx, call, func(tx *docstore.Tx, ref docstore.Ref) error {
		var current map[string]any
		exists, err := tx.Get(ref, &current)
		if err != nil {
			return err
		}
		fields := scheduleDefaults(current)
		if patch.Enabled != nil {
			fields[summaryEnabled] = *patch.Enabled
		}
		if patch.Hour != nil {
			fields[summaryHour] = *patch.Hour
		}
		if patch.Depth != nil {
			fields[summaryDepth] = *patch.Depth
		}
		return writeSchedule(tx, ref, owner, exists, fields)
	})
}

// SyncTimeZone updates the timezone and seeds missing schedule fields when it changes.
func (s *Store) SyncTimeZone(ctx context.Context, call apix.Call, zone string) error {
	owner := call.Tenant()
	err := s.write(ctx, call, func(tx *docstore.Tx, ref docstore.Ref) error {
		var current map[string]any
		exists, err := tx.Get(ref, &current)
		if err != nil {
			return err
		}
		if current[zoneField] == zone {
			return nil
		}
		fields := scheduleDefaults(current)
		fields[zoneField] = zone
		return writeSchedule(tx, ref, owner, exists, fields)
	})
	if err == nil || errors.Is(err, docstore.ErrOwnerDeleting) || ctx.Err() != nil || call.Err() != nil {
		return err
	}
	return usernotifications.TimeZoneWriteError()
}
