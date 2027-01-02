package docstore_test

import (
	"context"
	"errors"
	"os"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestReadTenantRootProjectsOnlyOneRead(t *testing.T) {
	b := open(t)
	doc := b.Raw.Doc("users/owner")
	if _, err := doc.Set(t.Context(), map[string]any{"byok": "enrolled", "profile": "excluded"}); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, "owner", map[string]any{"wipe_status": "wiping"})
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	// Bypass the SDK emulator shortcut so it keeps the accounting interceptors.
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	var reads atomic.Int64
	store, err := docstore.Open(t.Context(), docstore.Config{Project: strings.Split(doc.Path, "/")[1], Emulator: host}, docstore.Accounting{
		Enabled: func(_ context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads.Add(int64(count)) },
		Write:   func(_, _, _ string) {},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := store.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	var got struct {
		BYOK    string `firestore:"byok"`
		Profile string `firestore:"profile"`
	}
	found, err := store.ReadTenantRoot(t.Context(), &alive{tenant: "owner"}, []string{"byok"}, &got)
	if err != nil || !found || got.BYOK != "enrolled" || got.Profile != "" || reads.Load() != 1 {
		t.Fatalf("masked read: found=%v row=%+v reads=%d err=%v", found, got, reads.Load(), err)
	}
	found, err = store.ReadTenantRoot(t.Context(), &alive{tenant: "absent"}, []string{"byok"}, &got)
	if err != nil || found || reads.Load() != 2 {
		t.Fatalf("absent document: found=%v reads=%d err=%v", found, reads.Load(), err)
	}
	for _, tenant := range []string{"", "owner/extra"} {
		_, err := store.ReadTenantRoot(t.Context(), &alive{tenant: tenant}, []string{"byok"}, &got)
		if !errors.Is(err, docstore.ErrPath) {
			t.Fatalf("malformed tenant: %v", err)
		}
	}
	if _, err := store.ReadTenantRoot(t.Context(), &alive{tenant: "owner"}, nil, &got); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("empty projection: %v", err)
	}
	ended := &alive{tenant: "owner"}
	ended.ended.Store(true)
	if _, err := store.ReadTenantRoot(t.Context(), ended, []string{"byok"}, &got); !errors.Is(err, errEnded) || reads.Load() != 2 {
		t.Fatalf("ended guard: reads=%d err=%v", reads.Load(), err)
	}
}

func TestScanTenantChildrenUnfencedPagesProjectedRowsWithoutTheMarker(t *testing.T) {
	b := open(t)
	for _, id := range []string{"asana", "todoist", "trello"} {
		if _, err := b.Raw.Doc("users/owner/task_integrations/"+id).Set(t.Context(), map[string]any{"connected": true, "access_token": "secret"}); err != nil {
			t.Fatal(err)
		}
	}
	b.Mark(t, "owner", map[string]any{"wipe_status": "wiping"})
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	var reads atomic.Int64
	store, err := docstore.Open(t.Context(), docstore.Config{Project: strings.Split(b.Raw.Doc("users/owner").Path, "/")[1], Emulator: host}, docstore.Accounting{
		Enabled: func(_ context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads.Add(int64(count)) },
		Write:   func(_, _, _ string) {},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := store.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	live := &alive{tenant: "owner"}
	scan := docstore.GroupScan{Collection: "task_integrations", Fields: []string{"connected"}, Limit: 2}
	first, err := store.ScanTenantChildrenUnfenced(t.Context(), live, scan)
	if err != nil || len(first) != 2 || first[0].Path != "users/owner/task_integrations/asana" || first[0].Fields["access_token"] != nil || reads.Load() != 2 {
		t.Fatalf("first page: %+v reads=%d err=%v", first, reads.Load(), err)
	}
	scan.AfterPath = first[1].Path
	rest, err := store.ScanTenantChildrenUnfenced(t.Context(), live, scan)
	if err != nil || len(rest) != 1 || rest[0].Path != "users/owner/task_integrations/trello" || reads.Load() != 3 {
		t.Fatalf("second page: %+v reads=%d err=%v", rest, reads.Load(), err)
	}
	empty, err := store.ScanTenantChildrenUnfenced(t.Context(), &alive{tenant: "absent"}, docstore.GroupScan{Collection: "task_integrations", Fields: []string{"connected"}, Limit: 2})
	if err != nil || len(empty) != 0 || reads.Load() != 4 {
		t.Fatalf("empty scan bills one read: %+v reads=%d err=%v", empty, reads.Load(), err)
	}
	for _, bad := range []docstore.GroupScan{
		{Collection: "task_integrations", Limit: 2},
		{Collection: "a/b", Fields: []string{"connected"}, Limit: 2},
		{Collection: "task_integrations", Fields: []string{"connected"}, Limit: 501},
		{Collection: "task_integrations", Fields: []string{"connected"}, Limit: 2, DocumentIDDescending: true},
		{Collection: "task_integrations", Fields: []string{"connected"}, Limit: 2, AfterPath: "users/other/task_integrations/asana"},
		{Collection: "task_integrations", Fields: []string{"connected"}, Limit: 2, Filters: []docstore.Filter{{Field: "connected", Operator: "==", Value: true}}},
	} {
		if _, err := store.ScanTenantChildrenUnfenced(t.Context(), live, bad); !errors.Is(err, docstore.ErrPath) {
			t.Fatalf("%+v: %v", bad, err)
		}
	}
	for _, tenant := range []string{"", "owner/extra"} {
		if _, err := store.ScanTenantChildrenUnfenced(t.Context(), &alive{tenant: tenant}, scan); !errors.Is(err, docstore.ErrPath) {
			t.Fatalf("malformed tenant %q: %v", tenant, err)
		}
	}
	ended := &alive{tenant: "owner"}
	ended.ended.Store(true)
	if _, err := store.ScanTenantChildrenUnfenced(t.Context(), ended, scan); !errors.Is(err, errEnded) || reads.Load() != 4 {
		t.Fatalf("ended guard: reads=%d err=%v", reads.Load(), err)
	}
}
