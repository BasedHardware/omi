package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	batchComputePath    = "/internal/batch/compute/"
	batchComputeVersion = 1
	batchComputeRecheck = 50 * time.Millisecond
	batchComputeTimeout = 4 * time.Second
)

// The claim transaction applies the duration limit, including frame tolerance.
type batchComputeQueue interface {
	LeaseExternalWithin(ctx context.Context, kinds []string, limit int, maxSeconds float64) ([]queue.Leased, error)
	Tenant(context.Context, string, func(*queue.Scope) error) error
}
type batchComputeEndpoint struct {
	queue     batchComputeQueue
	leases    batch.ExternalLeases
	authorize func(context.Context, queue.Admitting, batch.ExternalLease) (batch.ComputeGrant, error)
	settle    func(context.Context, queue.Admitting, batch.Settlement) (batch.SettlementReceipt, error)
	caller    func(context.Context, string) int
}

func authorizeBatchCompute(validate func(context.Context, string, string) (*idtoken.Payload, error), audience, serviceAccountSubject string) func(context.Context, string) int {
	return func(ctx context.Context, token string) int {
		if audience == "" || serviceAccountSubject == "" {
			return http.StatusForbidden
		}
		payload, err := validate(ctx, token, audience)
		if err != nil || payload == nil ||
			(payload.Issuer != "https://accounts.google.com" && payload.Issuer != "accounts.google.com") {
			return http.StatusUnauthorized
		}
		if payload.Subject != serviceAccountSubject {
			return http.StatusForbidden
		}
		return http.StatusOK
	}
}

func (e batchComputeEndpoint) routes() *http.ServeMux {
	mux := http.NewServeMux()
	add := func(action string, handle http.HandlerFunc) {
		mux.HandleFunc("POST "+batchComputePath+action, e.authenticate(handle))
	}
	add("pull", batchRequest(e.pull))
	add("heartbeat", batchRequest(e.heartbeat))
	add("authorize", batchRequest(e.authorizeLeases))
	add("complete", batchRequest(e.complete))
	add("fail", batchRequest(e.fail))
	add("defer", batchRequest(e.deferWork))
	add("release", batchRequest(e.release))
	return mux
}

func (e batchComputeEndpoint) authenticate(handle http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), batchComputeTimeout)
		defer cancel()
		token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		status := http.StatusUnauthorized
		if ok && token != "" {
			status = e.caller(ctx, token)
		}
		if status != http.StatusOK {
			batchComputeError(w, status)
			return
		}
		handle(w, r.WithContext(ctx))
	}
}

type batchWireVersion struct {
	Version int `json:"version"`
}

func (v batchWireVersion) version() int { return v.Version }

func batchRequest[T any, P interface {
	*T
	version() int
}](handle func(http.ResponseWriter, *http.Request, P)) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 16<<10))
		decoder.DisallowUnknownFields()
		dst := P(new(T))
		if decoder.Decode(dst) != nil || dst.version() != batchComputeVersion ||
			!errors.Is(decoder.Decode(new(any)), io.EOF) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		handle(w, r, dst)
	}
}

func batchComputeError(w http.ResponseWriter, status int) {
	writeBatchCompute(w, status, map[string]any{"version": batchComputeVersion, "error": http.StatusText(status)})
}

func writeBatchCompute(w http.ResponseWriter, status int, value any) {
	body, err := json.Marshal(value)
	if err != nil {
		http.Error(w, "response unavailable", http.StatusServiceUnavailable)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	if _, err := w.Write(body); err != nil {
		return
	}
}

func batchComputeStatus(err error) int {
	switch {
	case errors.Is(err, queue.ErrLease), errors.Is(err, queue.ErrErased), errors.Is(err, queue.ErrAbsent):
		return http.StatusConflict
	}
	return http.StatusServiceUnavailable
}

type batchPullWire struct {
	batchWireVersion
	Limit         int     `json:"limit"`
	BackfillSlots *int    `json:"backfill_slots"`
	MaxSeconds    float64 `json:"max_item_seconds"`
	WaitMS        int     `json:"wait_ms"`
}
type batchIdentityWire struct {
	OwnerID string `json:"owner_id"`
	Epoch   int64  `json:"engine_epoch"`
	Segment string `json:"segment_id"`
	JobKey  string `json:"job_key"`
	Token   string `json:"token"`
}

func (w batchIdentityWire) lease() (batch.ExternalLease, bool) {
	token, err := strconv.ParseInt(w.Token, 10, 64)
	if err != nil || token <= 0 || strconv.FormatInt(token, 10) != w.Token ||
		!batchOpaqueID(w.OwnerID, 256) || !batchOpaqueID(w.Segment, 128) || !batchOpaqueID(w.JobKey, 512) {
		return batch.ExternalLease{}, false
	}
	expected, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: w.OwnerID, Epoch: w.Epoch, SegmentID: w.Segment})
	if err != nil || expected.Key != w.JobKey {
		return batch.ExternalLease{}, false
	}
	return batch.ExternalLease{Key: batch.UnitKey{OwnerID: w.OwnerID, Epoch: w.Epoch, SegmentID: w.Segment}, JobKey: w.JobKey, Token: token}, true
}

func batchOpaqueID(value string, limit int) bool {
	return value != "" && len(value) <= limit && strings.TrimSpace(value) == value && !strings.ContainsAny(value, "/\x00\r\n")
}

type batchObjectWire struct {
	URI        string `json:"uri"`
	Generation int64  `json:"generation"`
}
type batchItemWire struct {
	SegmentID              string          `json:"segment_id"`
	Ordinal                int             `json:"ordinal"`
	CaptureAt              float64         `json:"capture_at"`
	Duration               float64         `json:"duration_seconds"`
	Kind                   rules.UnitKind  `json:"unit_kind"`
	Priority               rules.Priority  `json:"priority"`
	FreshCapture           bool            `json:"fresh_capture"`
	Audio                  batchObjectWire `json:"audio"`
	CustodyDeadline        time.Time       `json:"custody_deadline"`
	ConversationID         string          `json:"conversation_id,omitempty"`
	CaptureSourceID        string          `json:"capture_source_conversation_id,omitempty"`
	PrivacyGeneration      int64           `json:"privacy_generation"`
	TimingStore            string          `json:"timing_store,omitempty"`
	CaptureTimeTrust       string          `json:"capture_time_trust,omitempty"`
	LanguageReceiptEnabled bool            `json:"language_receipt_enabled,omitempty"`
	RequiresAdmission      bool            `json:"requires_compute_admission"`
	Route                  rules.Route     `json:"route"`
	Funding                rules.Funding   `json:"funding"`
	Recognizer             string          `json:"recognizer,omitempty"`
	Language               string          `json:"language,omitempty"`
	RouteReason            string          `json:"route_reason"`
}
type batchLeaseWire struct {
	batchIdentityWire
	Attempt    int           `json:"attempt"`
	LeaseUntil time.Time     `json:"lease_until"`
	Operation  string        `json:"operation"`
	Item       batchItemWire `json:"item"`
}

func wireBatchLease(lease batch.ExternalLease, u batch.Unit) batchLeaseWire {
	item := batchItemWire{
		SegmentID: u.Key.SegmentID, Ordinal: u.Ordinal, CaptureAt: u.Position.CaptureAt,
		Duration: u.DurationSeconds, Kind: u.Kind, Priority: u.Priority, FreshCapture: u.FreshCapture,
		Audio: batchObjectWire(u.Audio), CustodyDeadline: u.CustodyDeadline.UTC(),
		ConversationID: u.TargetConversationID, CaptureSourceID: u.CaptureSourceID, PrivacyGeneration: u.PrivacyGeneration,
		TimingStore: u.TimingStore, LanguageReceiptEnabled: u.LanguageReceiptEnabled, RequiresAdmission: u.RequiresAdmission,
		Route: u.Route, Funding: u.Funding, Recognizer: u.Recognizer, Language: u.Language, RouteReason: u.RouteReason,
	}
	if u.UntrustedCapture {
		item.CaptureTimeTrust = "untrusted"
	}
	return batchLeaseWire{
		batchIdentityWire: batchIdentityWire{lease.Key.OwnerID, lease.Key.Epoch, lease.Key.SegmentID, lease.JobKey, strconv.FormatInt(lease.Token, 10)},
		Attempt:           lease.Attempt, LeaseUntil: lease.LeasedUntil.UTC(), Operation: queue.OperationID(lease.JobKey, batch.StepCompute),
		Item: item,
	}
}

func (e batchComputeEndpoint) pull(w http.ResponseWriter, r *http.Request, body *batchPullWire) {
	if body.Limit < 1 || body.Limit > 32 || body.BackfillSlots == nil || *body.BackfillSlots < 0 ||
		*body.BackfillSlots > body.Limit || body.MaxSeconds <= 0 || body.MaxSeconds > 7200 || body.WaitMS < 0 || body.WaitMS > 1000 {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	request := batch.PullRequest{Limit: body.Limit, BackfillSlots: *body.BackfillSlots,
		MaxItemSeconds: body.MaxSeconds, Wait: time.Duration(body.WaitMS) * time.Millisecond}
	leases, err := e.poll(r.Context(), request)
	if err != nil {
		batchComputeError(w, batchComputeStatus(err))
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": batchComputeVersion, "leases": leases})
}

func (e batchComputeEndpoint) poll(ctx context.Context, request batch.PullRequest) ([]batchLeaseWire, error) {
	if request.Wait == 0 {
		return e.claimPass(ctx, request)
	}
	wait, cancel := context.WithTimeout(ctx, request.Wait)
	defer cancel()
	ticker := time.NewTicker(batchComputeRecheck)
	defer ticker.Stop()
	for wait.Err() == nil {
		leases, err := e.claimPass(wait, request)
		if len(leases) != 0 || (err != nil && wait.Err() == nil) {
			return leases, err
		}
		// No tenant scope or queue transaction is open between claim passes.
		select {
		case <-wait.Done():
		case <-ticker.C:
		}
	}
	return []batchLeaseWire{}, ctx.Err()
}

func (e batchComputeEndpoint) claimPass(ctx context.Context, request batch.PullRequest) ([]batchLeaseWire, error) {
	leases := make([]batchLeaseWire, 0, request.Limit)
	for _, kind := range []batch.Kind{batch.KindComputeFresh, batch.KindComputeRecent, batch.KindComputeDeep} {
		limit := request.Limit - len(leases)
		if kind != batch.KindComputeFresh {
			limit = min(limit, request.BackfillSlots)
		}
		if limit == 0 {
			break
		}
		claims, claimErr := e.queue.LeaseExternalWithin(ctx, []string{string(kind)}, limit, request.MaxItemSeconds+0.5/16000)
		if kind != batch.KindComputeFresh {
			request.BackfillSlots -= len(claims)
		}
		for _, claim := range claims {
			lease, err := e.deliver(ctx, claim)
			switch {
			case err == nil:
				leases = append(leases, lease)
			case batchComputeStatus(err) == http.StatusConflict:
			default:
				claimErr = errors.Join(claimErr, err)
			}
		}
		if claimErr != nil {
			if len(leases) > 0 {
				return leases, nil // Deliver claims already acquired and validated.
			}
			return nil, claimErr
		}
	}
	return leases, nil
}

func (e batchComputeEndpoint) deliver(ctx context.Context, claim queue.Leased) (batchLeaseWire, error) {
	if claim.ReconcileCause != nil {
		return batchLeaseWire{}, queue.ErrState // Reconcile on Go before issuing further GPU work.
	}
	job, err := batch.DecodeJob(claim.Job)
	if err != nil {
		return batchLeaseWire{}, err
	}
	lease := batch.ExternalLease{
		Key:    batch.UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID},
		JobKey: claim.Key, Token: claim.Token, Attempt: claim.Attempts,
	}
	var wire batchLeaseWire
	err = e.queue.Tenant(ctx, job.OwnerID, func(scope *queue.Scope) error {
		a := scope.Admitting()
		state, err := e.leases.InspectExternal(ctx, a, lease)
		if err != nil {
			return err
		}
		if state.CurrentToken != lease.Token || !state.LeaseUntil.After(state.Now) {
			return queue.ErrLease
		}
		if state.Unit.Key != lease.Key {
			return queue.ErrLease
		}
		lease.LeasedUntil = state.LeaseUntil
		wire = wireBatchLease(lease, state.Unit)
		return nil
	})
	return wire, err
}

type batchHeartbeatWire struct {
	batchWireVersion
	batchIdentityWire
}

func (e batchComputeEndpoint) heartbeat(w http.ResponseWriter, r *http.Request, body *batchHeartbeatWire) {
	lease, ok := body.lease()
	if !ok {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	ctx := r.Context()
	err := e.queue.Tenant(ctx, lease.Key.OwnerID, func(scope *queue.Scope) error {
		var err error
		lease, err = e.leases.RenewExternal(ctx, scope.Admitting(), lease)
		return err
	})
	if err != nil {
		batchComputeError(w, batchComputeStatus(err))
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": batchComputeVersion, "lease_until": lease.LeasedUntil.UTC()})
}

type batchAuthorizeWire struct {
	batchWireVersion
	Leases []batchIdentityWire `json:"leases"`
}

func (e batchComputeEndpoint) authorizeLeases(w http.ResponseWriter, r *http.Request, body *batchAuthorizeWire) {
	leases, ok := body.identities()
	if !ok {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	ctx := r.Context()
	allowed, retry, held := []string{}, map[string]float64{}, map[string]string{}
	for _, lease := range leases {
		var grant batch.ComputeGrant
		err := e.queue.Tenant(ctx, lease.Key.OwnerID, func(scope *queue.Scope) error {
			var err error
			grant, err = e.authorize(ctx, scope.Admitting(), lease)
			return err
		})
		if err != nil {
			continue // Missing decisions fail closed. Preserve grants already sealed.
		}
		segment := lease.Key.SegmentID
		if grant.Allowed {
			allowed = append(allowed, segment)
			continue
		}
		if grant.RetryAfter > 0 {
			retry[segment] = grant.RetryAfter.Seconds()
		}
		if grant.Reason != "" {
			held[segment] = grant.Reason
		}
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": batchComputeVersion, "allowed": allowed, "retry_after": retry, "held_reason": held})
}

func (w batchAuthorizeWire) identities() ([]batch.ExternalLease, bool) {
	if len(w.Leases) < 1 || len(w.Leases) > 4 {
		return nil, false
	}
	leases := make([]batch.ExternalLease, 0, len(w.Leases))
	segments := make(map[string]bool, len(w.Leases))
	for _, identity := range w.Leases {
		lease, ok := identity.lease()
		if !ok || segments[identity.Segment] {
			return nil, false
		}
		segments[identity.Segment] = true
		leases = append(leases, lease)
	}
	return leases, true
}

type batchVADWire struct {
	State          string `json:"state"`
	Version        int    `json:"version"`
	SpeechSamples  int64  `json:"speech_samples"`
	CaptureSamples int64  `json:"captured_samples"`
	SampleRateHz   int    `json:"sample_rate_hz"`
	InputURISHA256 string `json:"input_uri_sha256"`
}
type batchResultWire struct {
	Operation string          `json:"operation"`
	Object    batchObjectWire `json:"object"`
	Outcome   rules.Outcome   `json:"outcome"`
	Speech    *float64        `json:"speech_seconds"`
	VAD       *batchVADWire   `json:"worker_vad_receipt"`
	Language  json.RawMessage `json:"language_receipt"` // K6 validates the existing language receipt schema.
	Image     string          `json:"worker_image_digest"`
}
type batchCompleteWire struct {
	batchHeartbeatWire
	Result batchResultWire `json:"result"`
}
type batchFailWire struct {
	batchHeartbeatWire
	Quarantine bool            `json:"quarantine"`
	Padded     string          `json:"padded_retry"`
	Failure    json.RawMessage `json:"worker_failure"` // K6 validates the existing worker failure schema.
	Speech     *float64        `json:"measured_held_vad_speech_seconds"`
	VAD        *batchVADWire   `json:"worker_vad_receipt"`
}
type batchDeferWire struct {
	batchHeartbeatWire
	RetryAfter float64 `json:"retry_after_s"`
	Reason     string  `json:"held_reason"`
	Refused    bool    `json:"admission_refused"`
}

func (e batchComputeEndpoint) complete(w http.ResponseWriter, r *http.Request, body *batchCompleteWire) {
	result := body.Result
	if result.Operation != queue.OperationID(body.JobKey, batch.StepCompute) ||
		result.Object.Generation <= 0 || len(result.Object.URI) > 2048 || !strings.HasPrefix(result.Object.URI, "gs://") {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	e.settleReport(w, r, body.batchIdentityWire, batch.Settlement{Action: rules.ComputeComplete, Result: &batch.ResultReceipt{
		Operation: result.Operation, Object: batch.ObjectRef(result.Object), Outcome: result.Outcome,
		SpeechSeconds: result.Speech, VAD: (*rules.VADReceipt)(result.VAD),
		LanguageReceipt: result.Language, WorkerImageDigest: result.Image,
	}})
}

func (e batchComputeEndpoint) fail(w http.ResponseWriter, r *http.Request, body *batchFailWire) {
	e.settleReport(w, r, body.batchIdentityWire, batch.Settlement{Action: rules.ComputeFail, Evidence: rules.ComputeEvidence{
		Quarantine: body.Quarantine, PaddedRetry: body.Padded, WorkerFailure: body.Failure,
		SpeechSeconds: body.Speech, VAD: (*rules.VADReceipt)(body.VAD),
	}})
}

func (e batchComputeEndpoint) deferWork(w http.ResponseWriter, r *http.Request, body *batchDeferWire) {
	if body.RetryAfter < 0 || body.RetryAfter > 86400 || len(body.Reason) > 64 {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	e.settleReport(w, r, body.batchIdentityWire, batch.Settlement{Action: rules.ComputeDefer,
		RetryAfter: time.Duration(body.RetryAfter * float64(time.Second)), HeldReason: body.Reason, AdmissionRefused: body.Refused})
}

func (e batchComputeEndpoint) release(w http.ResponseWriter, r *http.Request, body *batchHeartbeatWire) {
	e.settleReport(w, r, body.batchIdentityWire, batch.Settlement{Action: rules.ComputeRelease})
}

func (e batchComputeEndpoint) settleReport(w http.ResponseWriter, r *http.Request, identity batchIdentityWire, report batch.Settlement) {
	lease, ok := identity.lease()
	if !ok {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	report.Lease = lease
	ctx := r.Context()
	var receipt batch.SettlementReceipt
	err := e.queue.Tenant(ctx, lease.Key.OwnerID, func(scope *queue.Scope) error {
		var err error
		receipt, err = e.settle(ctx, scope.Admitting(), report)
		return err
	})
	switch {
	case err != nil:
		batchComputeError(w, batchComputeStatus(err))
	case receipt.Disposition == rules.ComputeStale:
		batchComputeError(w, http.StatusConflict)
	default:
		writeBatchCompute(w, http.StatusOK, map[string]any{
			"version": batchComputeVersion, "disposition": receipt.Disposition, "changed": receipt.Changed})
	}
}
