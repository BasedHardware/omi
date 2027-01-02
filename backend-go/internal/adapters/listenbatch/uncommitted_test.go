package listenbatch

import (
	"context"
	"errors"
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

// uncommitted runs create for one path and reports how many objects are left.
func uncommitted(t *testing.T) (m mobile, create func(deleted bool, answer, want error, objects int)) {
	t.Helper()
	m = newMobile(t)
	var gone bool
	var checkErr error
	m.svc.CheckCommitted = func(context.Context, string, string) (bool, error) { return gone, checkErr }
	a, ok := m.prepare(t).Sink.(*archive)
	if !ok {
		t.Fatal("missing archive")
	}
	return m, func(deleted bool, answer, want error, objects int) {
		t.Helper()
		gone, checkErr = deleted, answer
		if _, err := a.create(t.Context(), "private", "raw-live/pack", []byte("audio"), row{}, false); !errors.Is(err, want) {
			t.Fatalf("create() = %v, want %v", err, want)
		}
		m.bucket.mu.Lock()
		defer m.bucket.mu.Unlock()
		if m.bucket.creates != 1 || len(m.bucket.objects) != objects {
			t.Fatalf("creates=%d objects=%d, want 1 and %d", m.bucket.creates, len(m.bucket.objects), objects)
		}
	}
}

func TestRetryErasesUncommittedGeneration(t *testing.T) {
	unreadable := errors.New("authority cannot be read")
	for _, tc := range []struct {
		name         string
		deleted      bool
		answer, want error
	}{
		{"account", false, docstore.ErrOwnerDeleting, listen.ErrOwnerDeleting},
		{"conversation", true, nil, listen.ErrBatchFenced},
	} {
		t.Run(tc.name+"/check failed", func(t *testing.T) {
			_, create := uncommitted(t)
			create(false, unreadable, unreadable, 1)
			create(false, unreadable, unreadable, 1)
			create(tc.deleted, tc.answer, tc.want, 0)
		})
		t.Run(tc.name+"/delete failed", func(t *testing.T) {
			m, create := uncommitted(t)
			m.bucket.deleteStatus = http.StatusForbidden
			create(tc.deleted, tc.answer, errCustody, 1)
			m.bucket.deleteStatus = 0
			create(tc.deleted, tc.answer, tc.want, 0)
		})
		t.Run(tc.name+"/cleared by a later check", func(t *testing.T) {
			_, create := uncommitted(t)
			create(false, unreadable, unreadable, 1)
			create(false, nil, nil, 1)
			create(tc.deleted, tc.answer, tc.want, 1)
		})
	}
}

func TestPurgedGenerationCountsAsErased(t *testing.T) {
	m, create := uncommitted(t)
	m.bucket.deleteStatus = http.StatusNotFound
	create(false, docstore.ErrOwnerDeleting, listen.ErrOwnerDeleting, 1)
	create(true, nil, listen.ErrBatchFenced, 1)
}
