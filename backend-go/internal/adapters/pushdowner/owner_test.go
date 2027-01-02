package pushdowner

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// These tests run against the Firestore emulator (scripts/with-firestore.sh).

var testNow = time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)

func bench(t *testing.T) (docstoretest.Bench, Store) {
	t.Helper()
	b := docstoretest.Open(t)
	return b, Store{Docs: b.Store, Clock: clock.Fixed{T: testNow}}
}

func put(t *testing.T, b docstoretest.Bench, path string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(context.Background(), fields); err != nil {
		t.Fatal(err)
	}
}

func TestOwnerSettingsMatchPythonDefaults(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	put(t, b, "users/off", map[string]any{"private_cloud_sync_enabled": false})
	put(t, b, "users/standard", map[string]any{"data_protection_level": "standard"})
	put(t, b, "users/nulled", map[string]any{"private_cloud_sync_enabled": nil, "data_protection_level": nil})
	put(t, b, "users/explicit", map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "enhanced"})
	put(t, b, "users/e2ee", map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "e2ee"})
	put(t, b, "users/empty", map[string]any{})
	for uid, want := range map[string]Owner{
		"absent":   {PrivateCloudSync: true, Encrypted: true},
		"empty":    {PrivateCloudSync: true, Encrypted: true},
		"off":      {PrivateCloudSync: false, Encrypted: true},
		"standard": {PrivateCloudSync: true, Encrypted: false},
		"nulled":   {PrivateCloudSync: false, Encrypted: false},
		"explicit": {PrivateCloudSync: true, Encrypted: true},
		"e2ee":     {PrivateCloudSync: true, Encrypted: true},
	} {
		got, err := s.Owner(t.Context(), uid)
		if err != nil || got != want {
			t.Errorf("%s: Owner() = %+v, %v; want %+v", uid, got, err, want)
		}
	}
}

func TestOwnerAndWritesFailClosedForADeletingAccount(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	put(t, b, "users/gone", map[string]any{"private_cloud_sync_enabled": true})
	b.Mark(t, "gone", map[string]any{"wipe_status": "pending"})
	b.Mark(t, "restored", map[string]any{"wipe_status": "cancelled"})
	if _, err := s.Owner(t.Context(), "gone"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("Owner() for a deleting account = %v, want ErrOwnerDeleting", err)
	}
	if err := s.CheckWrite(t.Context(), "gone", "c1"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("CheckWrite() for a deleting account = %v, want ErrOwnerDeleting", err)
	}
	if _, err := s.CheckCommitted(t.Context(), "gone", ""); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("CheckCommitted() for a deleting account = %v, want ErrOwnerDeleting", err)
	}
	if err := s.CheckWrite(t.Context(), "restored", "c1"); err != nil {
		t.Fatalf("a cancelled deletion restores writes, got %v", err)
	}
	cancelled, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := s.Owner(cancelled, "restored"); err == nil {
		t.Fatal("an unreadable authority must be an error, never allowed")
	}
}

func TestCheckWriteRefusesATombstonedConversationBeforeAndAfterTheWrite(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	put(t, b, "users/u1/deleted_conversations/c1", map[string]any{"deleted": true})
	if err := s.CheckWrite(t.Context(), "u1", "c1"); !errors.Is(err, ErrConversationDeleted) {
		t.Fatalf("CheckWrite() = %v, want ErrConversationDeleted", err)
	}
	if err := s.WithWriteFence(t.Context(), "u1", "c1", func(*docstore.Tx) error {
		t.Fatal("route write reached a tombstoned conversation")
		return nil
	}); !errors.Is(err, ErrConversationDeleted) {
		t.Fatalf("WithWriteFence() = %v, want ErrConversationDeleted", err)
	}
	if deleted, err := s.CheckCommitted(t.Context(), "u1", "c1"); !deleted || err != nil {
		t.Fatalf("CheckCommitted() = %v, %v; want a tombstone", deleted, err)
	}
	if deleted, err := s.CheckCommitted(t.Context(), "u1", "c2"); deleted || err != nil {
		t.Fatalf("CheckCommitted() for a live conversation = %v, %v", deleted, err)
	}
	if err := s.CheckWrite(t.Context(), "u1", "c2"); err != nil {
		t.Fatalf("another conversation is writable, got %v", err)
	}
	if err := s.CheckWrite(t.Context(), "u1", ""); err != nil {
		t.Fatalf("an unlinked window has no tombstone to check, got %v", err)
	}
}

func gate(state, kind string, started time.Time, extra map[string]any) map[string]any {
	fields := map[string]any{
		"schema_version": gateSchema, "state": state, "uid": "u", "kind": kind, "token": "t",
		"started_at": started,
	}
	maps.Copy(fields, extra)
	return fields
}

func TestCheckWriteHonoursTheLegalHoldGateLikePython(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	fresh := testNow.Add(-time.Minute)
	stale := testNow.Add(-7 * time.Hour)
	for uid, tc := range map[string]struct {
		gate map[string]any
		want error
	}{
		"running":          {gate("running", "account_erase", fresh, nil), ErrDestructiveOperation},
		"running stale":    {gate("running", "account_erase", stale, nil), nil},
		"remote in flight": {gate("running", "account_erase", stale, map[string]any{"remote_inflight": true}), ErrDestructiveOperation},
		"expired":          {gate("running", "account_erase", fresh, map[string]any{"expires_at": testNow.Add(-time.Second)}), nil},
		"not expired":      {gate("running", "account_erase", fresh, map[string]any{"expires_at": testNow.Add(time.Hour)}), ErrDestructiveOperation},
		"obsolete kind":    {gate("running", obsoleteGateKind, fresh, nil), nil},
		"completed":        {gate("completed", "account_erase", fresh, nil), nil},
		"bad schema":       {gate("running", "account_erase", fresh, map[string]any{"schema_version": "v0"}), ErrAuthority},
		"bad state":        {gate("paused", "account_erase", fresh, nil), ErrAuthority},
		"blank token":      {gate("completed", "account_erase", fresh, map[string]any{"token": " "}), ErrAuthority},
		"bad started":      {gate("completed", "account_erase", fresh, map[string]any{"started_at": "yesterday"}), ErrAuthority},
		"bad expiry":       {gate("completed", "account_erase", fresh, map[string]any{"expires_at": 5}), ErrAuthority},
	} {
		put(t, b, gateCollection+"/"+uid, tc.gate)
		err := s.CheckWrite(t.Context(), uid, "c1")
		if (tc.want == nil && err != nil) || (tc.want != nil && !errors.Is(err, tc.want)) {
			t.Errorf("%s: CheckWrite() = %v, want %v", uid, err, tc.want)
		}
	}
}

func TestCheckCommittedRefusesInFlightLegalHoldGate(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	uid := "inflight-gate"
	if err := s.CheckWrite(t.Context(), uid, "c1"); err != nil {
		t.Fatalf("pre-write CheckWrite() = %v, want nil", err)
	}
	deleted, err := s.CheckCommitted(t.Context(), uid, "c1")
	if err != nil || deleted {
		t.Fatalf("clear CheckCommitted() = (%v, %v), want (false, nil)", deleted, err)
	}
	// A legal-hold deletion gate starts while the upload is in flight, with the
	// account deletion marker and conversation tombstone still absent.
	put(t, b, gateCollection+"/"+uid, gate("running", "account_erase", testNow.Add(-time.Minute), nil))
	deleted, err = s.CheckCommitted(t.Context(), uid, "c1")
	if err != nil || !deleted {
		t.Fatalf("in-flight gate CheckCommitted() = (%v, %v), want (true, nil)", deleted, err)
	}
}

func TestFencedOwnerMatchesPythonSocketSettings(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../cmd/pushd/testdata/settings.json")
	if err != nil {
		t.Fatal(err)
	}
	var rows []struct {
		Doc    map[string]any `json:"doc"`
		Result []any          `json:"result"`
	}
	if err = json.Unmarshal(data, &rows); err != nil {
		t.Fatal(err)
	}
	b, s := bench(t)
	for i, row := range rows {
		if row.Result == nil {
			continue
		}
		uid := strconv.Itoa(i)
		if row.Doc != nil {
			put(t, b, "users/"+uid, row.Doc)
		}
		got, readErr := s.Owner(t.Context(), uid)
		if readErr != nil || got.PrivateCloudSync != row.Result[2] {
			t.Errorf("case %d: got %v (%v), Python %v", i, got.PrivateCloudSync, readErr, row.Result[2])
		}
	}
}
