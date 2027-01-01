// Package userstore persists user API settings in the owner-fenced document store.
package userstore

import (
	"context"
	"encoding/base64"
	"errors"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// Store owns settings reads, writes, and post-commit cache eviction.
type Store struct {
	docs         *docstore.Store
	redis        *redisx.Client
	cacheVersion string
	log          *slog.Logger
	homeID       func() (string, error)
}

// New constructs a store without opening network connections.
func New(docs *docstore.Store, cache *redisx.Client, version string, log *slog.Logger) *Store {
	if version == "" {
		version = "1"
	}
	return &Store{docs: docs, redis: cache, cacheVersion: version, log: log, homeID: randomHomeID}
}

type storedPreferences struct {
	Single         bool       `firestore:"single_language_mode"`
	UsesCustomSTT  bool       `firestore:"uses_custom_stt"`
	Vocabulary     []string   `firestore:"vocabulary"`
	CustomSTTSince *time.Time `firestore:"custom_stt_since"`
}

type storedUser struct {
	Recording   *bool             `firestore:"store_recording_permission"`
	PrivateSync any               `firestore:"private_cloud_sync_enabled"`
	Language    string            `firestore:"language"`
	Preferences storedPreferences `firestore:"transcription_preferences"`
	Training    map[string]any    `firestore:"training_data_opt_in"`
}

func (s *Store) Read(ctx context.Context, call apix.Call) (users.Settings, error) {
	var state storedUser
	var exists bool
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var readErr error
		// Decoding leaves an absent field at this default; a stored null replaces it.
		state = storedUser{PrivateSync: true}
		exists, readErr = tx.Get(nil, &state)
		return readErr
	})
	if err != nil || !exists {
		return users.Settings{}, err
	}
	privateSync := state.PrivateSync == true
	return users.Settings{
		Recording: state.Recording, PrivateSync: &privateSync, Language: state.Language,
		Preferences:     users.Preferences(state.Preferences),
		TrainingOptedIn: len(state.Training) != 0, TrainingStatus: storedValue[string](state.Training, "status"),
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
		if patch.Onboarding != nil {
			writeacct.Record(ctx, writeacct.Onboarding, writeacct.SkippedUnchanged)
		}
		return nil
	}
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		if merge {
			return tx.Merge(ref, fields)
		}
		if updateErr := tx.Update(ref, fields); updateErr != nil {
			return updateErr
		}
		if patch.Recording != nil {
			return s.invalidateHomePolicy(tx, owner)
		}
		return nil
	})
	if patch.Onboarding != nil {
		writeacct.Record(ctx, writeacct.Onboarding, writeacct.Result(err))
	}
	if err != nil {
		if patch.Feedback != nil && errors.Is(err, docstore.ErrMissing) {
			return users.ErrProfileMissing
		}
		return err
	}
	s.invalidate(ctx, owner, patch)
	return nil
}

func mutations(p users.Patch) (map[string]any, bool) {
	fields := make(map[string]any)
	switch {
	case p.Feedback != nil:
		fields["pendant_stop_feedback"] = map[string]any{
			"reason": p.Feedback.Reason, "details": p.Feedback.Details,
			"days_without_connection": p.Feedback.Days, "timestamp": p.Feedback.Timestamp,
		}
		return fields, false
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
