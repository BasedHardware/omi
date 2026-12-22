// Package usernotifications serves account notification preferences and device registration.
package usernotifications

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Preferences is the proactive notification preference.
type Preferences struct {
	Enabled   bool `json:"enabled"`
	Frequency int  `json:"frequency"`
}

// PreferencePatch distinguishes omitted settings from explicit zero values.
type PreferencePatch struct {
	Enabled   *bool
	Frequency *int
}

// Schedule is the daily recap preference.
type Schedule struct {
	Enabled bool   `json:"enabled"`
	Hour    int    `json:"hour"`
	Depth   string `json:"depth"`
}

// SchedulePatch updates only supplied daily recap preferences.
type SchedulePatch struct {
	Enabled *bool
	Hour    *int
	Depth   *string
}

// Registration binds a token and timezone to the authenticated owner and device.
type Registration struct {
	Device string
	Token  string
	Zone   string
	Order  *int64
}

// SettingsStore serves durable account preferences.
type SettingsStore interface {
	ReadPreferences(context.Context, apix.Call) (Preferences, error)
	UpdatePreferences(context.Context, apix.Call, PreferencePatch) (Preferences, error)
	ReadMentorFrequency(context.Context, apix.Call) (int, error)
	UpdateMentorFrequency(context.Context, apix.Call, int) error
	ReadSchedule(context.Context, apix.Call) (Schedule, error)
	UpdateSchedule(context.Context, apix.Call, SchedulePatch) error
}

// RegistrationStore persists device and timezone changes.
type RegistrationStore interface {
	SyncTimeZone(context.Context, apix.Call, string) error
	Register(context.Context, apix.Call, Registration) (bool, error)
}
