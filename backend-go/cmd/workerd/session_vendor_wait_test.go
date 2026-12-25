package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// holdConnections takes every connection the session store may use and gives them back together,
// d after the last one was taken.
func (f *handoverFixture) holdConnections(d time.Duration) (wait func()) {
	f.t.Helper()
	taken := make([]*pgxpool.Conn, f.pool.Config().MaxConns)
	for i := range taken {
		conn, err := f.pool.Acquire(f.t.Context())
		if err != nil {
			f.t.Fatal(err)
		}
		taken[i] = conn
	}
	time.AfterFunc(d, func() {
		for _, conn := range taken {
			conn.Release()
		}
	})
	return func() {
		for f.pool.Stat().AcquiredConns() > 0 {
			time.Sleep(10 * time.Millisecond)
		}
	}
}

// A piece's check waits out a short stall of the worker's connections. A phone's
// receipt does not.
func TestPieceCheckWaitsOutAShortStall(t *testing.T) {
	for _, tc := range []struct {
		name     string
		held     time.Duration
		receipt  bool
		answered bool
	}{
		{"piece, free", 0, false, true},
		{"piece, short stall", 500 * time.Millisecond, false, true},
		{"piece, long stall", 5 * time.Second, false, false},
		{"receipt, short stall", 900 * time.Millisecond, true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			f.gpu.store.ObserveDeletionSteps = newDeletionTimes(reg)
			f.admitVendor(session.Modulate)
			f.exec("UPDATE sessions SET conversation_id='bound'")
			if _, err := f.db.Raw.Doc("users/owner/conversations/bound").Set(t.Context(), map[string]any{"deleted": false}); err != nil {
				t.Fatal(err)
			}
			f.tenant(func(a queue.Admitting) error {
				wait := func() {}
				if tc.held > 0 {
					wait = f.holdConnections(tc.held)
				}
				defer wait()
				began := time.Now()
				var err error
				if tc.receipt {
					err = f.gpu.store.CheckVendorDeletion(t.Context(), a, "", handoverKey().UploadID())
				} else {
					err = f.gpu.store.CheckVendorSend(t.Context(), a, handoverKey(), sessionstore.BeforeGrant)
				}
				took := time.Since(began)
				if tc.answered != (err == nil) || !tc.answered && !errors.Is(err, context.DeadlineExceeded) {
					t.Errorf("answer %v", err)
				}
				// An answer came inside the limit by itself. A refusal must not wait for the connections.
				if !tc.answered && took > 4*time.Second {
					t.Errorf("took %v", took)
				}
				return nil
			})
			want := map[string]uint64{"connection/done": 1, "query/done": 1, "documents/done": 1}
			if tc.receipt {
				want = map[string]uint64{}
			} else if !tc.answered {
				want = map[string]uint64{"connection/timeout": 1}
			}
			got := deletionSteps(t, reg)
			if len(got) != len(want) {
				t.Fatalf("steps %v, want %v", got, want)
			}
			for step, n := range want {
				if got[step] != n {
					t.Fatalf("steps %v, want %v", got, want)
				}
			}
		})
	}
}

// Whatever else holds the session store's connections, a check has its own.
func TestDeletionChecksDoNotWaitForOtherWork(t *testing.T) {
	f := newHandoverFixture(t)
	// Opening the stores wants Google credentials. Nothing here calls Google.
	credentials := filepath.Join(t.TempDir(), "credentials.json")
	if err := os.WriteFile(credentials, []byte(`{"type":"authorized_user","client_id":"test","client_secret":"test","refresh_token":"test"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("GOOGLE_APPLICATION_CREDENTIALS", credentials)
	// The connections come from the stores workerd opens, so a pool nobody hands over shows here.
	cfg := config{databaseURL: f.pool.Config().ConnString(), firestoreProject: strings.Split(f.db.Raw.Doc("users/owner").Path, "/")[1]}
	opened, _, _, closeStores, err := openSessionStores(t.Context(), t.Context(), cfg, f.gpu.queue,
		newSessionFirestoreAccounting(prometheus.NewRegistry()), slog.Default())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(closeStores)
	f.gpu.store.Checks = opened.Checks
	f.admitVendor(session.Modulate)
	f.exec("UPDATE sessions SET conversation_id='bound'")
	if _, err := f.db.Raw.Doc("users/owner/conversations/bound").Set(t.Context(), map[string]any{"deleted": false}); err != nil {
		t.Fatal(err)
	}
	f.tenant(func(a queue.Admitting) error {
		defer f.holdConnections(1500 * time.Millisecond)()
		began := time.Now()
		for _, err := range []error{
			f.gpu.store.CheckVendorSend(t.Context(), a, handoverKey(), sessionstore.BeforeGrant),
			f.gpu.store.CheckVendorDeletion(t.Context(), a, "", handoverKey().UploadID()),
		} {
			if err != nil {
				t.Error(err)
			}
		}
		if took := time.Since(began); took > 700*time.Millisecond {
			t.Errorf("took %v", took)
		}
		return nil
	})
	if n := opened.Checks.Config().MaxConns; n != 2 {
		t.Errorf("%d connections", n)
	}
}

func deletionSteps(t *testing.T, reg *prometheus.Registry) map[string]uint64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]uint64{}
	for _, family := range families {
		for _, metric := range family.GetMetric() {
			labels := map[string]string{}
			for _, label := range metric.GetLabel() {
				labels[label.GetName()] = label.GetValue()
			}
			out[labels["step"]+"/"+labels["outcome"]] = metric.GetHistogram().GetSampleCount()
		}
	}
	return out
}
