package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The test records the duration predicate and exercises the real PA-2 claims.
// Platform's filtered query is a separate dependency, so all seeded jobs fit.
type testBatchComputeQueue struct {
	*queue.Store
	maxSeconds []float64
}

func (s *testBatchComputeQueue) LeaseExternalWithin(ctx context.Context, kinds []string, limit int, maxSeconds float64) ([]queue.Leased, error) {
	s.maxSeconds = append(s.maxSeconds, maxSeconds)
	return s.LeaseExternal(ctx, kinds, limit)
}

type testBatchComputePort struct {
	store *queue.Store
}

func (p testBatchComputePort) InspectExternal(ctx context.Context, a queue.Admitting, lease batch.ExternalLease) (rules.ComputeInput, error) {
	job, err := p.store.Get(ctx, lease.JobKey)
	if err != nil {
		return rules.ComputeInput{}, err
	}
	now := time.Now()
	return rules.ComputeInput{
		Now: now, LeaseUntil: now.Add(time.Minute), CurrentToken: job.Token,
		Unit: batch.Unit{Key: lease.Key, Position: rules.Position{CaptureAt: 1734000000.0000002},
			Audio: batch.ObjectRef{URI: "gs://synthetic/audio", Generation: 9007199254740993}},
	}, a.Err()
}

func (p testBatchComputePort) RenewExternal(ctx context.Context, a queue.Admitting, lease batch.ExternalLease) (batch.ExternalLease, error) {
	if err := a.Err(); err != nil {
		return batch.ExternalLease{}, err
	}
	err := p.store.RenewExternal(ctx, lease.JobKey, lease.Token)
	lease.LeasedUntil = time.Now().Add(time.Minute)
	return lease, err
}

func (p testBatchComputePort) SettleExternal(ctx context.Context, a queue.Admitting, report batch.Settlement, decision rules.ComputeDecision, outcome queue.Outcome) (batch.SettlementReceipt, error) {
	if err := a.Err(); err != nil {
		return batch.SettlementReceipt{}, err
	}
	err := p.store.SettleExternal(ctx, report.Lease.JobKey, report.Lease.Token, outcome)
	return batch.SettlementReceipt{Disposition: decision.Disposition, Changed: err == nil}, err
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

func queueBatchCompute(t *testing.T) batchComputeEndpoint {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), batch.Declarations()...)
	s := &testBatchComputeQueue{Store: h.Store}
	p := testBatchComputePort{store: h.Store}
	return batchComputeEndpoint{
		queue: s, leases: p,
		caller: func(context.Context, string) int { return http.StatusOK },
		settle: func(ctx context.Context, a queue.Admitting, report batch.Settlement) (batch.SettlementReceipt, error) {
			return p.SettleExternal(ctx, a, report, rules.ComputeDecision{Disposition: rules.ComputeReady},
				queue.Done())
		},
		authorize: func(_ context.Context, a queue.Admitting, lease batch.ExternalLease) (batch.ComputeGrant, error) {
			return batch.ComputeGrant{Allowed: lease.Key.SegmentID == "fresh"}, a.Err()
		},
	}
}

func enqueueBatchCompute(t *testing.T, q batchComputeQueue, kind batch.Kind, segment string) queue.Job {
	t.Helper()
	n, err := batch.NewJob(batch.Job{
		OwnerID: "synthetic-owner", Epoch: 9, SegmentID: segment, Kind: kind, FundingExempt: true,
		AudioDuration: time.Second, CustodyDeadline: time.Now().Add(time.Hour),
	})
	if err != nil {
		t.Fatal(err)
	}
	var job queue.Job
	err = q.Tenant(t.Context(), n.Tenant, func(scope *queue.Scope) error {
		job, _, err = scope.Enqueue(t.Context(), n)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	return job
}

func TestBatchComputeClaimsFreshThenRecentAndReservesSlots(t *testing.T) {
	t.Parallel()
	e := queueBatchCompute(t)
	deep := enqueueBatchCompute(t, e.queue, batch.KindComputeDeep, "deep")
	enqueueBatchCompute(t, e.queue, batch.KindComputeRecent, "recent")
	enqueueBatchCompute(t, e.queue, batch.KindComputeFresh, "fresh")
	w := computeRequest(t, e.routes(), "pull", `{"version":1,"limit":3,"backfill_slots":1,"max_item_seconds":60}`, "token")
	var reply struct {
		batchWireVersion
		Leases []batchLeaseWire `json:"leases"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil || w.Code != http.StatusOK || len(reply.Leases) != 2 {
		t.Fatalf("pull status=%d reply=%s error=%v", w.Code, w.Body, err)
	}
	fresh, recent := reply.Leases[0], reply.Leases[1]
	if fresh.Segment != "fresh" || recent.Segment != "recent" || fresh.Attempt != 1 || recent.Attempt != 1 {
		t.Fatalf("expected fresh and recent first: %+v", reply.Leases)
	}
	if fresh.Item.Audio.Generation != 9007199254740993 || fresh.Item.CaptureAt != 1734000000.0000002 {
		t.Fatalf("lease input lost precision: %+v", fresh.Item)
	}
	store, ok := e.queue.(*testBatchComputeQueue)
	if !ok {
		t.Fatal("expected captured queue calls")
	}
	for _, maxSeconds := range store.maxSeconds {
		if math.Abs(maxSeconds-(60+0.5/16000)) > 1e-12 {
			t.Fatalf("claim cap=%f, missing half-sample tolerance", maxSeconds)
		}
	}
	actual, err := store.Get(t.Context(), deep.Key)
	if err != nil || actual.Attempts != 0 {
		t.Fatalf("deep row used a reserved slot: %+v %v", actual, err)
	}
}

func TestBatchComputeRefusesStaleTokenAndSealsViaScopedPort(t *testing.T) {
	t.Parallel()
	e := queueBatchCompute(t)
	job := enqueueBatchCompute(t, e.queue, batch.KindComputeFresh, "fresh")
	pull := computeRequest(t, e.routes(), "pull", `{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}`, "token")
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
		identity := batchHeartbeatWire{batchWireVersion{1}, batchIdentityWire{job.Tenant, 9, "fresh", job.Key, tc.token}}
		body := computeJSON(t, identity)
		if got := computeRequest(t, e.routes(), "heartbeat", body, "token").Code; got != tc.code {
			t.Fatalf("heartbeat = %d, want %d", got, tc.code)
		}
		if tc.code == http.StatusOK {
			auth := computeJSON(t, batchAuthorizeWire{batchWireVersion{1}, []batchIdentityWire{identity.batchIdentityWire}})
			if got := computeRequest(t, e.routes(), "authorize", auth, "token"); !strings.Contains(got.Body.String(), `"allowed":["fresh"]`) {
				t.Fatalf("authorize did not use scoped port: %s", got.Body)
			}
		}
		result := batchResultWire{Operation: lease.Operation, Object: batchObjectWire{"gs://synthetic/result", 42}, Outcome: rules.Success}
		if got := computeRequest(t, e.routes(), "complete", computeJSON(t, batchCompleteWire{identity, result}), "token").Code; got != tc.code {
			t.Fatalf("complete = %d, want %d", got, tc.code)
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

func TestBatchComputeLongPollExpiresAndRechecks(t *testing.T) {
	t.Parallel()
	e := queueBatchCompute(t)
	store, ok := e.queue.(*testBatchComputeQueue)
	if !ok {
		t.Fatal("expected captured queue calls")
	}
	before := time.Now()
	w := computeRequest(t, e.routes(), "pull", `{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60,"wait_ms":175}`, "token")
	elapsed := time.Since(before)
	if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"leases":[]`) ||
		elapsed < 175*time.Millisecond || elapsed > 2*time.Second || len(store.maxSeconds) < 2 || len(store.maxSeconds) > 4 {
		t.Fatalf("poll status=%d body=%s elapsed=%v checks=%d", w.Code, w.Body, elapsed, len(store.maxSeconds))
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
		`{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}{}`,
	} {
		w := computeRequest(t, e.routes(), "pull", body, "token")
		if w.Code != http.StatusBadRequest {
			data, err := io.ReadAll(w.Body)
			t.Fatalf("status=%d body=%s read=%v", w.Code, data, err)
		}
	}
}
