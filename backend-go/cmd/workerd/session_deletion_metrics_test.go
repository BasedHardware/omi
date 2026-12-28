package main

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func wantDeletionMetrics(t *testing.T, reg *prometheus.Registry, lines ...string) {
	t.Helper()
	body := scrape(t, metricsHandler(reg))
	for _, line := range lines {
		if !strings.Contains(body, "omi_session_"+line+"\n") {
			t.Errorf("missing %s in %s", line, body)
		}
	}
}

func TestVendorDeletionUploads(t *testing.T) {
	for _, test := range []string{"live", "reply_timeout", "resend"} {
		t.Run(test, func(t *testing.T) {
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			registerDeletionMetrics(reg, &f.gpu, &f.privacy)
			f.admitVendor(session.Modulate)
			var uploads atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				file, _, err := r.FormFile("upload_file")
				if err != nil {
					t.Error(err)
					return
				}
				body, err := io.ReadAll(file)
				if file.Close() != nil || err != nil || string(body) != "clip" {
					t.Error("incomplete audio")
				}
				uploads.Add(1)
				if _, err := io.WriteString(w, `{"duration_ms":1000,"utterances":[{"text":"heard","start_ms":0,"duration_ms":500,"speaker":1}]}`); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			vendor, err := speech.NewModulate(speech.Config{Origin: server.URL, ManagedKey: "synthetic", Docs: f.db.Store, EncryptionSecret: strings.Repeat("a", 32)})
			if err != nil {
				t.Fatal(err)
			}
			defer vendor.Close()
			read := f.gpu.store.ReadDeletion
			reads, blocked := 0, test == "resend"
			f.gpu.store.ReadDeletion = func(ctx context.Context, a docstore.Live, ids []docstore.DeletionBinding) (bool, error) {
				reads++
				if f.pool.Stat().AcquiredConns() != 0 {
					t.Error("held SQL connection during document read")
				}
				if reads == 2 && test == "reply_timeout" {
					<-ctx.Done()
					return false, ctx.Err()
				}
				if reads >= 2 && blocked {
					return false, docstore.ErrSpanOverlap
				}
				return read(ctx, a, ids)
			}
			run := func() {
				t.Helper()
				ctx := t.Context()
				held, err := f.gpu.claimVendor(ctx, session.Modulate)
				if err != nil || len(held) != 1 {
					t.Fatal("claim", err)
				}
				if err := f.gpu.executeVendor(ctx, ctx, ctx, held[0], vendor); err != nil {
					t.Fatal(err)
				}
			}
			run()
			wantUploads, wantReads := int32(1), 2
			switch test {
			case "reply_timeout":
				wantReads = 3
				wantDeletionMetrics(t, reg, "vendor_reply_rechecks_total 1", `vendor_deletion_over_budget_total{stage="after"} 1`,
					`deletion_phases_total{phase="sql",result="ok",stage="after"} 2`,
					`deletion_phases_total{phase="firestore",result="error",stage="after"} 1`,
					`vendor_deletion_checks_total{outcome="unavailable",stage="after"} 1`)
			case "resend":
				f.want(session.Pending, session.Modulate)
				f.exec("UPDATE session_chunks SET ready_at=now()")
				run() // Refused again, before the grant.
				f.wantPaidCalls(0)
				wantDeletionMetrics(t, reg, "vendor_paid_chunk_uploads_total 0")
				blocked = false
				f.exec("UPDATE session_chunks SET ready_at=now()")
				run()
				wantUploads, wantReads = 2, 5
			}
			row := f.want(session.Complete, session.Modulate)
			f.wantPaidCalls(1)
			if !strings.Contains(string(row.Result), "heard") || uploads.Load() != wantUploads || reads != wantReads {
				t.Fatalf("saved=%t uploads=%d reads=%d", row.Result != nil, uploads.Load(), reads)
			}
			wantDeletionMetrics(t, reg, `vendor_deletion_checks_total{outcome="allow",stage="after"} 1`,
				`deletion_phases_total{phase="firestore",result="ok",stage="after"} 1`)
			if test == "resend" {
				wantDeletionMetrics(t, reg, "vendor_reply_rechecks_total 0", "vendor_paid_chunk_uploads_total 1")
			} else {
				wantDeletionMetrics(t, reg, "vendor_paid_chunk_uploads_total 0")
			}
		})
	}
}

func TestDeletionLookupDeadlines(t *testing.T) {
	ctx := t.Context()
	_, _, db, q := openSessionHTTPTestStores(t)
	cfg := db.Config()
	cfg.MaxConns = 1
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	gpu := sessionGPU{queue: q, store: sessionstore.New(pool, q)}
	privacy := sessionprivacy.New(pool)
	reg := prometheus.NewRegistry()
	check := func(parent context.Context, stage sessionstore.VendorStage) {
		t.Helper()
		checkErr := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			return gpu.store.CheckVendorSend(parent, sc.Admitting(), handoverKey(), stage)
		})
		if !errors.Is(checkErr, session.ErrPrivacyPending) || !errors.Is(checkErr, context.DeadlineExceeded) {
			t.Fatalf("unexpected refusal: %v", checkErr)
		}
	}
	conn, err := pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	expired, stop := context.WithTimeout(ctx, 0)
	defer stop()
	check(expired, sessionstore.AfterReply) // No observer.
	registerDeletionMetrics(reg, &gpu, &privacy)
	short, cancel := context.WithTimeout(ctx, 20*time.Millisecond)
	defer cancel()
	check(short, sessionstore.AfterReply)
	check(ctx, sessionstore.AfterReply)
	if _, err = privacy.PublicationRefused(short, "owner", "session"); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal(err)
	}
	wantDeletionMetrics(t, reg, `deletion_phases_total{phase="acquire",result="error",stage="after"} 2`,
		`vendor_deletion_over_budget_total{stage="after"} 1`)
	conn.Release()
	tx, err := db.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := tx.Rollback(ctx); err != nil {
			t.Error(err)
		}
	}()
	if _, err := tx.Exec(ctx, "LOCK session_chunks IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	check(ctx, sessionstore.BeforeSonioxPost)
	if refused, err := privacy.PublicationRefused(ctx, "owner", "session"); err != nil || refused {
		t.Fatalf("publication refused=%v err=%v", refused, err)
	}
	wantDeletionMetrics(t, reg, `deletion_phases_total{phase="acquire",result="ok",stage="soniox_post"} 1`,
		`deletion_phases_total{phase="sql",result="error",stage="soniox_post"} 1`,
		`vendor_deletion_over_budget_total{stage="soniox_post"} 1`,
		`deletion_phases_total{phase="acquire",result="error",stage="publish"} 1`,
		`deletion_phases_total{phase="acquire",result="ok",stage="publish"} 1`,
		`deletion_phases_total{phase="sql",result="ok",stage="publish"} 1`)
	gpu.store.ObserveDeletion("unknown_stage", "allow", sessionstore.DeletionTiming{})
	body := scrape(t, metricsHandler(reg))
	for _, unexpected := range []string{"unknown_stage", "owner", `phase="firestore"`, `phase="sql",stage="after"`, `over_budget_total{stage="publish"`} {
		if strings.Contains(body, unexpected) {
			t.Errorf("unexpected %q in %s", unexpected, body)
		}
	}
}

func TestDeletionBudgetExcludesFinalCheck(t *testing.T) {
	f := twoErrors(t)
	f.retryDue()
	ctx := t.Context()
	leases, err := f.gpu.claimVendor(ctx, session.Modulate)
	if err != nil || len(leases) != 1 {
		t.Fatal("claim", err)
	}
	reg := prometheus.NewRegistry()
	registerDeletionMetrics(reg, &f.gpu, &f.privacy)
	// Only the final policy query needs the seal table.
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := tx.Rollback(ctx); err != nil {
			t.Error(err)
		}
	}()
	if _, err := tx.Exec(ctx, "LOCK session_engine_seals IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	f.tenant(func(a queue.Admitting) error {
		bounded, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
		defer cancel()
		err := f.gpu.store.CheckVendorSend(bounded, a, leases[0].Chunk.Key, sessionstore.BeforeGrant)
		if !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("final read: %v", err)
		}
		return nil
	})
	wantDeletionMetrics(t, reg, `vendor_deletion_checks_total{outcome="unavailable",stage="before"} 1`,
		`deletion_phases_total{phase="firestore",result="ok",stage="before"} 1`,
		`vendor_deletion_over_budget_total{stage="before"} 0`)
}

func TestDeletionPhaseSeconds(t *testing.T) {
	reg := prometheus.NewRegistry()
	gpu := sessionGPU{store: &sessionstore.Store{}}
	registerDeletionMetrics(reg, &gpu, &sessionprivacy.Store{})
	start := time.Unix(1, 0)
	gpu.store.ObserveDeletion(sessionstore.AfterReply, "allow", sessionstore.DeletionTiming{
		Query:       pg.QueryTiming{Started: start, Acquired: start.Add(time.Millisecond), Finished: start.Add(3 * time.Millisecond)},
		ReadStarted: start.Add(4 * time.Millisecond), ReadFinished: start.Add(7 * time.Millisecond),
	})
	wantDeletionMetrics(t, reg,
		`deletion_phase_seconds_total{phase="acquire",stage="after"} 0.001`,
		`deletion_phase_seconds_total{phase="sql",stage="after"} 0.002`,
		`deletion_phase_seconds_total{phase="firestore",stage="after"} 0.003`)
}
