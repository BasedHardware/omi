package pilotstore_test

import (
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pilotstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

var (
	now    = time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	laptop = pilot.Device{Platform: "macOS", Hash: "0a1b2c3d", Version: "0.12.400"}
)

func fields(t *testing.T, b docstoretest.Bench, path string) map[string]any {
	t.Helper()
	snapshot, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatalf("%s: %v", path, err)
	}
	return snapshot.Data()
}

func TestRegisterWritesThePlatformAndTheDeviceInOneFencedTransaction(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := pilotstore.New(b.Store, nil, clock.Fixed{T: now})
	owner := "uid-test-1"
	// A user seen for the first time is outside the fixture: nothing is written.
	if err := store.Register(t.Context(), apitest.CallForTest(t, owner), owner, laptop); !errors.Is(err, pilotstore.ErrOutsideFixture) {
		t.Fatalf("register for a user with no document: %v, want ErrOutsideFixture", err)
	}
	if b.Exists(t, "users/"+owner) || b.Exists(t, "users/"+owner+"/client_devices/macos_0a1b2c3d") {
		t.Fatal("a refused registration wrote a document")
	}
	if _, err := b.Raw.Doc("users/"+owner).Set(t.Context(), map[string]any{"uid": owner}); err != nil {
		t.Fatal(err)
	}
	if err := store.Register(t.Context(), apitest.CallForTest(t, owner), owner, laptop); err != nil {
		t.Fatal(err)
	}
	user := fields(t, b, "users/"+owner)
	if user["last_active_platform"] != "desktop" || user["last_active_os"] != "macos" || user["signup_platform"] != "desktop" {
		t.Errorf("user: %v", user)
	}
	if at, ok := user["last_active_at_desktop"].(time.Time); !ok || !at.Equal(now) {
		t.Errorf("last_active_at_desktop = %v, want the fixed clock", user["last_active_at_desktop"])
	}
	device := fields(t, b, "users/"+owner+"/client_devices/macos_0a1b2c3d")
	if device["platform"] != "macos" || device["device_class"] != "desktop" || device["app_version"] != "0.12.400" {
		t.Errorf("device: %v", device)
	}
	if first, ok := device["first_seen_at"].(time.Time); !ok || !first.Equal(now) {
		t.Errorf("first_seen_at = %v", device["first_seen_at"])
	}

	// A later request keeps the first sighting and the sign-up platform, and moves last seen.
	later := now.Add(time.Hour)
	again := pilotstore.New(b.Store, nil, clock.Fixed{T: later})
	phone := pilot.Device{Platform: "ios", Hash: "0a1b2c3d"}
	for _, d := range []pilot.Device{laptop, phone} {
		if err := again.Register(t.Context(), apitest.CallForTest(t, owner), owner, d); err != nil {
			t.Fatal(err)
		}
	}
	device = fields(t, b, "users/"+owner+"/client_devices/macos_0a1b2c3d")
	first, firstOK := device["first_seen_at"].(time.Time)
	last, lastOK := device["last_seen_at"].(time.Time)
	if !firstOK || !lastOK || !first.Equal(now) || !last.Equal(later) {
		t.Errorf("first_seen_at %v, last_seen_at %v", device["first_seen_at"], device["last_seen_at"])
	}
	user = fields(t, b, "users/"+owner)
	used, usedOK := user["platforms_used"].([]any)
	if !usedOK || user["signup_platform"] != "desktop" || user["last_active_platform"] != "mobile" || len(used) != 2 {
		t.Errorf("user after a second platform: %v", user)
	}
}

func TestRegisterWritesNothingForHeadersThatNameNoDevice(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := pilotstore.New(b.Store, nil, clock.Fixed{T: now})
	owner := "uid-test-1"
	if err := store.Register(t.Context(), apitest.CallForTest(t, owner), owner, pilot.Device{Platform: "toaster", Hash: "zz"}); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, "users/"+owner) {
		t.Error("an unknown platform wrote the user document")
	}
}

func TestRegisterSkipsAWriteWhileItsThrottleKeyIsHeld(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	owner := redistest.Unique(t, "uid-test-")
	store := pilotstore.New(b.Store, redis, clock.Fixed{T: now})
	if _, err := b.Raw.Doc("users/"+owner).Set(t.Context(), map[string]any{"uid": owner}); err != nil {
		t.Fatal(err)
	}
	if err := store.Register(t.Context(), apitest.CallForTest(t, owner), owner, laptop); err != nil {
		t.Fatal(err)
	}
	device := "users/" + owner + "/client_devices/macos_0a1b2c3d"
	if !b.Exists(t, device) {
		t.Fatal("the first request did not register the device")
	}
	if _, err := b.Raw.Doc(device).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/"+owner).Set(t.Context(), map[string]any{"uid": owner}); err != nil {
		t.Fatal(err)
	}
	if err := store.Register(t.Context(), apitest.CallForTest(t, owner), owner, laptop); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, device) || fields(t, b, "users/"+owner)["last_active_platform"] != nil {
		t.Error("a throttled request wrote again")
	}
}

func TestAnOwnerBeingDeletedGetsNothingWrittenAndNothingRead(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := pilotstore.New(b.Store, nil, clock.Fixed{T: now})
	owner := "uid-test-1"
	b.Mark(t, owner, map[string]any{"uid": owner, "wipe_status": "pending"})
	exists, status, err := store.Marker(t.Context(), owner)
	if err != nil || !exists || status != "pending" {
		t.Fatalf("marker = %v %v %v", exists, status, err)
	}
	if err := store.Register(t.Context(), apitest.CallForTest(t, owner), owner, laptop); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("register: %v, want ErrOwnerDeleting", err)
	}
	if b.Exists(t, "users/"+owner) {
		t.Error("the registration was written for an owner being deleted")
	}
	if _, err := store.List(t.Context(), apitest.CallForTest(t, owner), owner, pilot.ListRequest{Limit: 10}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("list: %v, want ErrOwnerDeleting", err)
	}
	if exists, _, err := store.Marker(t.Context(), "uid-test-2"); err != nil || exists {
		t.Errorf("an owner with no marker: exists=%v err=%v", exists, err)
	}
}

func TestListReturnsOnlyTheOwnersRowsNewestFirstInsideTheWindow(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := pilotstore.New(b.Store, nil, clock.Fixed{T: now})
	owner := "uid-test-1"
	seed := func(uid, id string, created time.Time) {
		t.Helper()
		_, err := b.Raw.Doc("users/"+uid+"/memories/"+id).Set(t.Context(), map[string]any{
			"id": id, "uid": uid, "content": "likes " + id, "category": "interesting", "visibility": "private",
			"tags": []any{"a"}, "manually_added": true, "created_at": created, "updated_at": created,
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	seed(owner, "m-old", now.Add(-2*time.Hour))
	seed(owner, "m-new", now.Add(-time.Hour))
	seed("uid-test-2", "m-other", now)
	if _, err := store.List(t.Context(), apitest.CallForTest(t, owner), "different-owner", pilot.ListRequest{Limit: 1}); !errors.Is(err, docstore.ErrOwnerMismatch) {
		t.Fatalf("tenant mismatch: %v", err)
	}
	if _, err := store.List(t.Context(), apitest.CallForTest(t, owner), owner, pilot.ListRequest{Limit: 1, Offset: int(^uint(0) >> 1)}); !errors.Is(err, pilotstore.ErrOutsideFixture) {
		t.Fatalf("overflow: %v", err)
	}
	rows, err := store.List(t.Context(), apitest.CallForTest(t, owner), owner, pilot.ListRequest{Limit: 10})
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 2 || rows[0].ID != "m-new" || rows[1].ID != "m-old" || !rows[0].ManuallyAdded || len(rows[0].Tags) != 1 {
		t.Errorf("rows = %+v", rows)
	}
	page, err := store.List(t.Context(), apitest.CallForTest(t, owner), owner, pilot.ListRequest{Limit: 1, Offset: 1})
	if err != nil {
		t.Fatal(err)
	}
	if len(page) != 1 || page[0].ID != "m-old" {
		t.Errorf("offset 1 limit 1 = %+v", page)
	}
	if _, err := store.List(t.Context(), apitest.CallForTest(t, owner), owner, pilot.ListRequest{Limit: 500, Offset: 1}); !errors.Is(err, pilotstore.ErrOutsideFixture) {
		t.Errorf("a window past 500 rows: %v, want ErrOutsideFixture", err)
	}
}
