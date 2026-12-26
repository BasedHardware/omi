package main

import (
	"context"
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A card deleted while our own GPU transcribes it leaves no words and no usage.
func TestGPUResultAfterDeletion(t *testing.T) {
	cut := func(start, end int64) map[string]any {
		return map[string]any{"deleted_spans": []any{map[string]any{"start": time.Unix(start, 0), "end": time.Unix(end, 0)}}}
	}
	// The chunk holds [100,110).
	cases := map[string]struct {
		path    string
		fields  map[string]any
		outcome string
		state   session.State
	}{
		"live":         {"conversations/bound", map[string]any{"deleted": false}, "allow", session.Complete},
		"mark":         {"deleted_conversations/bound", map[string]any{"deleted": true}, "deleted", session.Failed},
		"audio":        {"deleted_conversations/bound", map[string]any{"deleted": true}, "deleted", session.Failed},
		"row":          {"conversations/bound", map[string]any{"deleted": true}, "deleted", session.Failed},
		"cut":          {"conversations/bound", cut(99, 111), "deleted", session.Failed},
		"partial cut":  {"conversations/bound", cut(104, 106), "span_overlap", session.Complete},
		"broken merge": {"conversations/bound", map[string]any{"deleted": true, "sync_merged_into": "absent"}, "invalid_binding", session.Complete},
		"read again":   {"", nil, "allow", session.Complete},
		"unreadable":   {"", nil, "unavailable", session.Pending},
		"audio waits":  {"", nil, "unavailable", session.Pending},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			keep := name != "audio" && name != "audio waits"
			k := newKeptAudio(t, keep)
			reg := prometheus.NewRegistry()
			k.gpu.store.ObserveDeletion = newDeletionMetrics(reg)
			k.exec("UPDATE sessions SET conversation_id='bound'")
			report := k.transcribed()
			read := k.gpu.store.ReadDeletion
			reads := 0
			if tc.path == "" {
				k.gpu.store.ReadDeletion = func(ctx context.Context, live docstore.Live, cards []docstore.DeletionBinding) (bool, error) {
					if reads++; reads == gpuResultReads && tc.state == session.Complete {
						return read(ctx, live, cards)
					}
					return false, errors.New("unreadable")
				}
			} else if _, err := k.db.Raw.Doc("users/owner/"+tc.path).Set(t.Context(), tc.fields); err != nil {
				t.Fatal(err)
			}

			receipt, err := k.gpu.Settle(t.Context(), report)
			want := rules.ComputeStale
			if tc.state == session.Complete {
				want = rules.ComputeReady
			}
			if err != nil || receipt.Disposition != want {
				t.Fatalf("settlement: %+v %v", receipt, err)
			}
			k.want(tc.state, session.GPU)
			wantChecks := map[string]float64{tc.outcome: 1}
			if tc.path == "" {
				wantChecks["unavailable"] = gpuResultReads - wantChecks["allow"]
			}
			if got := audioMeter(t, reg, "omi_session_vendor_deletion_checks_total"); !maps.Equal(got, wantChecks) {
				t.Fatalf("checks %v, want %v", got, wantChecks)
			}
			var total float64
			for _, n := range wantChecks {
				total += n
			}
			if got := deletionTimes(t, reg); !maps.Equal(got, map[string]float64{"gpu_result/find": total, "gpu_result/read": total}) {
				t.Fatalf("times %v, want %v each", got, total)
			}
			if got := k.bucket.names(); got != map[bool]string{true: k.prefix + "audio"}[keep || tc.state == session.Pending] {
				t.Fatalf("a spent result object stays, or the source is gone: %q", got)
			}
			k.wantUsage(tc.state == session.Complete)

			if tc.state == session.Failed {
				// A repeated upload must not open a chunk that a deletion closed.
				k.tenant(func(a queue.Admitting) error {
					if open, err := k.gpu.store.ReopenableUpload(t.Context(), a, handoverKey().UploadID()); err != nil || open {
						t.Fatalf("reopenable %v: %v", open, err)
					}
					return nil
				})
			}
			if tc.state != session.Pending {
				return
			}
			// The attempt is given back and the next pass keeps the words.
			var attempts int
			var waits float64
			if err := k.pool.QueryRow(t.Context(), "SELECT attempts,EXTRACT(EPOCH FROM ready_at-now()) FROM session_chunks").Scan(&attempts, &waits); err != nil || attempts != 0 || waits <= 0 || waits > 3 {
				t.Fatalf("attempts %d, waits %v: %v", attempts, waits, err)
			}
			k.gpu.store.ReadDeletion = read
			k.exec("UPDATE session_chunks SET ready_at=now()")
			k.completeGPU()
			k.wantUsage(true)
		})
	}
}

// A report without an answer gives its attempt back, however the check ended.
func TestGPUResultWithoutAnAnswer(t *testing.T) {
	if worst := gpuResultReads * (350*time.Millisecond + gpuResultPause); worst > batchComputeTimeout/2 {
		t.Fatalf("%v of reads leave a report too little of its %v", worst, batchComputeTimeout)
	}
	cases := map[string]struct {
		limit time.Duration
		hang  bool
		lost  string // what happens to the row while the check runs
	}{
		"hanging read": {limit: batchComputeTimeout, hang: true},
		"out of time":  {limit: 200 * time.Millisecond},
		"lease lost":   {limit: batchComputeTimeout, lost: "reservation='another'"},
		"no grant":     {limit: batchComputeTimeout, lost: "authorized_at=NULL"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			k := newKeptAudio(t, true)
			k.exec("UPDATE sessions SET conversation_id='bound'")
			report := k.transcribed()
			reads := 0
			k.gpu.store.ReadDeletion = func(ctx context.Context, _ docstore.Live, _ []docstore.DeletionBinding) (bool, error) {
				if reads++; tc.lost != "" && reads == 1 {
					k.exec("UPDATE session_chunks SET " + tc.lost)
				}
				if tc.hang {
					<-ctx.Done()
				}
				return false, errors.New("unreadable")
			}
			row := func() (out string) {
				if err := k.pool.QueryRow(t.Context(), "SELECT concat_ws(' ',state,attempts,reservation IS NULL,authorized_at IS NULL,paid,result IS NULL,ready_at>now()) FROM session_chunks").Scan(&out); err != nil {
					t.Fatal(err)
				}
				return out
			}
			ctx, cancel := context.WithTimeout(t.Context(), tc.limit)
			defer cancel()
			began := time.Now()
			_, err := k.gpu.Settle(ctx, report)
			if took := time.Since(began); took > time.Second {
				t.Errorf("held a connection for %v", took)
			}
			if tc.lost != "" {
				want := map[string]string{"lease lost": "reserved 1 f f f t f", "no grant": "reserved 1 f t f t f"}[name]
				if got := row(); got != want || !errors.Is(err, session.ErrLease) || reads != gpuResultReads {
					t.Fatalf("row %q, want %q, after %d reads: %v", got, want, reads, err)
				}
				return
			}
			if got, want := row(), "pending 0 t t f t t"; got != want || reads != 1 {
				t.Fatalf("row %q, want %q, after %d reads: %v", got, want, reads, err)
			}
			if got := k.bucket.names(); got != k.prefix+"audio" {
				t.Fatalf("a spent result object stays, or the source is gone: %q", got)
			}
		})
	}
}

// deletionTimes counts the measured checks by stage and part. A part that took no time is missing.
func deletionTimes(t *testing.T, reg *prometheus.Registry) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, family := range families {
		if family.GetName() != "omi_session_vendor_deletion_check_seconds" {
			continue
		}
		for _, metric := range family.GetMetric() {
			labels := map[string]string{}
			for _, label := range metric.GetLabel() {
				labels[label.GetName()] = label.GetValue()
			}
			if h := metric.GetHistogram(); h.GetSampleSum() > 0 {
				out[labels["stage"]+"/"+labels["part"]] = float64(h.GetSampleCount())
			}
		}
	}
	return out
}

// wantUsage checks that words, usage and the paid mark exist together or not at all.
func (k keptAudio) wantUsage(kept bool) {
	k.t.Helper()
	var results, paid int
	var seconds float64
	if err := k.pool.QueryRow(k.t.Context(), `SELECT count(result),count(*) FILTER(WHERE paid),
 coalesce((SELECT sum(speech_seconds) FROM owner_usage),0) FROM session_chunks`).Scan(&results, &paid, &seconds); err != nil {
		k.t.Fatal(err)
	}
	if want := map[bool]int{true: 1}[kept]; results != want || paid != want || seconds != float64(want) {
		k.t.Fatalf("results=%d paid=%d seconds=%v, kept=%v", results, paid, seconds, kept)
	}
}
