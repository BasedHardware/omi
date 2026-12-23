package batchconv

import (
	"errors"
	"strconv"
	"testing"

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
	for i := range lostMatchLimit {
		if _, err := markers.Doc(strconv.Itoa(i)).Set(ctx, later); err != nil {
			t.Fatal(err)
		}
	}
	checkWaiting()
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
