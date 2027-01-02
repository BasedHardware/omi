package main

import (
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestRetentionHandbackTrace(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"marked", "idle-control", "marked-empty", "idle-empty"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			p := newRetentionProbe(t)
			p.settle()
			for range 2 {
				if e := p.publish(); e != nil {
					t.Fatal(e)
				}
			}
			if p.state().flushed == 0 || p.ops["record/write"] != 1 {
				t.Fatal("not flushed")
			}
			p.start()
			var calls atomic.Int32
			mock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { calls.Add(1); w.WriteHeader(http.StatusNoContent) }))
			defer mock.Close()
			client, err := cloudtasks.NewService(p.t.Context(), option.WithEndpoint(mock.URL+"/"), option.WithoutAuthentication())
			if err != nil {
				p.t.Fatal(err)
			}
			const handler = "https://example.org/v2/sync-jobs/run"
			p.runtime.outbox.Tasks = &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"}
			p.runtime.outbox.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}

			ctx := p.t.Context()
			marked := strings.HasPrefix(mode, "marked")

			var stamp string
			check := func(label string, now time.Time, finished, terminal bool, wantJobs, wantTargets int) {
				targets, e := p.store.SummaryTargets(ctx, now, 5)
				if e != nil {
					t.Fatal(e)
				}
				jobs, e := p.db.Raw.Collection("sync_reprocess_outbox").Documents(ctx).GetAll()
				if e != nil {
					t.Fatal(e)
				}
				var at string
				if e := p.pool.QueryRow(ctx, "SELECT coalesce(summary_at::text,'NULL') FROM sessions").Scan(&at); e != nil {
					t.Fatal(e)
				}
				fr, fw := p.traceR.Load(), p.traceW.Load()
				f := p.state().finished
				t.Logf("%s total=%d/%d since_flush=%d/%d finished=%v summary_at=%s outbox=%d dispatch=%d candidates=%d", label, fr, fw, fr-p.baseR, fw-p.baseW, f, at, len(jobs), calls.Load(), len(targets))
				if f != finished || (at != "NULL") != terminal || (stamp != "" && stamp != at) || len(jobs) != wantJobs || int(calls.Load()) != wantJobs || len(targets) != wantTargets {
					t.Fatal("unexpected outcome")
				}
				if terminal {
					stamp = at
				}
			}
			summarize := func() {
				if e := p.runtime.summarize(ctx); e != nil {
					t.Fatal(e)
				}
			}

			jobs := 1
			if marked {
				p.setRetention(true, nil)
				jobs = 0
			}
			if marked {
				p.tick()
			}
			summarize()
			check("pre-idle", time.Now(), false, false, 0, 0)
			if marked {
				p.tick()
				p.tick()
				check("repeat-refusal", time.Now(), false, false, 0, 0)
			}
			if _, e := p.pool.Exec(ctx, "UPDATE sessions SET last_chunk_at=clock_timestamp()-interval '10 minutes 1 second'"); e != nil {
				t.Fatal(e)
			}
			if marked {
				p.tick()
			}
			n := 101
			if strings.HasSuffix(mode, "empty") {
				n = 0
			}
			hash := fmt.Sprintf("%x", sha256.Sum256([]byte(p.uid)))
			owner := "batch_pipeline_prod_owners/" + hash
			type row = map[string]any
			put := func(path string, m row) {
				if _, e := p.db.Raw.Doc(path).Set(ctx, m); e != nil {
					t.Fatal(e)
				}
			}
			put(owner, row{"batch_engine": "go", "batch_engine_epoch": 1, "go_batch_external": true})
			put("batch_pipeline_privacy/"+hash, row{"go_batch_custody": true})
			put("rollout_cohorts/_ramp", row{"revision": 1, "schema_version": 1, "envs": row{"prod": row{"percents": row{"go-batch-bucket-percent": 0}}}})
			if _, e := p.pool.Exec(ctx, `INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed,cancelled)
SELECT $1,lpad(to_hex(i),64,'0'),1,'bp_go_'||lpad(to_hex(i),64,'0'),ARRAY['part'],i>0,i=1 FROM generate_series(0,$2::int) AS i`, p.uid, n); e != nil {
				t.Fatal(e)
			}
			restart := func() {
				pool, e := pgxpool.NewWithConfig(ctx, p.pool.Config())
				if e != nil {
					t.Fatal(e)
				}
				t.Cleanup(pool.Close)
				p.store = sessionstore.New(pool, p.queue)
				p.store.NativeDocs = p.db.Store
				p.edge.store = p.store
				p.edge.intake.Store = p.store
				p.runtime = &sessionRuntime{store: p.store, privacy: p.privacy, writer: p.runtime.writer, nativeRecord: true, gpu: sessionGPU{queue: p.queue, store: p.store}, records: p.runtime.records, outbox: p.runtime.outbox}
				t.Log("restart: new SQL pool, store, worker")
			}
			seal := func(want bool) {
				got, e := p.store.SealEpoch(ctx, p.uid, 1)
				t.Logf("drained=%v finished=%v", got, p.state().finished)
				if e != nil || got != want {
					t.Fatalf("seal %v", e)
				}
			}
			advance := func(label string, total int, done bool) {
				o := sessionstore.ExternalOwners{Docs: p.db.Store, Sessions: p.store, Clock: clock.Fixed{T: time.Now()}, Stage: "prod", ProtectedUID: "protected", AccountWriterEnabled: true}
				got, e := o.Handback(ctx, traceTenant(p.uid), 1)
				if e != nil || got != done {
					t.Fatalf("handback %v %v", got, e)
				}
				snap, e := p.db.Raw.Doc(owner).Get(ctx)
				if e != nil {
					t.Fatal(e)
				}
				m := snap.Data()
				rows, e := p.db.Raw.Collection("users").Doc(p.uid).Collection("sync_content_ledger").Documents(ctx).GetAll()
				if e != nil {
					t.Fatal(e)
				}
				cancelled := 0
				for i, d := range rows {
					id := fmt.Sprintf("%064x", i+1)
					v := d.Data()
					status := "go_session_receipt"
					if i == 0 {
						status = "owner_cancelled"
						cancelled++
					}
					if d.Ref.ID != id || v["job_id"] != "bp_go_"+id || v["engine_epoch"] != int64(1) || v["status"] != status || v["engine"] != "go" || len(v) != 5 {
						t.Fatal("unexpected ledger projection")
					}
				}
				t.Logf("%s owner=%v epoch=%v done=%v cursor=%v projected=%d cancelled=%d finished=%v calls=%d", label, m["batch_engine"], m["batch_engine_epoch"], got, m["go_batch_handback_cursor"], len(rows), cancelled, p.state().finished, calls.Load())
				if len(m) != map[bool]int{true: 2, false: 3}[done]+func() int {
					if !done && total > 0 {
						return 1
					}
					return 0
				}() {
					t.Fatal("unexpected owner fields")
				}
				engine, epoch := "to_python", int64(1)
				var cur, flag any = nil, true
				if done {
					engine = "python"
					epoch = 2
					flag = nil
				} else if total > 0 {
					cur = fmt.Sprintf("%064x", total)
				}
				if len(rows) != total || m["batch_engine"] != engine || m["batch_engine_epoch"] != epoch || m["go_batch_external"] != flag || m["go_batch_handback_cursor"] != cur {
					t.Fatal("owner/ledger mismatch")
				}
			}
			if p.traceR.Load() != p.baseR || p.traceW.Load() != p.baseW {
				t.Fatal("idle/retry incurred reads or writes")
			}
			seal(marked)
			if !marked {
				advance("before summary", 0, false)
			}
			check("idle-before-summary", time.Now(), false, false, 0, jobs)
			summarize()

			check("idle-after-summary", time.Now(), false, !marked, jobs, 0)
			summarize()
			check("summary-replay", time.Now(), false, !marked, jobs, 0)
			seal(true)
			if n > 0 {
				advance("page 1", 100, false)
				restart()
				advance("page 2", 101, false)
			}
			restart()
			advance("empty", n, true)
			restart()
			advance("restart replay", n, true)
			check("transferred", time.Now(), false, !marked, jobs, 0)
			beforeR, beforeW := p.traceR.Load(), p.traceW.Load()
			summarize()
			p.scope(func(a queue.Admitting) error {
				return p.store.Summarize(ctx, a, p.summaryTarget(), time.Now().Add(24*time.Hour), p.runtime.outbox)
			})
			if beforeR != p.traceR.Load() || beforeW != p.traceW.Load() {
				t.Fatal("restarted worker polled Firestore for retained or completed work")
			}
			if marked {
				p.unmark()
				if _, ok := p.recording()["retained_without_transcription_at"]; ok {
					t.Fatal("still marked")
				}
			}
			summarize()
			jobs = 1
			check("before-retry", time.Now(), false, true, jobs, 0)
			p.tick()
			summarize()
			check("promotion-retry", time.Now(), true, true, jobs, 0)
			p.postAgain("sealed replay", 503, "")
			p.tick()
			summarize()
			p.verify()
			advance("after replay", n, true)
			sql, e := os.ReadFile("../../internal/adapters/sessionstore/native_record_handback.sql")
			if e != nil {
				t.Fatal(e)
			}
			rows, e := p.pool.Query(ctx, string(sql), p.uid, p.handle)
			if e != nil {
				t.Fatal(e)
			}
			if rows.Next() || rows.Err() != nil {
				t.Fatal("unexpected failed chunk handback")
			}
			rows.Close()
			if p.count("SELECT count(*) FROM session_external_receipts WHERE committed") != n {
				t.Fatal("receipt drift")
			}
			t.Logf("native handle=1 failed handback keys=0 committed external=%d lane=%v", n, p.recording()["record_lane_owner"])
			check("replay", time.Now(), true, true, jobs, 0)
			future := time.Now().Add(24 * time.Hour)
			check("+24h", future, true, true, jobs, 0)
			p.scope(func(a queue.Admitting) error {
				return p.store.Summarize(ctx, a, p.summaryTarget(), future, p.runtime.outbox)
			})
			check("+24h-forced-recheck", future, true, true, jobs, 0)
		})
	}
}

type traceTenant string

func (t traceTenant) Tenant() string { return string(t) }

func (traceTenant) Err() error { return nil }
