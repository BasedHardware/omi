package sessionstore

import (
	"crypto/sha256"
	"errors"
	"os"
	"sync"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func testStore(t *testing.T) (*Store, *queue.Store) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy())
	pool, poolErr := pgxpool.New(t.Context(), h.URL)
	if poolErr != nil {
		t.Fatal(poolErr)
	}
	t.Cleanup(pool.Close)
	s := New(pool, h.Store)
	if err := s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := s.Ready(t.Context()); err != nil {
		t.Fatal(err)
	}
	privacySchema, err := os.ReadFile("../sessionprivacy/migrations/002_privacy.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(t.Context(), string(privacySchema)); err != nil {
		t.Fatal(err)
	}
	return s, h.Store
}

func TestAdmitIdempotentAndOwnerScoped(t *testing.T) {
	s, q := testStore(t)
	in := session.Chunk{UID: "owner", Key: session.Key("owner", 100, sha256.Sum256([]byte("clip"))),
		CaptureStart: 100, CaptureEnd: 101, State: session.Pending, Route: session.GPU,
		Object: session.ObjectRef{URI: "gs://test/a", Generation: 1764313201234567}}
	var g sync.WaitGroup
	for range 4 {
		g.Go(func() {
			err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				row, _, err := s.Admit(t.Context(), sc.Admitting(), in)
				if err == nil && (row.Key != in.Key || row.SessionID == "" || row.Object != in.Object) {
					t.Errorf("unexpected row: %+v", row)
				}
				return err
			})
			if err != nil {
				t.Error(err)
			}
		})
	}
	g.Wait()
	err := q.Tenant(t.Context(), "other", func(sc *queue.Scope) error {
		if _, err := s.Lookup(t.Context(), sc.Admitting(), in.Key); !errors.Is(err, session.ErrAbsent) {
			t.Errorf("foreign lookup: %v", err)
		}
		if _, _, err := s.Admit(t.Context(), sc.Admitting(), in); !errors.Is(err, session.ErrInvalid) {
			t.Errorf("foreign admission: %v", err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	var chunks, sessions int
	err = s.pool.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM session_chunks),(SELECT count(*) FROM sessions)").Scan(&chunks, &sessions)
	if err != nil || chunks != 1 || sessions != 1 {
		t.Fatalf("rows: %d %d %v", chunks, sessions, err)
	}
}

func TestSilentIntakeRecordsWithoutCreatingSession(t *testing.T) {
	s, q := testStore(t)
	intake := session.Intake{Queue: q, Store: s}
	audio := session.Audio{Bytes: []byte("quiet"), CaptureStart: 100, Duration: 1, Silent: true}
	first, inserted, err := intake.Admit(t.Context(), "quiet-owner", audio)
	if err != nil || !inserted || first.State != session.Silent || first.SessionID != "" {
		t.Fatalf("first: %+v %t %v", first, inserted, err)
	}
	retry, inserted, err := intake.Admit(t.Context(), "quiet-owner", audio)
	if err != nil || inserted || retry.Key != first.Key || !retry.ReceivedAt.Equal(first.ReceivedAt) {
		t.Fatalf("retry: %+v %t %v", retry, inserted, err)
	}
}
