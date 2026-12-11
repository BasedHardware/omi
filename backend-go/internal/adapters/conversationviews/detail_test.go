// Verify snapshot custody and supported storage shapes on the Firestore emulator.
package conversationviews

import (
	"context"
	_ "embed"
	"encoding/base64"
	"errors"
	"maps"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const ownerID = "uid-test-owner"

// This compressed payload is copied unchanged from the Python writer's standard_zlib
// case in internal/adapters/conversations/testdata/python_wire.json.
//
//go:embed testdata/standard_zlib.txt
var pythonZlib string

func seedDetail(t *testing.T, b docstoretest.Bench, id string, fields map[string]any) {
	t.Helper()
	row := map[string]any{
		"id": id, "created_at": time.Date(2026, time.January, 2, 3, 4, 5, 0, time.UTC),
		"structured": map[string]any{"title": "Synthetic note"},
	}
	maps.Copy(row, fields)
	if _, err := b.Raw.Doc("users/"+ownerID+"/conversations/"+id).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func TestReadDetailDeniesTombstonesAndOtherTenants(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	seedDetail(t, b, "note", nil)
	owner := apitest.CallForTest(t, ownerID)
	other := apitest.CallForTest(t, "uid-test-other")
	if _, err := store.ReadDetail(t.Context(), other, "note", true); !errors.Is(err, ErrMissing) {
		t.Fatalf("other tenant: got %v, want ErrMissing", err)
	}
	if _, err := store.ReadDetail(t.Context(), owner, "note", true); err != nil {
		t.Fatalf("owner's read before tombstone: %v", err)
	}
	if _, err := b.Raw.Doc("users/"+ownerID+"/deleted_conversations/note").Set(t.Context(), map[string]any{"reason": "fixture"}); err != nil {
		t.Fatal(err)
	}
	if _, err := store.ReadDetail(t.Context(), owner, "note", true); !errors.Is(err, ErrMissing) {
		t.Fatalf("tombstoned row: got %v, want ErrMissing", err)
	}
	b.Mark(t, ownerID, map[string]any{"wipe_status": "pending"})
	if _, err := store.ReadDetail(t.Context(), owner, "note", true); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deleting owner: got %v, want ErrOwnerDeleting", err)
	}
}

func TestReadDetailDecodesStoredStandardTranscripts(t *testing.T) {
	t.Parallel()
	zlib, err := base64.StdEncoding.DecodeString(strings.TrimSpace(pythonZlib))
	if err != nil {
		t.Fatal(err)
	}
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "old", nil)
	seedDetail(t, b, "inline", map[string]any{
		"data_protection_level": "standard", "user_title": "Override",
		"transcript_segments": []map[string]any{{"id": "s1", "text": "Synthetic", "start": 0, "end": 1, "is_user": true}},
	})
	seedDetail(t, b, "zlib", map[string]any{
		"data_protection_level": "standard", "transcript_segments": zlib, "transcript_segments_compressed": true,
	})
	for _, tc := range []struct {
		id, title, text string
		count           int
	}{
		{id: "old", title: "Synthetic note"},
		{id: "inline", title: "Override", text: "Synthetic", count: 1},
		{id: "zlib", title: "Synthetic note", text: "A synthetic café note.", count: 2},
	} {
		got, err := store.ReadDetail(t.Context(), call, tc.id, true)
		if err != nil {
			t.Fatalf("%s: %v", tc.id, err)
		}
		if got.ID != tc.id || got.Title != tc.title || got.Source != "omi" || got.Status != "completed" ||
			got.UpdatedAt.IsZero() || got.Segments == nil || len(got.Segments) != tc.count {
			t.Fatalf("%s: unexpected detail %+v", tc.id, got)
		}
		if tc.count > 0 && got.Segments[0].Text != tc.text {
			t.Fatalf("%s: first segment = %+v", tc.id, got.Segments[0])
		}
	}
}

func TestReadDetailRejectsUnsupportedStorage(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "enhanced", map[string]any{"data_protection_level": "enhanced"})
	seedDetail(t, b, "reference", map[string]any{"transcript_segments": map[string]any{"kind": "fixture"}})
	seedDetail(t, b, "locked", map[string]any{"is_locked": true})
	seedDetail(t, b, "processing", map[string]any{"status": "processing", "record_lane_owner": "batch_live_v1"})
	for id, want := range map[string]error{
		"enhanced": crypt.ErrUnreadable, "reference": crypt.ErrUnreadable,
		"locked": ErrLocked, "processing": ErrUnsupported,
	} {
		got, err := store.ReadDetail(t.Context(), call, id, true)
		if !errors.Is(err, want) || got.ID != "" || got.Segments != nil {
			t.Errorf("%s: detail = %+v, error = %v, want empty detail and %v", id, got, err, want)
		}
	}
}

func TestReadDetailProjectsLegacyPendingRows(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)

	for _, status := range []string{"processing", "in_progress"} {
		seedDetail(t, b, status, map[string]any{"status": status})
		got, err := store.ReadDetail(t.Context(), call, status, true)
		if err != nil || got.Status != status || got.Title != "Synthetic note" || got.Segments == nil || len(got.Segments) != 0 {
			t.Errorf("%s: detail = %+v, error = %v", status, got, err)
		}
	}
}

func TestMissingDetailSkipsTombstoneRead(t *testing.T) {
	b := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(b.Raw.Doc("users/"+ownerID).Path, "/")[1]
	reads := 0
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads += n }, Write: func(_, _, _ string) {},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	_, err = New(docs, crypt.New("")).ReadDetail(t.Context(), apitest.CallForTest(t, ownerID), "absent", false)
	if !errors.Is(err, ErrMissing) || reads != 2 {
		t.Fatalf("missing reads=%d err=%v", reads, err)
	}
}
