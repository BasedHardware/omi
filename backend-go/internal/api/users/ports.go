// Package users serves owner-scoped profile and settings through fenced ports.
package users

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Profile contains the fields exposed by the profile response.
type Profile struct {
	UID, Email, Name, TimeZone, Motivation, UseCase, Job, Company, DataProtectionLevel *string
	CreatedAt                                                                          *time.Time
	MigrationStatus                                                                    map[string]any
}

// Onboarding holds only fields explicitly supplied by the caller.
type Onboarding struct {
	Completed, DeviceCompleted *bool
	Source                     *string
}

// Preferences describes the saved transcription settings.
type Preferences struct {
	Single, UsesCustomSTT bool
	Vocabulary            []string
	CustomSTTSince        *time.Time
}

// Consent is the canonical location disclosure record.
type Consent struct {
	Status, Purpose      string
	Providers            []string
	GrantedAt, ExpiresAt time.Time
	RevokedAt            *time.Time
}

// Settings is the collection of projections used by the read routes.
type Settings struct {
	Recording, PrivateSync *bool
	Language               string
	Preferences            Preferences
	Consent                Consent
	TrainingStatus         *string
}

// Patch holds changes for one settings write.
type Patch struct {
	Onboarding *Onboarding
	Recording  *bool
	Language   string
	Single     *bool
	Vocabulary *[]string
	Consent    *Consent
}

// ErrProfileMissing means the owner has no profile fields.
var ErrProfileMissing = errors.New("user profile missing")

// Store reads and updates the authenticated owner document.
type Store interface {
	Read(context.Context, apix.Call) (Settings, error)
	ReadProfile(context.Context, apix.Call) (*Profile, error)
	Write(context.Context, apix.Call, Patch) error
}

// Ports supplies the store and request clock.
type Ports struct {
	Store Store
	Clock clock.Clock
}
