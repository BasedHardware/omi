package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type retentionTraceHook struct {
	fire func()
	n    int
}

func (h *retentionTraceHook) TraceQueryStart(ctx context.Context, _ *pgx.Conn, d pgx.TraceQueryStartData) context.Context {
	if strings.HasPrefix(d.SQL, "UPDATE sessions") && strings.Contains(d.SQL, "SET finished_at=clock_timestamp()") {
		h.n++
		if h.fire != nil {
			call := h.fire
			h.fire = nil
			call()
		}
	}
	return ctx
}

func (*retentionTraceHook) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

type retentionProbe struct {
	*recordFixture
	hook         *retentionTraceHook
	body         []byte
	handle       string
	baseR, baseW int64
	writerReads  int64
}

func newRetentionProbe(t *testing.T) *retentionProbe {
	t.Helper()
	f := openRecordFixture(t, nil)
	p := &retentionProbe{recordFixture: f, hook: &retentionTraceHook{}}
	cfg := f.pool.Config()
	cfg.ConnConfig.Tracer = p.hook
	pool, e := pgxpool.NewWithConfig(t.Context(), cfg)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(pool.Close)
	f.store = sessionstore.New(pool, f.queue)
	f.store.NativeDocs = f.db.Store
	f.edge.store = f.store
	f.edge.intake.Store = f.store
	f.runtime.store = f.store
	f.runtime.gpu.store = f.store
	f.runtime.outbox = batchfollow.SessionOutbox{Docs: f.db.Store}
	p.body, e = json.Marshal(recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}))
	if e != nil {
		t.Fatal(e)
	}
	p.postAgain("initial", 200, "accepted")
	if p.traceR.Load() != 2 || p.traceW.Load() != 0 {
		t.Fatalf("admission cost = %d/%d", p.traceR.Load(), p.traceW.Load())
	}
	if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM session_chunks").Scan(&f.sid); err != nil {
		t.Fatal(err)
	}
	p.verify()
	return p
}

func (p *retentionProbe) postAgain(label string, code int, want string) {
	res := httptest.NewRecorder()
	p.edge.admit(res, httptest.NewRequestWithContext(p.t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(p.body)), sessionOwnerProof{uid: p.uid})
	var data struct {
		Handle      string `json:"upload_id"`
		Disposition string `json:"disposition"`
	}
	if res.Code == 200 {
		if e := json.Unmarshal(res.Body.Bytes(), &data); e != nil {
			p.t.Fatal(e)
		}
		if p.handle == "" {
			p.handle = data.Handle
		}
		if data.Handle == "" || p.handle != data.Handle {
			p.t.Fatal("handle changed")
		}
	}
	p.t.Logf("%s HTTP=%d disposition=%s", label, res.Code, data.Disposition)
	if res.Code != code || data.Disposition != want {
		p.t.Fatal("unexpected response")
	}
}

func (p *retentionProbe) verify() {
	m, ok := p.edge.intake.Objects.(*memoryObjects)
	if !ok {
		p.t.Fatal("missing fixture object store")
	}
	if m.creates != 1 || m.deletes != 0 || len(m.objects) != 1 {
		p.t.Fatal("object count")
	}
	for key, b := range m.objects {
		if !bytes.Equal(b, p.audio) {
			p.t.Fatal("bytes changed")
		}
		var n int
		if err := p.pool.QueryRow(p.t.Context(), `SELECT count(*) FROM session_chunks WHERE chunk_key=$1 AND object_generation=1 AND upload_ids=ARRAY[$2::text] AND upload_details ? $2`, key, p.handle).Scan(&n); err != nil || n != 1 {
			p.t.Fatalf("receipt n=%d err=%v", n, err)
		}
	}
	if p.count("SELECT count(*) FROM session_chunks") != 1 || p.count("SELECT count(*) FROM sessions") != 1 {
		p.t.Fatal("duplicate")
	}
	p.scope(func(a queue.Admitting) error {
		s, e := p.store.Status(p.t.Context(), a, p.handle)
		if e != nil {
			return e
		}
		if s.Total != 1 {
			p.t.Fatal("missing status")
		}
		p.t.Logf("custody bytes=%d creates=%d deletes=%d handles=1 chunks=1 status=%s", len(p.audio), m.creates, m.deletes, s.Status)
		return nil
	})
}

func (p *retentionProbe) rollback() {
	p.edge.nativeRecord = false
	p.postAgain("switch_off", 403, "")
	p.verify()
	p.edge.nativeRecord = true
	p.postAgain("switch_on_replay", 200, "cache_hit")
	p.verify()
}

func (p *retentionProbe) publish() error {
	var e error
	p.scope(func(a queue.Admitting) error {
		e = p.store.Publish(p.t.Context(), a, p.sid, time.Now(), p.runtime.records.writer)
		return nil
	})
	return e
}

// Matched main at a8bedc2d1b96, including admission, status, publication
// and any real summary. Raw fixture writes are outside the accounted store.
func (p *retentionProbe) cost(mode string) {
	p.t.Helper()
	reads, writes := int64(7), int64(1)
	switch mode {
	case "control":
		reads, writes = 10, 2
	case "granted-before", "granted-after", "active-direct-race":
		reads, writes = 0, 0
	}
	dr, dw := p.traceR.Load()-p.writerReads-reads, p.traceW.Load()-writes
	p.t.Logf("matched main=%d/%d session delta=%d/%d writer verification=%d/0", reads, writes, dr, dw, p.writerReads)
	if dr != 2 || dw != 0 {
		p.t.Errorf("unexpected session delta %d/%d", dr, dw)
	}
}

func (p *retentionProbe) start() {
	p.baseR = p.traceR.Load()
	p.baseW = p.traceW.Load()
	p.t.Logf("pre-Finish accounted R/W=%d/%d", p.baseR, p.baseW)
}

func (p *retentionProbe) check(label string, finished bool) {
	dr, dw := p.traceR.Load()-p.baseR, p.traceW.Load()-p.baseW
	actual := p.state().finished
	p.t.Logf("%s cumulative_finish=%d/%d finished=%v update_attempts=%d", label, dr, dw, actual, p.hook.n)
	if dr != 0 || dw != 0 || actual != finished {
		p.t.Errorf("%s: cumulative Finish %d/%d (retry limit 0/0), finished=%v want=%v", label, dr, dw, actual, finished)
	}
}

func (p *retentionProbe) direct() {
	p.scope(func(a queue.Admitting) error {
		_, err := p.store.RecordFinished(p.t.Context(), a, p.sid, p.finish)
		return err
	})
}

func (p *retentionProbe) tick() {
	if e := p.runtime.promote(p.t.Context()); e != nil {
		p.t.Fatal(e)
	}
}

func (p *retentionProbe) inject() {
	p.hook.fire = func() {
		if p.traceR.Load()-p.baseR != 0 || p.state().finished {
			p.t.Fatal("wrong timing")
		}
		if p.count("SELECT count(*) FROM session_chunks WHERE state='reserved'") > 0 {
			p.blockActive()
			return
		}
		p.setRetention(true, nil)
		if v, ok := p.recording()["retained_without_transcription_at"]; !ok || v != nil {
			p.t.Fatal("injection failed")
		}
		p.t.Log("verified coordinated null marker immediately before UPDATE")
	}
}

func (p *retentionProbe) blockActive() {
	ctx := p.t.Context()
	snap, err := p.db.Raw.Doc("users/" + p.uid + "/conversations/recording").Get(ctx)
	if err != nil {
		p.t.Fatal(err)
	}
	p.operation = time.Now().UTC().Truncate(time.Microsecond)
	if err = p.store.RecordRetention(ctx, p.uid, "recording", p.operation, snap.UpdateTime, false); !errors.Is(err, queue.ErrState) {
		p.t.Fatalf("in-flight dispatch escaped drain: %v", err)
	}
}

func (p *retentionProbe) unmark() {
	r, w := p.traceR.Load(), p.traceW.Load()
	p.setRetention(false, nil)
	if p.traceR.Load()-r != 2 || p.traceW.Load() != w {
		p.t.Fatalf("writer verification delta %d/%d", p.traceR.Load()-r, p.traceW.Load()-w)
	}
	p.baseR += 2
	p.writerReads += 2
}

func (p *retentionProbe) summary(want int) {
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
	targets, e := p.store.SummaryTargets(ctx, time.Now(), 5)
	if e != nil || len(targets) != 1 {
		p.t.Fatalf("summary eligibility=%d %v", len(targets), e)
	}
	r, w := p.traceR.Load(), p.traceW.Load()
	if e = p.runtime.summarize(ctx); e != nil {
		p.t.Fatal(e)
	}
	jobs, e := p.db.Raw.Collection("sync_reprocess_outbox").Documents(ctx).GetAll()
	if e != nil {
		p.t.Fatal(e)
	}
	done := p.count("SELECT count(*) FROM sessions WHERE summary_at IS NOT NULL")
	p.t.Logf("summary eligible=1 outbox=%d terminal=%d summary_only=%d/%d", len(jobs), done, p.traceR.Load()-r, p.traceW.Load()-w)
	p.t.Logf("summary local dispatches=%d", calls.Load())
	if len(jobs) != want || int(calls.Load()) != want || done != 1 || (want == 0 && p.traceW.Load() != w) {
		p.t.Fatal("unexpected summary write")
	}
}

func TestRetentionFinishTrace(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"control", "runtime", "direct", "both", "persistent", "race-runtime", "race-direct"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			p := newRetentionProbe(t)
			defer p.cost(mode)
			p.settle()
			for range 2 {
				if e := p.publish(); e != nil {
					t.Fatal(e)
				}
			}
			if p.state().flushed == 0 || p.ops["record/write"] != 1 {
				t.Fatal("publish did not flush")
			}
			p.start()
			switch mode {
			case "control":
				p.tick()
				p.check("first success", true)
				p.summary(1)
			case "race-runtime", "race-direct":
				p.inject()
				if mode == "race-runtime" {
					p.tick()
				} else {
					p.direct()
				}
				if p.hook.fire != nil {
					t.Fatal("no injection")
				}
				p.check("race", false)
				return
			case "direct":
				p.setRetention(true, nil)
				p.direct()
				p.check("refused", false)
				p.unmark()
				p.direct()
				p.check("retry", true)
				p.direct()
				p.check("replay", true)
			default:
				p.setRetention(true, nil)

				if mode == "both" {
					p.direct()
					p.check("direct refused", false)
				}
				p.tick()
				p.check("runtime refused", false)

				p.tick()
				p.check("repeat refusal", false)

				p.tick()
				p.check("second retry", false)
				if mode == "persistent" {
					p.tick()
					p.check("still marked", false)

					p.tick()
				}
				p.unmark()
				p.tick()
				p.check("retry after removal", true)
				p.tick()
				p.check("replay", true)
			}
			p.rollback()
			if leases, e := p.store.Claim(t.Context(), session.GPU, 1, 400, time.Minute); e != nil || len(leases) != 0 {
				t.Fatalf("reclaim=%d %v", len(leases), e)
			}
			t.Log("replay GPU claims=0")
		})
	}
	for _, mode := range []string{"granted-before", "granted-after", "active-direct-race"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			p := newRetentionProbe(t)
			defer p.cost(mode)
			ctx := t.Context()
			leases, e := p.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
			if e != nil || len(leases) != 1 {
				t.Fatalf("claim %v", e)
			}
			h := leases[0]
			key := h.Chunk.Key
			if mode == "granted-after" {
				p.setRetention(true, nil)
			}
			lease := batch.ExternalLease{Key: batch.UnitKey{OwnerID: p.uid, Epoch: 1, SegmentID: string(key)}, Token: h.Token, Attempt: h.Attempt, LeasedUntil: h.Until}
			grant, e := p.runtime.gpu.Authorize(ctx, lease)
			t.Logf("authorize=%v", grant.Allowed)
			if e != nil {
				t.Fatal(e)
			}
			if mode == "granted-after" {
				if grant.Allowed {
					t.Fatal("new GPU grant allowed after marking")
				}
				p.start()
				p.unmark()
				stale, err := p.runtime.gpu.Authorize(ctx, lease)
				if err != nil || stale.Allowed {
					t.Fatalf("old reservation after undo %v %v", stale, err)
				}
				p.check("stale token", false)
				return
			}
			if !grant.Allowed {
				t.Fatal("missing unmarked grant")
			}
			p.start()
			if mode == "active-direct-race" {
				p.inject()
				p.direct()
				if p.hook.fire != nil {
					t.Fatal("no injection")
				}
				p.check("active direct race", false)
			} else {
				p.blockActive()
				p.tick()
				p.check("active runtime", false)
			}
			permission, e := p.runtime.gpu.Recheck(ctx, lease)
			if e != nil {
				t.Fatal(e)
			}
			if permission.Allowed {
				t.Error("prior GPU grant usable after marking")
			}
			again, e := p.runtime.gpu.Authorize(ctx, lease)
			if e != nil {
				t.Fatal(e)
			}
			if again.Allowed {
				t.Error("duplicate GPU grant")
			}
			// Lose the worker after it received permission, before it can report.
			if _, err := p.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=now()-interval '1 minute'"); err != nil {
				t.Fatal(err)
			}
			restart := sessionstore.New(p.pool, p.queue)
			if err := restart.ExpireAuthorized(ctx, sessionstore.DefaultMaxAttempts); err != nil {
				t.Fatal(err)
			}
			snap, err := p.db.Raw.Doc("users/" + p.uid + "/conversations/recording").Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if err = restart.RecordRetention(ctx, p.uid, "recording", p.operation, snap.UpdateTime, false); !errors.Is(err, queue.ErrState) {
				t.Fatalf("ambiguous expiry unblocked marking: %v", err)
			}
			p.check("crash and expiry", false)
		})
	}
}

func (p *retentionProbe) summaryTarget() sessionstore.SummaryTarget {
	target := sessionstore.SummaryTarget{UID: p.uid, ID: p.sid}
	err := p.pool.QueryRow(p.t.Context(), `SELECT s.revision,r.generation FROM sessions s
 JOIN session_record_retention r ON r.uid=s.uid AND r.conversation_id=s.target_conversation_id
 WHERE s.uid=$1 AND s.session_id=$2`, p.uid, p.sid).Scan(&target.Revision, &target.Generation)
	if err != nil {
		p.t.Fatal(err)
	}
	return target
}
