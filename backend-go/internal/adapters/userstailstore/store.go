// Package userstailstore implements tenant-fenced user settings.
package userstailstore

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type doc = map[string]any

// Store uses only injected dependencies. Authority hooks must complete before acknowledgement.
type Store struct {
	Docs        *docstore.Store
	Redis       *redisx.Client
	Clock       clock.Clock
	Codec       crypt.Codec
	Pepper      []byte
	SessionID   func() string
	Stage       string
	HarnessRoot string
	Reporting   func(string) bool
	Available   func(context.Context, apix.Call, string) (bool, error)
	Authority   Authority
}

// Authority connects existing privacy cascades and cached account decisions.
type Authority interface {
	PrivacyChange(context.Context, apix.Call, string) error
	InvalidateKeys(context.Context, apix.Call) error
	ConversationMigration(context.Context, apix.Call, string, []string) error
	Plan(context.Context, apix.Call) (string, error)
}

func field[T any](d doc, k string) T {
	if v, ok := d[k].(T); ok {
		return v
	}
	var zero T
	return zero
}

func (s Store) user(ctx context.Context, c apix.Call, fn func(*docstore.Tx, docstore.Ref) error) error {
	r, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return fn(tx, r) })
}

func (s Store) patch(ctx context.Context, c apix.Call, d doc) error {
	return s.user(ctx, c, func(tx *docstore.Tx, r docstore.Ref) error { return tx.Update(r, d) })
}

// Onboarding issues one short-lived admission until either completion flag is set.
func (s Store) Onboarding(ctx context.Context, c apix.Call) (map[string]any, error) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "onboarding_admission", "current")
	if err != nil {
		return nil, err
	}
	var state doc
	err = s.user(ctx, c, func(tx *docstore.Tx, r docstore.Ref) error {
		var user, admission doc
		if _, e := tx.Get(r, &user); e != nil {
			return e
		}
		v := field[doc](user, "onboarding")
		state = doc{"completed": field[bool](v, "completed"), "device_onboarding_completed": field[bool](v, "device_onboarding_completed"), "acquisition_source": field[string](v, "acquisition_source")}
		if v["completed"] == true || v["device_onboarding_completed"] == true {
			return nil
		}
		if _, e := tx.Get(ref, &admission); e != nil {
			return e
		}
		now := s.Clock.Now().UTC()
		if admission["status"] == "active" && field[time.Time](admission, "expires_at").After(now) && len(field[string](admission, "session_id")) >= 16 {
			return nil
		}
		return tx.Set(ref, doc{"schema_version": "onboarding_admission.v1", "uid": uid, "session_id": s.SessionID(), "status": "active", "issued_at": now, "expires_at": now.Add(20 * time.Minute)})
	})
	return state, err
}

// Sync changes recording privacy through the account authority.
func (s Store) Sync(ctx context.Context, c apix.Call, value bool) error {
	if !value {
		if err := s.authorize(ctx, c, "disable_sync"); err != nil {
			return err
		}
	}
	return s.patch(ctx, c, doc{"private_cloud_sync_enabled": value})
}

// Train never opts a caller into cloud sync without explicit consent.
func (s Store) Train(ctx context.Context, c apix.Call, sync bool) error {
	d := doc{"training_data_opt_in": doc{"status": "pending_review", "requested_at": s.Clock.Now().UTC()}}
	if sync {
		d["private_cloud_sync_enabled"] = true
	}
	return s.patch(ctx, c, d)
}

// Keys replaces the whole provider set, removing stale fingerprints.
func (s Store) Keys(ctx context.Context, c apix.Call, values map[string]string) error {
	if values != nil && len(s.Pepper) == 0 {
		return errors.New("missing fingerprint pepper")
	}
	hashes := map[string]string{}
	for provider, value := range values {
		mac := hmac.New(sha256.New, s.Pepper)
		mac.Write([]byte(value))
		hashes[provider] = hex.EncodeToString(mac.Sum(nil))
	}
	err := s.user(ctx, c, func(tx *docstore.Tx, r docstore.Ref) error {
		var user doc
		exists, e := tx.Get(r, &user)
		if e != nil {
			return e
		}
		v := field[doc](user, "byok")
		if v == nil {
			v = doc{}
		}
		v["active"], v["fingerprints"], v["last_seen_at"] = values != nil, hashes, s.Clock.Now().UTC()
		if !exists {
			return tx.Set(r, doc{"byok": v})
		}
		return tx.Update(r, doc{"byok": v})
	})
	if err != nil {
		return err
	}
	return s.Authority.InvalidateKeys(ctx, c)
}

func (s Store) fence(ctx context.Context, c apix.Call) error {
	return s.Docs.FencedRead(ctx, c, c.Tenant(), func(*docstore.Tx) error { return nil })
}

func (s Store) authorize(ctx context.Context, c apix.Call, action string) error {
	if err := s.fence(ctx, c); err != nil {
		return err
	}
	return s.Authority.PrivacyChange(ctx, c, action)
}

// Prefer checks catalog access before touching the Python preference key.
func (s Store) Prefer(ctx context.Context, c apix.Call, id string) error {
	if err := s.fence(ctx, c); err != nil {
		return err
	}
	if id != "omi-default-summary" {
		allowed, err := s.Available(ctx, c, id)
		if err != nil {
			return err
		}
		if !allowed {
			return userstail.Refuse(410, "App with ID '"+id+"' not found or not accessible.")
		}
	}
	if _, err := s.Redis.Do(ctx, "SET", "user:"+c.Tenant()+":preferred_app", id); err != nil {
		return userstail.Refuse(500, "Failed to store app preference.")
	}
	return nil
}

// Surface atomically detects the first open lease across multiple devices.
func (s Store) Surface(ctx context.Context, c apix.Call, session string, open bool) (bool, error) {
	if s.Reporting == nil || !s.Reporting(c.Tenant()) {
		return false, nil
	}
	if err := s.fence(ctx, c); err != nil {
		return false, err
	}
	sum := sha256.Sum256([]byte(c.Tenant()))
	base := s.Stage + ":demand-processing:v1:" + hex.EncodeToString(sum[:])
	const script = `local n=tonumber(ARGV[1])
 redis.call('ZREMRANGEBYSCORE',KEYS[1],'-inf',n)
 local was=redis.call('ZCARD',KEYS[1])
 if ARGV[3]=='1' then
 redis.call('ZADD',KEYS[1],n+90,ARGV[2])
 redis.call('SET',KEYS[2],n,'EX',604801)
 else redis.call('ZREM',KEYS[1],ARGV[2]) end
 redis.call('EXPIRE',KEYS[1],180)
 return was`
	flag := "0"
	if open {
		flag = "1"
	}
	v, err := s.Redis.Do(ctx, "EVAL", script, "2", base+":surfaces", base+":last_surface_open_at", redisx.Itoa(s.Clock.Now().Unix()), session, flag)
	return open && v.Int == 0 && err == nil, err
}
