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

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const batchErasePath = "/internal/v1/batch/erase"

type batchEraseRequest struct {
	Tenant            string `json:"tenant"`
	Scope             string `json:"scope"`
	ConversationID    string `json:"conversation_id,omitempty"`
	UploadID          string `json:"job_id,omitempty"`
	Epoch             int64  `json:"engine_epoch"`
	PrivacyGeneration *int64 `json:"generation"`
}

func (r batchEraseRequest) intent() (batch.EraseScope, error) {
	if r.PrivacyGeneration == nil || r.Scope == batch.EraseAccount {
		return batch.EraseScope{}, batch.ErrEraseScope
	}
	scope := batch.EraseScope{
		Owner: batch.Owner{ID: r.Tenant, Epoch: r.Epoch}, Kind: r.Scope,
		ConversationID: r.ConversationID, UploadID: r.UploadID, PrivacyGeneration: *r.PrivacyGeneration,
	}
	return scope, batch.ValidateEraseScope(scope)
}

type batchEraseEndpoint struct {
	authorize func(context.Context, string) error
	erase     func(context.Context, batch.EraseScope) error
	report    func(error)
}

// RegisterBatchErase installs the dormant K13 route on the internal erase listener.
func RegisterBatchErase(
	mux *http.ServeMux, authorize func(context.Context, string) error, eraser batch.Eraser,
	authority batch.EraseAuthority, journal batch.EraseJournal, report func(error),
) {
	endpoint := batchEraseEndpoint{
		authorize: authorize,
		erase: func(ctx context.Context, scope batch.EraseScope) error {
			return eraser.Erase(ctx, scope, authority, journal)
		},
		report: report,
	}
	mux.HandleFunc("POST "+batchErasePath, endpoint.handle)
}

func (e batchEraseEndpoint) handle(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 6*time.Second)
	defer cancel()
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || token == "" || e.authorize(ctx, token) != nil {
		http.Error(w, "unauthorized", http.StatusUnauthorized)
		return
	}
	scope, err := decodeBatchErase(w, r)
	if err != nil {
		http.Error(w, "invalid erase request", http.StatusBadRequest)
		return
	}
	if err := e.erase(ctx, scope); err != nil {
		e.reject(w, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func decodeBatchErase(w http.ResponseWriter, r *http.Request) (batch.EraseScope, error) {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2048))
	decoder.DisallowUnknownFields()
	var request batchEraseRequest
	if err := decoder.Decode(&request); err != nil {
		return batch.EraseScope{}, batch.ErrEraseScope
	}
	if err := decoder.Decode(new(any)); !errors.Is(err, io.EOF) {
		return batch.EraseScope{}, batch.ErrEraseScope
	}
	return request.intent()
}

func (e batchEraseEndpoint) reject(w http.ResponseWriter, err error) {
	if pending, ok := errors.AsType[*batch.ErasePendingError](err); ok {
		seconds := (pending.RetryAfter + time.Second - 1) / time.Second
		w.Header().Set("Retry-After", strconv.FormatInt(int64(seconds), 10))
		http.Error(w, "erase pending", http.StatusServiceUnavailable)
		return
	}
	if errors.Is(err, batch.ErrEraseAuthority) {
		http.Error(w, "erase intent rejected", http.StatusConflict)
		return
	}
	e.report(err)
	http.Error(w, "erase incomplete", http.StatusServiceUnavailable)
}

// VerifiedBatchAccountErase is the tenant-erase callback after the existing
// endpoint has verified the wipe job, claim, workload identity and deadline.
// The object-first coordinator owns the final queue cascade.
func VerifiedBatchAccountErase(eraser batch.Eraser, journal batch.EraseJournal) func(context.Context, string) error {
	return func(ctx context.Context, tenant string) error {
		scope := batch.EraseScope{Owner: batch.Owner{ID: tenant}, Kind: batch.EraseAccount}
		return eraser.Erase(ctx, scope, verifiedBatchAccount(tenant), journal)
	}
}

type verifiedBatchAccount string

func (grant verifiedBatchAccount) CheckErase(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if scope.Kind != batch.EraseAccount || a.Tenant() != string(grant) || scope.Owner.ID != string(grant) {
		return batch.ErrEraseAuthority
	}
	if err := a.Err(); err != nil {
		return err
	}
	return ctx.Err()
}
