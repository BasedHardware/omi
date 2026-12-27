// Package usercontentstore persists Slice A content behind the account deletion fence.
package usercontentstore

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Store connects the content routes to Firestore and Redis.
type Store struct {
	docs         *docstore.Store
	cache        *redisx.Client
	clock        clock.Clock
	newID        func() string
	profileCache ProfileCache
}

type record = usercontent.Record

// New constructs the adapter without opening connections.
func New(docs *docstore.Store, cache *redisx.Client, now clock.Clock, newID func() string) *Store {
	if newID == nil {
		newID = uuid.NewString
	}
	return &Store{docs: docs, cache: cache, clock: now, newID: newID, profileCache: ProfileCache{Enabled: cache != nil, GlobalVersion: "1"}}
}

// WithProfileCache returns a copy configured for the Python projection cache.
func (s *Store) WithProfileCache(cfg ProfileCache) *Store {
	copyStore := *s
	copyStore.profileCache = cfg
	return &copyStore
}

// Ports exposes the adapter through each content port.
func (s *Store) Ports() usercontent.Ports {
	return usercontent.Ports{Ratings: s, Usage: s, Recaps: s, Profiles: s, People: s}
}

func child(owner, collection, id string) (docstore.Ref, error) {
	ref, err := docstore.Doc("users", owner, collection, id)
	if errors.Is(err, docstore.ErrPath) {
		return ref, usercontent.ErrMissing
	}
	return ref, err
}
func get(tx *docstore.Tx, ref docstore.Ref) (record, error) {
	var row record
	found, err := tx.Get(ref, &row)
	if err == nil && !found {
		return nil, usercontent.ErrMissing
	}
	return row, err
}
func (s *Store) readChild(ctx context.Context, c docstore.Live, collection, id string) (record, error) {
	var row record
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		found, e := tx.Get([]string{collection, id}, &row)
		if errors.Is(e, docstore.ErrPath) || e == nil && !found {
			return usercontent.ErrMissing
		}
		return e
	})
	return row, err
}

// SummaryRating checks owner access before reading the legacy rating.
func (s *Store) SummaryRating(ctx context.Context, c apix.Call, id string) (*int64, error) {
	owner := c.Tenant()
	source, err := child(owner, "conversations", id)
	if errors.Is(err, usercontent.ErrMissing) {
		// A malformed ID cannot identify a rating.
		err = nil
		return nil, err
	}
	if err != nil {
		return nil, err
	}
	ref, err := docstore.Doc("analytics", legacyID("memory_summary"+id))
	if err != nil {
		return nil, err
	}
	var rating *int64
	err = s.docs.FencedRead(ctx, c, owner, func(tx *docstore.Tx) error {
		rating = nil
		rated, readErr := get(tx, source)
		if errors.Is(readErr, usercontent.ErrMissing) || readErr == nil && playback.Quarantined(rated) {
			return nil
		}
		if readErr != nil {
			return readErr
		}
		row, readErr := get(tx, ref)
		if errors.Is(readErr, usercontent.ErrMissing) {
			return nil
		}
		if readErr != nil {
			return readErr
		}
		if storedOwner, ok := row["uid"].(string); !ok || storedOwner != owner {
			return nil
		}
		value, ok := row["value"].(int64)
		if !ok {
			value = -1
		}
		rating = &value
		return nil
	})
	return rating, err
}

func legacyID(seed string) string {
	hash := sha256.Sum256([]byte(seed))
	hash[6] = hash[6]&0x0f | 0x40
	hash[8] = hash[8]&0x3f | 0x80
	return uuid.UUID(hash[:16]).String()
}

// Usage merges running counters and seeds an absent recap schedule.
func (s *Store) Usage(ctx context.Context, c apix.Call, u usercontent.Usage) error {
	owner := c.Tenant()
	ref, err := child(owner, "desktop_daily_usage", u.Date+"__"+u.Device)
	if err != nil {
		return err
	}
	now := s.clock.Now().UTC()
	hint := "cache:" + base64.StdEncoding.EncodeToString([]byte("desktop_usage_time_zone_known:"+owner))
	scheduleKnown := s.scheduleKnown(ctx, hint)
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	seeding := false
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		seeding = false
		row, readErr := usageCounters(tx, ref, u, now)
		if readErr != nil {
			return readErr
		}
		var schedule record
		var parentExists bool
		if !scheduleKnown {
			schedule, parentExists, readErr = scheduleDefaults(tx, parent, u.Zone)
			if readErr != nil {
				return readErr
			}
		}
		if writeErr := tx.Set(ref, row); writeErr != nil {
			return writeErr
		}
		if len(schedule) == 0 {
			return nil
		}
		seeding = true
		if parentExists {
			return tx.Update(parent, schedule)
		}
		return createScheduledOwner(tx, parent, owner, schedule)
	})
	countUsage(ctx, err, scheduleKnown, seeding)
	if err == nil && !scheduleKnown && s.cache != nil && c.Err() == nil {
		// Byte-equal to Python's json.dumps({'time_zone': zone}); the zone is a validated IANA name.
		cacheErr := s.cache.SetEX(ctx, hint, "{\"time_zone\": "+strconv.Quote(u.Zone)+"}", 6*time.Hour)
		writeacct.Record(ctx, writeacct.TZHint, writeacct.Result(cacheErr))
		if cacheErr != nil {
			return c.Err()
		}
	}
	return err
}

// countUsage records the usage row, the time-zone seed and, when the hint made both
// unnecessary, the hint itself. The hint write is counted where it happens.
func countUsage(ctx context.Context, err error, scheduleKnown, seeding bool) {
	writeacct.Record(ctx, writeacct.UsageRow, writeacct.Result(err))
	switch {
	case scheduleKnown:
		writeacct.Record(ctx, writeacct.TZSeed, writeacct.SkippedKnown)
		writeacct.Record(ctx, writeacct.TZHint, writeacct.SkippedKnown)
	case seeding:
		writeacct.Record(ctx, writeacct.TZSeed, writeacct.Result(err))
	case err == nil:
		writeacct.Record(ctx, writeacct.TZSeed, writeacct.SkippedKnown)
	}
}

func usageCounters(tx *docstore.Tx, ref docstore.Ref, u usercontent.Usage, now time.Time) (record, error) {
	var previous record
	if _, err := tx.Get(ref, &previous); err != nil {
		return nil, err
	}
	row := record{"date": u.Date, "timezone": u.Zone, "client_device_id": u.Device, "updated_at": now}
	for key, value := range u.Counters {
		row[key] = value
		if old, ok := previous[key].(int64); ok {
			row[key] = max(old, value)
		}
	}
	return row, nil
}

func (s *Store) scheduleKnown(ctx context.Context, key string) bool {
	if s.cache == nil {
		return false
	}
	raw, found, err := s.cache.Get(ctx, key)
	var hint struct {
		Zone string `json:"time_zone"`
	}
	return err == nil && found && json.Unmarshal([]byte(raw), &hint) == nil && hint.Zone != ""
}

func scheduleDefaults(tx *docstore.Tx, parent docstore.Ref, zone string) (record, bool, error) {
	var user record
	exists, err := tx.Get(parent, &user)
	if err != nil {
		return nil, false, err
	}
	if existing, ok := user["time_zone"].(string); ok && existing != "" {
		return nil, exists, nil
	}
	patch := record{"time_zone": zone}
	if _, ok := user["daily_summary_enabled"].(bool); !ok {
		patch["daily_summary_enabled"] = true
	}
	switch user["daily_summary_hour_local"].(type) {
	case int64, float64:
	default:
		patch["daily_summary_hour_local"] = 22
	}
	return patch, exists, nil
}

func createScheduledOwner(tx *docstore.Tx, parent docstore.Ref, owner string, schedule record) error {
	if err := tx.Create(parent, schedule); err != nil {
		return err
	}
	control, err := child(owner, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	epoch, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	return tx.Merge(control, record{
		"ready": false, "policy_dirty": true,
		"generation": hex.EncodeToString(generation[:]), "policy_epoch": hex.EncodeToString(epoch[:]),
	})
}

// Profile reads the owner’s profile projection.
func (s *Store) Profile(ctx context.Context, c apix.Call) (usercontent.Record, error) {
	var profile record
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var row struct {
			Profile record `firestore:"ai_user_profile"`
		}
		if _, readErr := tx.Get(nil, &row); readErr != nil {
			return readErr
		}
		var checkErr error
		profile, checkErr = tx.CurrentProfile(row.Profile)
		return checkErr
	})
	return profile, err
}

// checkedProfile returns the stored profile and what a read of it returns now, or nothing if that can't
// be checked. A text built on it then ends with the next deletion, however old.
func (s *Store) checkedProfile(ctx context.Context, c apix.Call) (stored, current record) {
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var row struct {
			Profile record `firestore:"ai_user_profile"`
		}
		if _, readErr := tx.Get(nil, &row); readErr != nil {
			return readErr
		}
		var checkErr error
		stored = row.Profile
		current, checkErr = tx.CurrentProfile(row.Profile)
		return checkErr
	})
	if err != nil {
		return nil, nil
	}
	return stored, current
}

// PatchProfile applies non-null fields to the latest stored profile and returns what a read returns
// now: empty while text from before a deletion waits to be written again.
func (s *Store) PatchProfile(ctx context.Context, c apix.Call, patch record) (usercontent.Record, error) {
	owner := c.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	var profile, before, seen record
	at := s.clock.Now().UTC()
	if patch["source"] == "exploration" {
		before, seen = s.checkedProfile(ctx, c)
	}
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var row struct {
			Profile record `firestore:"ai_user_profile"`
		}
		if _, readErr := tx.Get(ref, &row); readErr != nil {
			return readErr
		}
		profile = row.Profile
		if profile == nil {
			profile = record{}
		}
		current := seen // Another try of this transaction compares again.
		if before["profile_text"] != profile["profile_text"] {
			current = nil // Someone wrote another text since.
		}
		applyProfilePatch(profile, patch, current, at)
		return tx.Update(ref, record{"ai_user_profile": profile})
	})
	if err != nil {
		return profile, err
	}
	s.invalidateProfile(ctx, owner, s.profileCache)
	var current record
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var checkErr error
		current, checkErr = tx.CurrentProfile(profile)
		return checkErr
	})
	if err == nil && current != nil {
		return current, nil
	}
	return record{}, nil // The write is stored, so an unreadable check is not its failure.
}

// applyProfilePatch writes the fields of a patch into the stored profile. seen is the profile a client could read.
func applyProfilePatch(profile, patch, seen record, at time.Time) {
	if value, ok := patch["profile_text"]; ok {
		source, explicit := patch["source"]
		if explicit {
			profile["generated_at"] = at.Format("2006-01-02T15:04:05.999999+00:00")
		} else {
			source = "client"
		}
		docstore.SetProfileText(profile, value, source, seen, at)
	}
	for _, key := range []string{"generated_at", "data_sources_used"} {
		if value, ok := patch[key]; ok {
			profile[key] = value
		}
	}
}

func documentID(path string) string {
	return path[strings.LastIndex(path, "/")+1:]
}
