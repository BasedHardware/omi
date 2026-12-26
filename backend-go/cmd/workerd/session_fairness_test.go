package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

func TestPublishPassSkipsParkedPrefixAndSweepsExpired(t *testing.T) {
	b := openRecordBench(t, true)
	ctx := t.Context()
	// Empty, drained sessions publish by retiring their placeholder in Postgres.
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			SELECT 'owner',i::text,1,2,now()+i*interval '1 second' FROM generate_series(1,33) i;
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	now := time.Now()
	for i := 1; i <= 32; i++ {
		s.records.park(sessionprivacy.PublicationCandidate{UID: "owner", ID: strconv.Itoa(i)}, now)
	}
	stale := sessionprivacy.PublicationTarget{UID: "owner", ID: "gone"}
	s.records.park(sessionprivacy.PublicationCandidate{PublicationTarget: stale}, now.Add(-2*publicationForget))
	if err := s.publish(ctx); err != nil {
		t.Fatal(err)
	}
	if b.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND session_id='33'") != 1 ||
		b.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL") != 1 {
		t.Error("only the eligible session behind 32 parked rows should have been published")
	}
	if _, found := s.records.parked[stale]; found || len(s.records.parked) != 32 {
		t.Error("pass did not sweep exactly the expired entry")
	}
}

func TestSessionStatusBoundsBlockedRead(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	tx, err := b.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := tx.Rollback(t.Context()); err != nil {
			t.Error(err)
		}
	}()
	if _, err := tx.Exec(ctx, "LOCK TABLE session_chunks IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(ctx, http.MethodGet, sessionStatusPath, nil)
	req.SetPathValue("handle", "bp_go_"+strings.Repeat("a", 64))
	w := httptest.NewRecorder()
	b.edge.status(w, req, "owner")
	if w.Code != http.StatusServiceUnavailable || ctx.Err() != nil {
		t.Fatalf("status = %d, parent = %v, want 503 before parent deadline", w.Code, ctx.Err())
	}
}
