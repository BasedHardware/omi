package main

import (
	"bytes"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordingfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
)

func TestTwoDrainsDeleteOnlyCommittedFacts(t *testing.T) {
	ctx := t.Context()
	b := docstoretest.Open(t)
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	s := sessionstore.New(pool, h.Store)
	if err = s.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err = sessionprivacy.New(pool).Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	path := "users/owner/recording_facts/id"
	if _, err = b.Raw.Doc(path).Create(ctx, map[string]any{"state": "sealed", "conversation_id": "c", "engine": "python", "expires_at": time.Now().Add(time.Hour)}); err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	for range 2 {
		wg.Go(func() {
			d := recordingfacts.Drain{Clock: clock.System{}, Docs: b.Store, Queue: h.Store, Store: s}
			if e := d.Pass(ctx); e != nil {
				t.Error(e)
			}
		})
	}
	wg.Wait()
	var n int
	if err = pool.QueryRow(ctx, "SELECT count(*) FROM recording_facts_applied JOIN recordings USING(uid) WHERE state='sealed'").Scan(&n); err != nil || n != 1 || b.Exists(t, path) {
		t.Fatalf("deliveries=%d err=%v", n, err)
	}
}

func TestReplayOnlyPrintsClosedValues(t *testing.T) {
	var output bytes.Buffer
	lookup := func(string) (string, bool) { return "", false }
	r := rules.Row{State: rules.Open, Owner: "private-owner", Span: "private-span"}
	if err := compareHome(r, map[string]any{"title": "private-title"}, lookup, &output); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(output.String(), "private") || !strings.Contains(output.String(), `"state":"open"`) {
		t.Fatal("unexpected replay fields")
	}
}
