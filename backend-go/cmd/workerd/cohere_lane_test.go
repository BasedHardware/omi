package main

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	edgerules "github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func cohereFlags(rule *edgerules.FlagRule, loaded bool) flagSnapshot {
	return func(context.Context) edgerules.FlagSnapshot {
		snapshot := edgerules.FlagSnapshot{Configured: true, Loaded: loaded}
		if rule != nil {
			snapshot.Rules = []edgerules.FlagRule{*rule}
		}
		return snapshot
	}
}

func counted(t *testing.T, c prometheus.Counter) float64 {
	t.Helper()
	var m dto.Metric
	if err := c.Write(&m); err != nil {
		t.Fatal(err)
	}
	return m.GetCounter().GetValue()
}

func cohereOn() flagSnapshot {
	return cohereFlags(&edgerules.FlagRule{Key: cohereFlag, Active: true, Rollout: 100}, true)
}

func newCohereFixture(t *testing.T) *handoverFixture {
	t.Helper()
	f := newHandoverFixture(t)
	f.gpu.cohere = openCohereLane(t.Context(), f.gpu.store, prometheus.NewRegistry(), slog.Default())
	if f.gpu.cohere == nil {
		t.Fatal("the lane must open once its migration is installed")
	}
	f.gpu.cohere.follow(cohereOn())
	return f
}

// admitCohere stores ten seconds of audio the way choose leaves it: Cohere first, then vendor.
func (f *handoverFixture) admitCohere(vendor session.Route) {
	f.t.Helper()
	meta, err := json.Marshal(session.Metadata{EngineEpoch: 1, Language: "ja", CohereFallback: vendor,
		VendorSpans: []session.SpeechSpan{{Start: 1, End: 7}}})
	if err != nil {
		f.t.Fatal(err)
	}
	f.tenant(func(a queue.Admitting) error {
		_, _, err := f.gpu.store.Admit(f.t.Context(), a, session.Chunk{UID: "owner", Key: handoverKey(),
			CaptureStart: handoverKeyStart, CaptureEnd: handoverKeyStart + 10, State: session.Pending, Route: session.Cohere,
			Object: session.ObjectRef{URI: handoverURI("owner", handoverKey()), Generation: 7}, Metadata: meta})
		return err
	})
}

func (f *handoverFixture) pullRoute(route rules.Route) []batchLeaseWire {
	f.t.Helper()
	leases, err := f.gpu.Pull(f.t.Context(), batch.PullRequest{Route: route, Limit: 4, BackfillSlots: 4, MaxItemSeconds: 7200})
	if err != nil {
		f.t.Fatal(err)
	}
	return leases
}

// grantCohere pulls and authorizes the one Cohere chunk.
func (f *handoverFixture) grantCohere() batch.ExternalLease {
	f.t.Helper()
	leases := f.pullRoute(rules.Cohere)
	if len(leases) != 1 || leases[0].Item.Route != rules.Cohere || leases[0].Item.Recognizer != "CohereLabs/cohere-transcribe-2.0" {
		f.t.Fatalf("Cohere claim: %+v", leases)
	}
	lease, ok := leases[0].lease()
	if !ok {
		f.t.Fatal("unreadable lease")
	}
	if grant, err := f.gpu.Authorize(f.t.Context(), lease); err != nil || !grant.Allowed {
		f.t.Fatalf("authorize: %+v %v", grant, err)
	}
	if grant, err := f.gpu.Recheck(f.t.Context(), lease); err != nil || !grant.Allowed {
		f.t.Fatalf("recheck: %+v %v", grant, err)
	}
	return lease
}

// wantVendor checks that the chunk is an ordinary first send at its vendor and that the vendor transcribes it.
func (f *handoverFixture) wantVendor(vendor session.Route) {
	f.t.Helper()
	row := f.want(session.Pending, vendor)
	var meta session.Metadata
	if err := json.Unmarshal(row.Metadata, &meta); err != nil || meta.CohereFallback != "" || meta.VendorResend != "" ||
		meta.GPUHandover != nil || len(meta.VendorSpans) != 1 || row.Object.Generation != 7 {
		f.t.Fatalf("not an ordinary vendor chunk: %s %v", row.Metadata, err)
	}
	if len(f.pullRoute(rules.Cohere)) != 0 || len(f.pullRoute(rules.Parakeet)) != 0 {
		f.t.Fatal("a GPU worker claimed a vendor chunk")
	}
	send := &countingVendor{words: heardWords()}
	if !f.vendor(vendor, send) || send.sends != 1 {
		f.t.Fatalf("vendor sends = %d", send.sends)
	}
	f.want(session.Complete, vendor)
}

func TestCohereAndParakeetWorkersNeverShareAClaim(t *testing.T) {
	t.Parallel()
	f := newCohereFixture(t)
	f.admitCohere(session.Soniox)
	if leases := f.pullRoute(rules.Parakeet); len(leases) != 0 {
		t.Fatalf("a Parakeet worker got a Cohere chunk: %+v", leases)
	}
	if f.vendor(session.Soniox, &countingVendor{}) || f.vendor(session.Modulate, &countingVendor{}) {
		t.Fatal("a vendor got a Cohere chunk")
	}
	if leases := f.pullRoute(rules.Cohere); len(leases) != 1 {
		t.Fatalf("Cohere claim: %+v", leases)
	}

	g := newCohereFixture(t)
	g.admit()
	if leases := g.pullRoute(rules.Cohere); len(leases) != 0 {
		t.Fatalf("a Cohere worker got a Parakeet chunk: %+v", leases)
	}
	if leases := g.pullRoute(rules.Parakeet); len(leases) != 1 || leases[0].Item.Route != rules.Parakeet {
		t.Fatalf("Parakeet claim: %+v", leases)
	}
}

func TestCohereFailureGoesToTheChosenVendor(t *testing.T) {
	t.Parallel()
	for _, vendor := range []session.Route{session.Soniox, session.Modulate} {
		for name, report := range map[string]batch.Settlement{
			"worker_failure": {Action: rules.ComputeFail, Evidence: rules.ComputeEvidence{WorkerFailure: []byte(`{"stage":"asr"}`)}},
			"retry":          {Action: rules.ComputeFail},
			"released":       {Action: rules.ComputeRelease},
			"deferred":       {Action: rules.ComputeDefer, RetryAfter: time.Hour},
		} {
			t.Run(name+"/"+string(vendor), func(t *testing.T) {
				t.Parallel()
				f := newCohereFixture(t)
				f.admitCohere(vendor)
				report.Lease = f.grantCohere()
				receipt, err := f.gpu.Settle(t.Context(), report)
				want := rules.ComputeRetry
				if report.Action == rules.ComputeDefer {
					want = rules.ComputeWait
				}
				if err != nil || !receipt.Changed || receipt.Disposition != want {
					t.Fatalf("receipt: %+v %v", receipt, err)
				}
				f.wantVendor(vendor)
				// A replayed report cannot touch the vendor's chunk.
				if _, err := f.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
					t.Fatalf("stale report: %v", err)
				}
				f.want(session.Complete, vendor)
			})
		}
	}
}

func TestCohereSweepLeavesNoChunkBehind(t *testing.T) {
	t.Parallel()
	const old = "UPDATE session_chunks SET received_at=now()-interval '6 minutes'"
	for name, prepare := range map[string]func(*handoverFixture){
		"nobody pulls": func(f *handoverFixture) { f.exec(old) },
		"claimed, never granted": func(f *handoverFixture) {
			f.pullRoute(rules.Cohere)
			f.exec(old + ",lease_until=now()-interval '1 second'")
		},
		"worker lost after its grant": func(f *handoverFixture) {
			f.grantCohere()
			f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second'")
		},
		"many refused tries": func(f *handoverFixture) { f.exec(old + ",attempts=50") },
		"switched off":       func(f *handoverFixture) { f.gpu.cohere.follow(cohereFlags(nil, true)) },
		"no flag store":      func(f *handoverFixture) { f.gpu.cohere.follow(nil) },
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newCohereFixture(t)
			f.admitCohere(session.Soniox)
			prepare(f)
			f.pullRoute(rules.Cohere) // A pull never fails the chunk, whatever its attempts.
			f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second' WHERE state='reserved'")
			runtime := sessionRuntime{store: f.gpu.store, gpu: f.gpu}
			if err := runtime.expireCompute(t.Context()); err != nil {
				t.Fatal(err)
			}
			f.wantVendor(session.Soniox)
		})
	}
}

func TestCohereSweepKeepsLiveAndFreshWork(t *testing.T) {
	t.Parallel()
	f := newCohereFixture(t)
	f.admitCohere(session.Soniox)
	// Neither a store that has not answered nor a 0% ramp is an order to empty the lane.
	for _, flags := range []flagSnapshot{cohereFlags(nil, false), cohereFlags(&edgerules.FlagRule{Key: cohereFlag, Active: true}, true)} {
		f.gpu.cohere.follow(flags)
		if err := f.gpu.cohere.sweep(t.Context()); err != nil {
			t.Fatal(err)
		}
		f.want(session.Pending, session.Cohere)
	}
	f.grantCohere()
	f.exec("UPDATE session_chunks SET received_at=now()-interval '1 hour'")
	f.gpu.cohere.follow(cohereFlags(nil, true))
	if err := f.gpu.cohere.sweep(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.want(session.Reserved, session.Cohere)
}

// Switching the lane off also moves chunks an allowance holds, and they stay held.
func TestCohereOffKeepsAllowanceHolds(t *testing.T) {
	t.Parallel()
	f := newCohereFixture(t)
	f.admitCohere(session.Modulate)
	f.exec("UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '6 days',received_at=now()-interval '1 hour'")
	if err := f.gpu.cohere.sweep(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.want(session.Pending, session.Cohere)
	f.gpu.cohere.follow(cohereFlags(nil, true))
	if err := f.gpu.cohere.sweep(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.want(session.Pending, session.Modulate)
	if f.vendor(session.Modulate, &countingVendor{}) {
		t.Fatal("held audio was sent")
	}
}

func TestCohereChoosesOnlyItsLanguagesAndAnOpenPool(t *testing.T) {
	t.Parallel()
	f := newCohereFixture(t)
	lane := f.gpu.cohere
	choose := func(language string) (session.Route, session.Metadata) {
		lane.readAt = time.Time{}
		meta := session.Metadata{Language: language}
		return lane.choose(t.Context(), "owner", session.Soniox, &meta), meta
	}
	want := func(decision string, route session.Route) {
		t.Helper()
		before := counted(t, lane.decisions.WithLabelValues(decision))
		got, meta := choose("ja")
		if got != route || (route == session.Cohere) != (meta.CohereFallback == session.Soniox) {
			t.Fatalf("%s: route %s, metadata %+v", decision, got, meta)
		}
		if n := counted(t, lane.decisions.WithLabelValues(decision)) - before; n != 1 {
			t.Fatalf("%s counted %v times", decision, n)
		}
	}
	want("unhealthy", session.Soniox) // No worker has ever pulled.
	f.pullRoute(rules.Cohere)
	want("cohere", session.Cohere)
	for _, language := range []string{"ko", "zh", "zh-TW", "zh_CN", "ar", "ar-EG", "vi", "JA"} {
		if got, _ := choose(language); got != session.Cohere {
			t.Errorf("%s stayed on %s", language, got)
		}
	}
	for _, language := range []string{"", "multi", "und", "yue", "zh-HK", "zh-Hant-HK", "zh_MO", "he", "sr", "ta", "tr", "th", "hi", "en", "de"} {
		if got, meta := choose(language); got != session.Soniox || meta.CohereFallback != "" {
			t.Errorf("%s went to %s", language, got)
		}
	}

	f.admitCohere(session.Soniox)
	f.exec("UPDATE session_chunks SET received_at=now()-interval '3 minutes'")
	want("backlog", session.Soniox)
	f.exec("DELETE FROM session_chunks; UPDATE cohere_lane SET pulled_at=now()-interval '3 minutes'")
	want("unhealthy", session.Soniox)
	f.exec("UPDATE cohere_lane SET pulled_at=now(),closed_until=now()+interval '1 minute'")
	want("breaker", session.Soniox)
	f.exec("UPDATE cohere_lane SET closed_until='-infinity'")
	for _, flags := range []flagSnapshot{nil, cohereFlags(nil, true), cohereFlags(nil, false),
		cohereFlags(&edgerules.FlagRule{Key: cohereFlag, Active: true}, true),
		cohereFlags(&edgerules.FlagRule{Key: cohereFlag, Rollout: 100}, true)} {
		lane.follow(flags)
		want("flag", session.Soniox)
	}
	lane.follow(cohereOn())
	f.exec("ALTER TABLE cohere_lane RENAME TO gone")
	want("error", session.Soniox)
}

func TestCohereStateErrorGraceAndRecovery(t *testing.T) {
	t.Parallel()
	f := newCohereFixture(t)
	lane := f.gpu.cohere
	f.pullRoute(rules.Cohere)

	meta := session.Metadata{Language: "ja"}
	if got := lane.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Cohere {
		t.Fatalf("initial open choose = %s", got)
	}

	// Simulate a transient DB error while goodAt is still within cohereErrorGrace: keep "cohere".
	f.exec("ALTER TABLE cohere_lane RENAME TO gone")
	lane.readAt = time.Now().Add(-cohereStateFresh - time.Millisecond)
	meta = session.Metadata{Language: "ja"}
	if got := lane.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Cohere {
		t.Fatalf("transient DB error within grace = %s, want cohere", got)
	}

	// Once errors persist past cohereErrorGrace, fall back to "error" -> vendor.
	lane.readAt = time.Now().Add(-cohereStateFresh - time.Millisecond)
	lane.goodAt = time.Now().Add(-cohereErrorGrace - time.Millisecond)
	beforeErr := counted(t, lane.decisions.WithLabelValues("error"))
	meta = session.Metadata{Language: "ja"}
	if got := lane.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Soniox {
		t.Fatalf("sustained DB error past grace = %s, want soniox", got)
	}
	if counted(t, lane.decisions.WithLabelValues("error"))-beforeErr != 1 {
		t.Fatalf("expected error decision counter increment")
	}

	// Once DB recovers, the next refresh restores "cohere".
	f.exec("ALTER TABLE gone RENAME TO cohere_lane")
	lane.readAt = time.Now().Add(-cohereStateFresh - time.Millisecond)
	meta = session.Metadata{Language: "ja"}
	if got := lane.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Cohere {
		t.Fatalf("recovered DB choose = %s, want cohere", got)
	}

	// Already-closed states (e.g. breaker) do not get grace on DB error; they surface "error".
	f.exec("UPDATE cohere_lane SET closed_until=now()+interval '1 minute'")
	lane.readAt = time.Now().Add(-cohereStateFresh - time.Millisecond)
	meta = session.Metadata{Language: "ja"}
	if got := lane.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Soniox || lane.state != "breaker" {
		t.Fatalf("breaker choose = %s state=%s", got, lane.state)
	}
	f.exec("ALTER TABLE cohere_lane RENAME TO gone")
	lane.readAt = time.Now().Add(-cohereStateFresh - time.Millisecond)
	beforeClosedErr := counted(t, lane.decisions.WithLabelValues("error"))
	meta = session.Metadata{Language: "ja"}
	if got := lane.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Soniox || lane.state != "error" {
		t.Fatalf("closed-state DB error = %s state=%s, want soniox/error", got, lane.state)
	}
	if counted(t, lane.decisions.WithLabelValues("error"))-beforeClosedErr != 1 {
		t.Fatalf("expected error decision counter increment for closed-state DB error")
	}
}

func TestCohereBreakerOpensAfterConsecutiveFailures(t *testing.T) {
	t.Parallel()
	f := newCohereFixture(t)
	f.pullRoute(rules.Cohere)
	state := func() string {
		t.Helper()
		got, err := f.gpu.store.CohereState(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		return got
	}
	for i := range 5 {
		if got := state(); got != "open" {
			t.Fatalf("after %d failures: %s", i, got)
		}
		f.exec("DELETE FROM session_chunks; DELETE FROM sessions")
		f.admitCohere(session.Soniox)
		if _, err := f.gpu.Settle(t.Context(), batch.Settlement{Action: rules.ComputeFail, Lease: f.grantCohere()}); err != nil {
			t.Fatal(err)
		}
	}
	if got := state(); got != "breaker" {
		t.Fatalf("after five failures: %s", got)
	}
	f.exec("UPDATE cohere_lane SET closed_until='-infinity',failures=4")
	if err := f.gpu.store.CohereServed(t.Context(), 1); err != nil {
		t.Fatal(err)
	}
	var failures int
	if err := f.pool.QueryRow(t.Context(), "SELECT failures FROM cohere_lane").Scan(&failures); err != nil || failures != 0 {
		t.Fatalf("a transcript left %d failures: %v", failures, err)
	}
}

// Before the manual migration the lane is closed, and a Cohere worker finds nothing.
func TestCohereLaneClosedWithoutItsMigration(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.exec("DELETE FROM schema_sessionstore WHERE name='031_cohere_route.sql'; DROP TABLE cohere_lane")
	if err := f.gpu.store.Ready(t.Context()); err != nil {
		t.Fatalf("the lane is optional: %v", err)
	}
	if f.gpu.cohere = openCohereLane(t.Context(), f.gpu.store, prometheus.NewRegistry(), slog.Default()); f.gpu.cohere != nil {
		t.Fatal("the lane opened without its migration")
	}
	meta := session.Metadata{Language: "ja"}
	if got := f.gpu.cohere.choose(t.Context(), "owner", session.Soniox, &meta); got != session.Soniox || len(f.pullRoute(rules.Cohere)) != 0 {
		t.Fatalf("closed lane chose %s", got)
	}
	f.admit()
	f.failGPU(new(6.0)) // Parakeet's own handover is unchanged.
	f.want(session.Pending, session.Modulate)
}

// A transcript stays on the lane. An empty answer to measured speech goes to the vendor.
func TestCohereCompletion(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		body    string
		outcome rules.Outcome
	}{
		"words":   {`{"audio_seconds":10,"speech_seconds":1,"words":[{"word":"word","timestamp":[0.1,0.5]}]}`, rules.Success},
		"silence": {`{"audio_seconds":10,"speech_seconds":0,"words":[]}`, rules.Silence},
		"empty":   {`{"audio_seconds":10,"speech_seconds":4,"words":[]}`, rules.NoRecoverableSpeech},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			k := newKeptAudio(t, true)
			k.gpu.cohere = openCohereLane(t.Context(), k.gpu.store, prometheus.NewRegistry(), slog.Default())
			k.exec(`UPDATE session_chunks SET route='cohere',metadata='{"engine_epoch":1,"language":"ja","cohere_fallback":"soniox","vendor_spans":[{"start":1,"end":7}]}'`)
			lease := k.grantCohere()
			object := "results/" + strings.Repeat("0", 32)
			k.seal(object, "result", tc.body)
			report := batch.Settlement{Action: rules.ComputeComplete, Lease: lease, Result: &batch.ResultReceipt{
				Operation: queue.OperationID(lease.JobKey, "session-transcribe"), Outcome: tc.outcome,
				Object: batch.ObjectRef{URI: "gs://fixture/" + k.prefix + object, Generation: 7}}}
			receipt, err := k.gpu.Settle(t.Context(), report)
			if err != nil {
				t.Fatal(err)
			}
			if tc.outcome == rules.Success {
				if receipt.Disposition != rules.ComputeReady || !receipt.Changed {
					t.Fatalf("receipt: %+v", receipt)
				}
				k.want(session.Complete, session.Cohere)
				return
			}
			// The worker's client accepts replay_same without a change, and no retry, for a result.
			if receipt.Disposition != rules.ComputeReplay || receipt.Changed {
				t.Fatalf("receipt: %+v", receipt)
			}
			k.wantVendor(session.Soniox)
		})
	}
}

// Admission needs measured speech before the lane may take a chunk, and no request may name the lane.
func TestCohereAdmission(t *testing.T) {
	f := newCohereFixture(t)
	f.pullRoute(rules.Cohere)
	edge := sessionHTTP{cohere: f.gpu.cohere, vendor: make(map[session.Route]sessionVendor)}
	edge.vendor[session.Soniox] = &countingVendor{}
	spans := []session.SpeechSpan{{End: 0.0001}}
	for name, tc := range map[string]struct {
		kind   session.Kind
		route  session.Route
		meta   session.Metadata
		want   session.Route
		silent bool
		reason string
	}{
		"speech":          {session.ExternalUpload, session.Soniox, session.Metadata{Language: "ko", VendorSpans: spans}, session.Cohere, false, ""},
		"no speech":       {session.ExternalUpload, session.Soniox, session.Metadata{Language: "ko"}, "", false, "vendor_spans"},
		"below the floor": {session.ExternalUpload, session.Soniox, session.Metadata{Language: "ko", VendorSpans: spans, VendorSkip: true}, session.Soniox, true, ""},
		"other language":  {session.ExternalUpload, session.Soniox, session.Metadata{Language: "he", VendorSpans: spans}, session.Soniox, false, ""},
		"recording":       {session.NativeRecord, session.Soniox, session.Metadata{Language: "ko", VendorSpans: spans}, session.Soniox, false, ""},
		"named lane":      {session.ExternalUpload, session.Cohere, session.Metadata{Language: "ko", VendorSpans: spans}, "", false, "route"},
		"named fallback":  {session.ExternalUpload, session.Soniox, session.Metadata{Language: "ko", VendorSpans: spans, CohereFallback: session.Modulate}, "", false, "metadata"},
	} {
		t.Run(name, func(t *testing.T) {
			tc.meta.EngineEpoch = 1
			input, _, reason, _ := edge.admissionChunks(t.Context(), "owner", tc.kind,
				[]sessionAudioWire{{Bytes: silentSessionWAV(), Capture: 100, Route: tc.route, Meta: tc.meta}}, session.PlatformFunded)
			if reason != tc.reason {
				t.Fatalf("reason %q", reason)
			}
			if reason != "" {
				return
			}
			var meta session.Metadata
			if err := json.Unmarshal(input[0].Metadata, &meta); err != nil {
				t.Fatal(err)
			}
			if input[0].Route != tc.want || input[0].Silent != tc.silent || (tc.want == session.Cohere) != (meta.CohereFallback == session.Soniox) {
				t.Fatalf("route %s silent %v metadata %s", input[0].Route, input[0].Silent, input[0].Metadata)
			}
		})
	}
}
