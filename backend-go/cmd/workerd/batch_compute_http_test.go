package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type seededGPU struct {
	sessionGPU
	captureOrigin float64
}

func computeRequest(t *testing.T, h http.Handler, action, body, token string) *httptest.ResponseRecorder {
	t.Helper()
	request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, batchComputePath+action, strings.NewReader(body))
	if token != "" {
		request.Header.Set("Authorization", "Bearer "+token)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, request)
	return w
}

func packedCompute(t *testing.T) (*seededGPU, http.Handler) {
	t.Helper()
	store, _, _, q := openSessionHTTPTestStores(t)
	gpu := &seededGPU{captureOrigin: float64(time.Now().Unix() - 300)}
	gpu.sessionGPU = sessionGPU{queue: q, store: store, lease: time.Minute}
	e := batchComputeEndpoint{compute: gpu, caller: func(context.Context, string) int { return http.StatusOK }}
	return gpu, e.routes()
}

func seedGPU(t *testing.T, g *seededGPU, capture, duration float64, fresh bool) string {
	t.Helper()
	const uid = "synthetic-owner"
	capture += g.captureOrigin
	key := session.Key(uid, capture, sha256.Sum256([]byte("clip")))
	metadata := computeJSON(t, session.Metadata{Fresh: fresh, EngineEpoch: 9})
	err := g.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		_, _, err := g.store.Admit(t.Context(), sc.Admitting(), session.Chunk{UID: uid, Key: key, CaptureStart: capture, CaptureEnd: capture + duration,
			State: session.Pending, Route: session.GPU, Metadata: json.RawMessage(metadata), Object: session.ObjectRef{URI: "gs://synthetic/audio", Generation: 9007199254740993}})
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	return string(key)
}

func TestBatchComputeClaimsFreshThenBackfillAndReservesSlots(t *testing.T) {
	t.Parallel()
	g, h := packedCompute(t)
	const capture = 150.0000002
	first := seedGPU(t, g, capture-140, 60, false)
	second := seedGPU(t, g, capture-70, 60, false)
	fresh := seedGPU(t, g, capture, 60+0.4/16000, true)
	seedGPU(t, g, capture+70, 60+0.6/16000, true)
	pull := func(slots int, want string) {
		t.Helper()
		w := computeRequest(t, h, "pull", computeJSON(t, batchPullWire{batchWireVersion: batchWireVersion{1}, Limit: 3, BackfillSlots: &slots, MaxSeconds: 60}), "token")
		var reply struct {
			Leases []batchLeaseWire `json:"leases"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil || w.Code != http.StatusOK {
			t.Fatalf("pull %d: %s %v", w.Code, w.Body, err)
		}
		if want == "" && reply.Leases != nil && len(reply.Leases) == 0 {
			return
		}
		if len(reply.Leases) != 1 || reply.Leases[0].Segment != want || reply.Leases[0].Attempt != 1 {
			t.Fatalf("want %q on first attempt, got %+v", want, reply.Leases)
		}
		item := reply.Leases[0].Item
		if item.Audio.Generation != 9007199254740993 || want == fresh && item.CaptureAt != g.captureOrigin+capture {
			t.Fatalf("lease lost precision: %+v", item)
		}
	}
	pull(1, fresh)
	pull(0, "")
	pull(1, first)
	pull(1, second)
}

func TestBatchComputeRefusesStaleTokenAndSealsViaScopedPort(t *testing.T) {
	t.Parallel()
	g, h := packedCompute(t)
	segment := seedGPU(t, g, 100, 1, true)
	pull := computeRequest(t, h, "pull", `{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}`, "token")
	var reply struct {
		Leases []batchLeaseWire `json:"leases"`
	}
	if err := json.Unmarshal(pull.Body.Bytes(), &reply); err != nil || len(reply.Leases) != 1 {
		t.Fatalf("pull status=%d reply=%s error=%v", pull.Code, pull.Body, err)
	}
	lease := reply.Leases[0]
	old, err := strconv.ParseInt(lease.Token, 10, 64)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		token string
		code  int
	}{{strconv.FormatInt(old+1, 10), http.StatusConflict}, {lease.Token, http.StatusOK}, {lease.Token, http.StatusConflict}} {
		identity := batchHeartbeatWire{batchWireVersion{1}, batchIdentityWire{"synthetic-owner", 9, segment, lease.JobKey, tc.token}}
		body := computeJSON(t, identity)
		if got := computeRequest(t, h, "heartbeat", body, "token").Code; got != tc.code {
			t.Fatalf("heartbeat = %d, want %d", got, tc.code)
		}
		if tc.code == http.StatusOK {
			auth := computeJSON(t, batchAuthorizeWire{batchWireVersion{1}, []batchIdentityWire{identity.batchIdentityWire}})
			if got := computeRequest(t, h, "authorize", auth, "token"); !strings.Contains(got.Body.String(), `"allowed":["`+segment+`"]`) {
				t.Fatalf("authorize did not use scoped port: %s", got.Body)
			}
		}
		if got := computeRequest(t, h, "release", body, "token").Code; got != tc.code {
			t.Fatalf("release = %d, want %d", got, tc.code)
		}
		// A released grant has no durable transcript, even with the original token.
		result := batchResultWire{Operation: lease.Operation, Object: batchObjectWire{"gs://synthetic/result", 42}, Outcome: rules.Success}
		got := computeRequest(t, h, "complete", computeJSON(t, batchCompleteWire{identity, result}), "token")
		if got.Code != http.StatusConflict {
			t.Fatalf("completion after release: %d %s", got.Code, got.Body)
		}
	}
}

func computeJSON(t *testing.T, body any) string {
	t.Helper()
	data, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

// TestBatchComputeLongPollWaitsOnTheRealQueue checks no upper bound: a loaded machine may answer late, never early.
func TestBatchComputeLongPollWaitsOnTheRealQueue(t *testing.T) {
	t.Parallel()
	_, h := packedCompute(t)
	before := time.Now()
	w := computeRequest(t, h, "pull", `{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"wait_ms":175}`, "token")
	if elapsed := time.Since(before); w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"leases":[]`) ||
		elapsed < 175*time.Millisecond {
		t.Fatalf("poll status=%d body=%s elapsed=%v", w.Code, w.Body, elapsed)
	}
}

// emptyQueue records when each claim pass starts and finds no work. Its first pass takes
// stall and, like a real claim, reports the wait running out during the pass.
type emptyQueue struct {
	batchGPUCompute
	stall  time.Duration
	began  time.Time
	passes []time.Duration
}

func (q *emptyQueue) Pull(ctx context.Context, _ batch.PullRequest) ([]batchLeaseWire, error) {
	q.passes = append(q.passes, time.Since(q.began))
	if len(q.passes) == 1 && q.stall > 0 {
		time.Sleep(q.stall)
	}
	return []batchLeaseWire{}, ctx.Err()
}

// TestBatchComputeLongPoll runs on a virtual clock, so a loaded machine cannot change the
// passes. A pass the wait cut short examined nothing, so the poll must look once more.
func TestBatchComputeLongPoll(t *testing.T) {
	t.Parallel()
	const ms = time.Millisecond
	for name, tc := range map[string]struct {
		wait    int
		stall   time.Duration
		passes  []time.Duration
		elapsed time.Duration
	}{
		"rechecks until the wait expires":            {175, 0, []time.Duration{0, 50 * ms, 100 * ms, 150 * ms}, 175 * ms},
		"looks again after a pass outlives the wait": {100, 150 * ms, []time.Duration{0, 150 * ms}, 150 * ms},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			synctest.Test(t, func(t *testing.T) {
				q := &emptyQueue{stall: tc.stall, began: time.Now()}
				e := batchComputeEndpoint{compute: q, caller: func(context.Context, string) int { return http.StatusOK }}
				w := computeRequest(t, e.routes(), "pull", fmt.Sprintf(
					`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"wait_ms":%d}`, tc.wait), "token")
				if elapsed := time.Since(q.began); w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"leases":[]`) ||
					elapsed != tc.elapsed || !slices.Equal(q.passes, tc.passes) {
					t.Fatalf("poll status=%d body=%s elapsed=%v passes=%v", w.Code, w.Body, elapsed, q.passes)
				}
			})
		})
	}
}

func TestBatchComputeValidatesOIDCAudienceAndCallerBeforeDecoding(t *testing.T) {
	t.Parallel()
	const accountSubject = "123456789012345678901"
	validate := func(_ context.Context, token, audience string) (*idtoken.Payload, error) {
		if audience != "gpu-batch" || token == "bad-audience" {
			return nil, errors.New("invalid audience")
		}
		issuer := "https://accounts.google.com"
		if token == "wrong-issuer" {
			issuer, token = "https://issuer.invalid", accountSubject
		}
		return &idtoken.Payload{Issuer: issuer, Subject: token}, nil
	}
	e := batchComputeEndpoint{caller: authorizeBatchCompute(validate, "gpu-batch", accountSubject)}
	for _, tc := range []struct {
		token string
		code  int
	}{
		{"", http.StatusUnauthorized},
		{"bad-audience", http.StatusUnauthorized},
		{"wrong-issuer", http.StatusUnauthorized},
		{"wrong-caller", http.StatusForbidden},
		{accountSubject, http.StatusBadRequest},
	} {
		w := computeRequest(t, e.routes(), "pull", `{"version":1,"unknown":true}`, tc.token)
		if w.Code != tc.code {
			t.Fatalf("status=%d want %d, body=%s", w.Code, tc.code, w.Body)
		}
	}
}

func TestBatchComputeRejectsUnknownVersionAndOversizedPoll(t *testing.T) {
	t.Parallel()
	e := batchComputeEndpoint{caller: func(context.Context, string) int { return http.StatusOK }}
	for _, body := range []string{
		`{"version":2,"limit":1,"backfill_slots":0,"max_item_seconds":60}`,
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"wait_ms":1001}`,
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"route":"soniox"}`,
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}{}`,
	} {
		w := computeRequest(t, e.routes(), "pull", body, "token")
		if w.Code != http.StatusBadRequest {
			data, err := io.ReadAll(w.Body)
			t.Fatalf("status=%d body=%s read=%v", w.Code, data, err)
		}
	}
}

type invalidComputePort struct{ sessionGPU }

func (invalidComputePort) Settle(context.Context, batch.Settlement) (batch.SettlementReceipt, error) {
	return batch.SettlementReceipt{}, session.ErrInvalid
}

func TestBatchComputeMapsSemanticReportFailureTo422(t *testing.T) {
	t.Parallel()
	e := batchComputeEndpoint{compute: invalidComputePort{}, caller: func(context.Context, string) int { return http.StatusOK }}
	job, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: "synthetic-owner", Epoch: 1, SegmentID: "synthetic"})
	if err != nil {
		t.Fatal(err)
	}
	identity := batchHeartbeatWire{batchWireVersion{1}, batchIdentityWire{job.Tenant, 1, job.Subject, job.Key, "1"}}
	result := batchResultWire{Operation: queue.OperationID(job.Key, batch.StepCompute),
		Object: batchObjectWire{"gs://synthetic/result", 1}, Outcome: rules.Success}
	got := computeRequest(t, e.routes(), "complete", computeJSON(t, batchCompleteWire{identity, result}), "token")
	if got.Code != http.StatusUnprocessableEntity {
		t.Fatalf("status=%d, want 422", got.Code)
	}
}

type failureRecorder struct {
	sessionGPU
	reports []batch.Settlement
}

func (p *failureRecorder) Settle(_ context.Context, report batch.Settlement) (batch.SettlementReceipt, error) {
	p.reports = append(p.reports, report)
	return batch.SettlementReceipt{Disposition: rules.ComputeRetry, Changed: true}, nil
}

func TestBatchFailureEvidenceBeforeSettlement(t *testing.T) {
	t.Parallel()
	port := &failureRecorder{}
	e := batchComputeEndpoint{compute: port, caller: func(context.Context, string) int { return http.StatusOK }}
	job, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: "owner", Epoch: 1, SegmentID: "unit"})
	if err != nil {
		t.Fatal(err)
	}
	body := batchFailWire{batchHeartbeatWire: batchHeartbeatWire{batchWireVersion{1}, batchIdentityWire{"owner", 1, "unit", job.Key, "1"}}}
	for _, raw := range []string{`{}`, `{"stage":"fetch_decode","reason":"invalid"}`} {
		body.Failure = json.RawMessage(raw)
		if got := computeRequest(t, e.routes(), "fail", computeJSON(t, body), "token"); got.Code != http.StatusUnprocessableEntity || len(port.reports) != 0 {
			t.Errorf("invalid failure reached settlement, status %d", got.Code)
		}
	}
	port.reports = nil
	body.Failure = json.RawMessage("null")
	got := computeRequest(t, e.routes(), "fail", computeJSON(t, body), "token")
	if got.Code != http.StatusOK || len(port.reports) != 1 || port.reports[0].Evidence.WorkerFailure != nil {
		t.Fatal("null worker failure must reach settlement as absent")
	}
	body.Failure = json.RawMessage(`{"stage":"fetch_decode","reason":"staged_audio_invalid"}`)
	got = computeRequest(t, e.routes(), "fail", computeJSON(t, body), "token")
	if got.Code != http.StatusOK || len(port.reports) != 2 || string(port.reports[1].Evidence.WorkerFailure) != string(body.Failure) {
		t.Fatal("valid worker failure must reach settlement unchanged")
	}
}

type nilPullCompute struct{ sessionGPU }

func (nilPullCompute) Pull(context.Context, batch.PullRequest) ([]batchLeaseWire, error) {
	return nil, nil
}

func TestBatchComputeEmptyPullReturnsJSONArray(t *testing.T) {
	t.Parallel()
	g, h := packedCompute(t)
	leases, err := g.Pull(t.Context(), batch.PullRequest{Route: rules.Parakeet, Limit: 1, MaxItemSeconds: 60})
	if err != nil || leases == nil || len(leases) != 0 {
		t.Fatalf("empty sessionGPU.Pull = (%#v, %v), want non-nil empty slice", leases, err)
	}
	for _, body := range []string{
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}`,
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"route":"cohere"}`,
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"wait_ms":10}`,
	} {
		w := computeRequest(t, h, "pull", body, "token")
		if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"leases":[]`) {
			t.Fatalf("empty pull %s => status=%d body=%s, want 200 with \"leases\":[]", body, w.Code, w.Body.String())
		}
	}
	nilEndpoint := batchComputeEndpoint{compute: nilPullCompute{}, caller: func(context.Context, string) int { return http.StatusOK }}
	w := computeRequest(t, nilEndpoint.routes(), "pull", `{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}`, "token")
	if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"leases":[]`) {
		t.Fatalf("nil Pull slice => status=%d body=%s, want 200 with \"leases\":[]", w.Code, w.Body.String())
	}
}
