// Package pilotstore is the Firestore and Redis side of the parity harness's fixture unit
// (internal/api/pilot). It reads and writes the same documents the Python routes do, through
// docstore, so the parity runner can compare them. It is a fixture, deleted with the pilot.
package pilotstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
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
// key is held, and both happen in one fenced transaction.
func (s *Store) Register(ctx context.Context, live docstore.Live, owner string, device pilot.Device) error {
	platform, wantPlatform := device.PlatformWrite()
	if wantPlatform {
		wantPlatform = s.acquire(ctx, "users:"+owner+":platform_write:"+platform.Coarse)
	}
	registration, wantDevice := device.Registration()
	if wantDevice {
		wantDevice = s.acquire(ctx, "users:"+owner+":client_device_write:"+registration.ID)
	}
	if !wantPlatform && !wantDevice {
		return nil
	}
	now := s.clock.Now()
	return s.docs.Fenced(ctx, live, owner, func(tx *docstore.Tx) error {
		// Firestore reads come before writes in a transaction.
		var user, seen map[string]any
		userRef, deviceRef, err := refs(owner, registration.ID, wantDevice)
		if err != nil {
			return err
		}
		userExists, deviceExists := false, false
		if wantPlatform {
			if userExists, err = tx.Get(userRef, &user); err != nil {
				return err
			}
		}
		if wantDevice {
			if deviceExists, err = tx.Get(deviceRef, &seen); err != nil {
				return err
			}
		}
		if wantPlatform {
			if err := writePlatform(tx, userRef, platform, now, userExists, user); err != nil {
				return err
			}
		}
		if wantDevice {
			return tx.Merge(deviceRef, registration.Fields(now, !deviceExists))
		}
		return nil
	})
}

func refs(owner, deviceID string, wantDevice bool) (user, device docstore.Ref, err error) {
	if user, err = docstore.Doc("users", owner); err != nil || !wantDevice {
		return user, device, err
	}
	device, err = docstore.Doc("users", owner, "client_devices", deviceID)
	return user, device, err
}

func writePlatform(tx *docstore.Tx, ref docstore.Ref, write pilot.PlatformWrite, now time.Time, exists bool, user map[string]any) error {
	used, _ := user["platforms_used"].([]any)
	fields := write.Fields(now, exists, user["signup_platform"], user["created_at"], used)
	if exists {
		return tx.Update(ref, fields)
	}
	return tx.Merge(ref, fields)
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
	if request.Offset+request.Limit > listWindow {
		return nil, ErrOutsideFixture
	}
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	var rows []pilot.Memory
	err = s.docs.FencedRead(ctx, live, owner, func(tx *docstore.Tx) error {
		found, err := tx.ScanChildren(parent, docstore.GroupScan{
			Collection: "memories",
			Orders:     []docstore.ScanOrder{{Field: "created_at", Descending: true}},
			Fields: []string{
				"id", "uid", "content", "category", "visibility", "tags", "manually_added", "reviewed", "edited",
				"is_locked", "user_review", "created_at", "updated_at",
			},
			Limit: request.Offset + request.Limit,
		})
		if err != nil {
			return err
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
	text := func(name string) string { value, _ := fields[name].(string); return value }
	flag := func(name string) bool { value, _ := fields[name].(bool); return value }
	at := func(name string) time.Time { value, _ := fields[name].(time.Time); return value }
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
