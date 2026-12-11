// Package userstore persists user API settings in the owner-fenced document store.
package userstore

import (
	"context"
	"encoding/base64"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store owns settings reads, writes, and post-commit cache eviction.
type Store struct {
	docs         *docstore.Store
	redis        *redisx.Client
	cacheVersion string
	log          *slog.Logger
}

// New constructs a store without opening network connections.
func New(docs *docstore.Store, cache *redisx.Client, version string, log *slog.Logger) *Store {
	if version == "" {
		version = "1"
	}
	return &Store{docs: docs, redis: cache, cacheVersion: version, log: log}
}

type storedProfile struct {
	UID                 *string        `firestore:"uid"`
	Email               *string        `firestore:"email"`
	Name                *string        `firestore:"name"`
	TimeZone            *string        `firestore:"time_zone"`
	Motivation          *string        `firestore:"motivation"`
	UseCase             *string        `firestore:"use_case"`
	Job                 *string        `firestore:"job"`
	Company             *string        `firestore:"company"`
	DataProtectionLevel *string        `firestore:"data_protection_level"`
	CreatedAt           *time.Time     `firestore:"created_at"`
	MigrationStatus     map[string]any `firestore:"migration_status"`
}

type storedPreferences struct {
	Single         bool       `firestore:"single_language_mode"`
	UsesCustomSTT  bool       `firestore:"uses_custom_stt"`
	Vocabulary     []string   `firestore:"vocabulary"`
	CustomSTTSince *time.Time `firestore:"custom_stt_since"`
}

type storedConsent struct {
	Status    string     `firestore:"status"`
	Purpose   string     `firestore:"purpose"`
	Providers []string   `firestore:"disclosed_providers"`
	GrantedAt time.Time  `firestore:"granted_at"`
	ExpiresAt time.Time  `firestore:"expires_at"`
	RevokedAt *time.Time `firestore:"revoked_at"`
}

type storedUser struct {
	storedProfile
	Recording   *bool             `firestore:"store_recording_permission"`
	PrivateSync *bool             `firestore:"private_cloud_sync_enabled"`
	Language    string            `firestore:"language"`
	Preferences storedPreferences `firestore:"transcription_preferences"`
	Consent     storedConsent     `firestore:"location_context_consent"`
	Training    struct {
		Status *string `firestore:"status"`
	} `firestore:"training_data_opt_in"`
}

func (s *Store) Read(ctx context.Context, call apix.Call) (users.Settings, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return users.Settings{}, err
	}
	var state storedUser
	var exists bool
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		var readErr error
		exists, readErr = tx.Get(ref, &state)
		return readErr
	})
	if err != nil || !exists {
		return users.Settings{}, err
	}
	p := state.storedProfile
	return users.Settings{
		Profile: &users.Profile{UID: p.UID, Email: p.Email, Name: p.Name, TimeZone: p.TimeZone,
			Motivation: p.Motivation, UseCase: p.UseCase, Job: p.Job, Company: p.Company,
			DataProtectionLevel: p.DataProtectionLevel, CreatedAt: p.CreatedAt, MigrationStatus: p.MigrationStatus},
		Recording: state.Recording, PrivateSync: state.PrivateSync, Language: state.Language,
		Preferences: users.Preferences(state.Preferences), Consent: users.Consent(state.Consent), TrainingStatus: state.Training.Status,
	}, nil
}

func (s *Store) Write(ctx context.Context, call apix.Call, patch users.Patch) error {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	fields, merge := mutations(patch)
	if len(fields) == 0 {
		return nil
	}
	if err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		if merge {
			return tx.Merge(ref, fields)
		}
		return tx.Update(ref, fields)
	}); err != nil {
		return err
	}
	s.invalidate(ctx, owner, patch)
	return nil
}

func mutations(p users.Patch) (map[string]any, bool) {
	fields := make(map[string]any)
	switch {
	case p.Consent != nil:
		fields["location_context_consent"] = storedConsent(*p.Consent)
		return fields, true
	case p.Onboarding != nil:
		onboarding := make(map[string]any)
		put(onboarding, "completed", p.Onboarding.Completed)
		put(onboarding, "device_onboarding_completed", p.Onboarding.DeviceCompleted)
		put(onboarding, "acquisition_source", p.Onboarding.Source)
		if len(onboarding) != 0 {
			fields["onboarding"] = onboarding
		}
		return fields, true
	case p.Language != "":
		fields["language"] = p.Language
		fields["transcription_preferences"] = map[string]any{"single_language_mode": *p.Single}
		return fields, true
	}
	put(fields, "store_recording_permission", p.Recording)
	put(fields, "transcription_preferences.single_language_mode", p.Single)
	put(fields, "transcription_preferences.vocabulary", p.Vocabulary)
	return fields, false
}

func put[T any](fields map[string]any, key string, value *T) {
	if value != nil {
		fields[key] = *value
	}
}

func (s *Store) invalidate(ctx context.Context, owner string, patch users.Patch) {
	if s.redis == nil {
		return
	}
	keys := make([]string, 0, 2)
	if patch.Consent != nil && patch.Consent.RevokedAt != nil {
		keys = append(keys, "users:"+owner+":geolocation")
	}
	if patch.Language != "" {
		keys = append(keys, s.cacheKey("user_language", owner))
	}
	if patch.Single != nil || patch.Vocabulary != nil {
		keys = append(keys, s.cacheKey("user_transcription_prefs", owner))
	}
	if len(keys) != 0 {
		// The committed Firestore value is authoritative. Redis entries expire independently.
		if _, err := s.redis.Del(ctx, keys...); err != nil && s.log != nil {
			s.log.WarnContext(ctx, "settings cache eviction failed")
		}
	}
}

func (s *Store) cacheKey(namespace, owner string) string {
	return "fs:v" + s.cacheVersion + ":" + namespace + ":v1:b64:" + base64.RawURLEncoding.EncodeToString([]byte(owner))
}
