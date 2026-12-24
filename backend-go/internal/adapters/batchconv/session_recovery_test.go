package batchconv

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestLostMatchRequiresCompleteDeletionPage(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	markers := user.Collection("deleted_conversations")
	writer := testSessionWriter(t, db, map[string]int{})
	a := queuetest.Admitting(t, testSessionOwner)
	row := session.Session{UID: testSessionOwner, ID: "upload", Kind: session.ExternalUpload,
		CaptureStart: 100, CaptureEnd: 101, Revision: 1, DeviceUnsavedSince: partTime(150)}
	later := map[string]any{"created_at": partTime(4000), "deleted_at": partTime(4100)}
	checkWaiting := func() {
		t.Helper()
		if _, err := writer.Initialize(ctx, a, row); !errors.Is(err, session.ErrMissingBinding) || !errors.Is(err, session.ErrInitializeRefused) {
			t.Fatalf("incomplete evidence: %v", err)
		}
	}
	extra := markers.NewDoc()
	if _, err := extra.Set(ctx, map[string]any{"created_at": partTime(120), "started_at": partTime(110)}); err != nil {
		t.Fatal(err)
	}
	checkWaiting()
	if _, err := extra.Set(ctx, later); err != nil {
		t.Fatal(err)
	}
	for i := range 64 {
		if _, err := markers.Doc(strconv.Itoa(i)).Set(ctx, later); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := extra.Delete(ctx); err != nil {
		t.Fatal(err)
	}
	// "9" sorts last in document order, beyond two full IN groups.
	donor := user.Collection("conversations").Doc("donor")
	if _, err := donor.Set(ctx, map[string]any{mergedInto: "9", "deleted": true}); err != nil {
		t.Fatal(err)
	}
	checkWaiting()
	if _, err := donor.Set(ctx, map[string]any{mergedInto: "unrelated", "deleted": true}); err != nil {
		t.Fatal(err)
	}
	if _, err := writer.Initialize(ctx, a, row); err != nil {
		t.Fatalf("complete page: %v", err)
	}
}

func TestLostMatchPages(t *testing.T) {
	safe := map[string]any{"created_at": partTime(4000), "started_at": partTime(3999), "deleted_at": partTime(4100)}
	for _, tc := range []struct {
		name                 string
		count                int
		last                 map[string]any
		donor, cancel, allow bool
	}{
		{name: "safe", count: 800, last: safe, allow: true},
		{name: "last refusal", count: 800, last: map[string]any{"deleted_at": partTime(200), "created_at": partTime(100), "started_at": partTime(99)}},
		{name: "undated", count: lostMatchPage + 1, last: map[string]any{"created_at": partTime(4000), "started_at": partTime(3999)}},
		{name: "read error", count: lostMatchPage + 1, last: safe, cancel: true},
		{name: "at cap", count: lostMatchLimit, last: safe, allow: true},
		{name: "overflow", count: lostMatchLimit + 1, last: safe},
		{name: "legacy donor", count: lostMatchPage + 1, last: map[string]any{"created_at": partTime(4000), "deleted_at": partTime(4100)}, donor: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db := docstoretest.Open(t)
			ctx := t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			markers := user.Collection("deleted_conversations")
			bulk := db.Raw.BulkWriter(ctx)
			for i := range tc.count - 1 {
				if _, err := bulk.Set(markers.Doc(fmt.Sprintf("%04d", i)), safe); err != nil {
					t.Fatal(err)
				}
			}
			bulk.End()
			if _, err := markers.Doc("last").Set(ctx, tc.last); err != nil {
				t.Fatal(err)
			}
			conversations := user.Collection("conversations")
			if tc.donor {
				if _, err := conversations.Doc("donor").Set(ctx, map[string]any{mergedInto: "last", "deleted": true}); err != nil {
					t.Fatal(err)
				}
			}
			writer := testSessionWriter(t, db, map[string]int{})
			work, cancel := context.WithTimeout(ctx, 4*time.Second)
			defer cancel()
			if tc.cancel {
				// Cancel after the first page so the next transaction query fails.
				writer.Count = func(_, op string, n int) {
					if op == "read" && n == lostMatchPage {
						cancel()
					}
				}
			}
			row := session.Session{UID: testSessionOwner, ID: "upload", Kind: session.ExternalUpload, CaptureStart: 100, CaptureEnd: 101, Revision: 1, DeviceUnsavedSince: partTime(150)}
			_, err := writer.Initialize(work, queuetest.Admitting(t, testSessionOwner), row)
			_, readErr := conversations.Doc(row.ID).Get(ctx)
			if tc.allow {
				if err != nil || readErr != nil {
					t.Fatalf("missing placeholder: initialize=%v read=%v", err, readErr)
				}
				return
			}
			waiting := errors.Is(err, session.ErrMissingBinding) && errors.Is(err, session.ErrInitializeRefused)
			if err == nil || waiting == tc.cancel || status.Code(readErr) != codes.NotFound {
				t.Fatalf("expected no placeholder: initialize=%v read=%v", err, status.Code(readErr))
			}
		})
	}
}
