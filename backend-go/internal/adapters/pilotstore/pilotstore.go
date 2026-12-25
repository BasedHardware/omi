// Package pilotstore is the Firestore and Redis side of the parity harness's fixture unit
// (internal/api/pilot). It reads and writes the same documents the Python routes do, through
// docstore, so the parity runner can compare them. It is a fixture, deleted with the pilot.
package pilotstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// throttleSeconds is how long Python holds off a repeat registration write for the same
// user and platform or device (try_acquire_*_write_lock in backend/database/redis_db.py).
const throttleSeconds = "600"

// listWindow is the most rows the fixture reads for one list request: the route's largest
// limit. A request whose offset and limit reach past it is outside the fixture.
const listWindow = 500

// ErrOutsideFixture reports a request the fixture does not reproduce.
var ErrOutsideFixture = errors.New("pilotstore: outside the fixture")

// Store serves the pilot unit's ports.
type Store struct {
	docs  *docstore.Store
	redis *redisx.Client
	clock clock.Clock
}

// New returns a store. redis may be nil: every registration write then goes through, as it
// does in Python when Redis is unreachable.
func New(docs *docstore.Store, redis *redisx.Client, c clock.Clock) *Store {
	return &Store{docs: docs, redis: redis, clock: c}
}

// Marker reads the owner's account-deletion marker: whether it exists and its raw status.
func (s *Store) Marker(ctx context.Context, owner string) (exists bool, status any, err error) {
	fields, err := s.docs.ReadDeletionMarker(ctx, owner)
	if err != nil {
		return false, nil, err
	}
	if fields == nil {
		return false, nil, nil
	}
	return true, fields["wipe_status"], nil
}

// Register records where the request came from: the platform on users/{owner} and the
// device under users/{owner}/client_devices. Each write is skipped while its Redis throttle
// key is held, and both happen in one fenced transaction. The user document must exist: a
// first-seen user is outside the fixture (ErrOutsideFixture).
func (s *Store) Register(ctx context.Context, live docstore.Live, owner string, client pilot.Device) error {
	platform, wantPlatform := client.PlatformWrite()
	if wantPlatform {
		wantPlatform = s.acquire(ctx, "users:"+owner+":platform_write:"+platform.Coarse)
	}
	device, wantDevice := client.Registration()
	if wantDevice {
		wantDevice = s.acquire(ctx, "users:"+owner+":client_device_write:"+device.ID)
	}
	if !wantPlatform && !wantDevice {
		return nil
	}
	write := registration{owner: owner, now: s.clock.Now(), platform: platform, device: device}
	write.wantPlatform, write.wantDevice = wantPlatform, wantDevice
	return s.docs.Fenced(ctx, live, owner, write.apply)
}

// registration is one request's platform and device writes, as decided before the
// transaction starts.
type registration struct {
	owner                    string
	now                      time.Time
	platform                 pilot.PlatformWrite
	device                   pilot.DeviceWrite
	wantPlatform, wantDevice bool
}

// apply reads what it needs and then writes: Firestore reads come before writes in a
// transaction.
func (r registration) apply(tx *docstore.Tx) error {
	userRef, err := docstore.Doc("users", r.owner)
	if err != nil {
		return err
	}
	var user map[string]any
	userExists := false
	if r.wantPlatform {
		if userExists, err = tx.Get(userRef, &user); err != nil {
			return err
		}
		// A user seen for the first time also gets a privacy token document in Python.
		// The fixture does not reproduce that, so it refuses instead of writing half of it.
		if !userExists {
			return ErrOutsideFixture
		}
	}
	if !r.wantDevice {
		return r.writePlatform(tx, userRef, user)
	}
	deviceRef, err := docstore.Doc("users", r.owner, "client_devices", r.device.ID)
	if err != nil {
		return err
	}
	var seen map[string]any
	deviceExists, err := tx.Get(deviceRef, &seen)
	if err != nil {
		return err
	}
	if r.wantPlatform {
		if err = r.writePlatform(tx, userRef, user); err != nil {
			return err
		}
	}
	return tx.Merge(deviceRef, r.device.Fields(r.now, !deviceExists))
}

// writePlatform updates a user document that exists.
func (r registration) writePlatform(tx *docstore.Tx, ref docstore.Ref, user map[string]any) error {
	var used []any
	if stored, ok := user["platforms_used"].([]any); ok {
		used = stored
	}
	return tx.Update(ref, r.platform.Fields(r.now, user["signup_platform"], user["created_at"], used))
}

// acquire takes a throttle key. It fails open, as Python does: a Redis fault lets the
// write through, because a repeated merge of the same fields is harmless.
func (s *Store) acquire(ctx context.Context, key string) bool {
	if s.redis == nil {
		return true
	}
	reply, err := s.redis.Do(ctx, "SET", key, "1", "EX", throttleSeconds, "NX")
	if err != nil {
		return true
	}
	return !reply.Nil
}

// List returns the owner's historical rows, newest first, for a validated request. It
// refuses the read for an owner being deleted.
func (s *Store) List(ctx context.Context, live docstore.Live, owner string, request pilot.ListRequest) ([]pilot.Memory, error) {
	if live.Tenant() != owner {
		return nil, docstore.ErrOwnerMismatch
	}
	if request.Offset < 0 || request.Limit < 1 || request.Offset > listWindow-request.Limit {
		return nil, ErrOutsideFixture
	}
	var rows []pilot.Memory
	err := s.docs.ReadTenant(ctx, live, func(tx docstore.TenantReadTx) error {
		found, scanErr := tx.ScanChildren(nil, docstore.GroupScan{
			Collection: "memories",
			Orders:     []docstore.ScanOrder{{Field: "created_at", Descending: true}},
			Fields: []string{
				"id", "uid", "content", "category", "visibility", "tags", "manually_added", "reviewed", "edited",
				"is_locked", "user_review", "created_at", "updated_at",
			},
			Limit: request.Offset + request.Limit,
		})
		if scanErr != nil {
			return scanErr
		}
		rows = make([]pilot.Memory, 0, len(found))
		for _, row := range found {
			rows = append(rows, memory(row.Fields))
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return request.Page(rows), nil
}

// memory reads one projected row. A field of the wrong type reads as its zero value: the
// fixture's cases seed well-formed rows only.
func memory(fields map[string]any) pilot.Memory {
	text := func(name string) string { return field[string](fields, name) }
	flag := func(name string) bool { return field[bool](fields, name) }
	at := func(name string) time.Time { return field[time.Time](fields, name) }
	m := pilot.Memory{
		ID: text("id"), UID: text("uid"), Content: text("content"), Category: text("category"),
		Visibility: text("visibility"), ManuallyAdded: flag("manually_added"), Reviewed: flag("reviewed"),
		Edited: flag("edited"), Locked: flag("is_locked"), CreatedAt: at("created_at"), UpdatedAt: at("updated_at"),
	}
	if review, ok := fields["user_review"].(bool); ok {
		m.UserReview = &review
	}
	if tags, ok := fields["tags"].([]any); ok {
		for _, tag := range tags {
			if value, isText := tag.(string); isText {
				m.Tags = append(m.Tags, value)
			}
		}
	}
	return m
}

// field reads one stored field as T, or T's zero value when it is absent or another type.
func field[T any](fields map[string]any, name string) T {
	var zero T
	if value, ok := fields[name].(T); ok {
		return value
	}
	return zero
}

var _ pilot.Store = (*Store)(nil)

// RegisterDevice records activity for the authenticated fixture owner.
func (s *Store) RegisterDevice(ctx context.Context, call apix.Call, device pilot.Device) error {
	return s.Register(ctx, call, call.Tenant(), device)
}

// ListMemories reads the authenticated fixture owner's page.
func (s *Store) ListMemories(ctx context.Context, call apix.Call, req pilot.ListRequest) ([]pilot.Memory, error) {
	return s.List(ctx, call, call.Tenant(), req)
}
