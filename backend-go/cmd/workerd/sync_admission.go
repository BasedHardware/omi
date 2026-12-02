package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const syncAdmissionPath = "/internal/finalization/sync-admission"
const syncHandbackPath = "/internal/finalization/sync-handback"
const syncRedrivePath = "/internal/finalization/sync-redrive"

type syncAdmissionRequest struct {
	Owner          string `json:"owner"`
	Conversation   string `json:"conversation"`
	PendingEpoch   int64  `json:"pending_epoch,omitempty"`
	SourceRevision int64  `json:"source_revision,omitempty"`
}

type syncAdmissionResponse struct {
	JobID    string `json:"job_id"`
	Revision int64  `json:"revision"`
	Epoch    int64  `json:"epoch"`
}

type syncAdmissionEndpoint struct {
	audience, caller string
	validate         func(context.Context, string, string) (*idtoken.Payload, error)
	family           *finalization.Service
}

// recoverCustody is registered only while this runtime has Go admission closed.
func (h syncAdmissionEndpoint) recoverCustody(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 4*time.Second)
	defer cancel()
	if !authorizedWorkerCaller(ctx, r.Header.Get("Authorization"), h.audience, h.caller, h.validate) {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	var req struct {
		syncAdmissionRequest
		Revision   int64 `json:"revision"`
		Epoch      int64 `json:"epoch"`
		QueueEpoch int64 `json:"queue_epoch"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2048))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&req); err != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		!validStatusID(req.Owner) || !validStatusID(req.Conversation) || req.Revision <= 0 || req.Epoch <= 0 {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	ref := finalization.Ref{Owner: req.Owner, ID: req.Conversation}
	var err error
	switch {
	case r.URL.Path == syncHandbackPath && req.QueueEpoch == 0:
		err = h.family.HandbackCompletedSync(ctx, ref, req.Revision, req.Epoch)
	case r.URL.Path == syncHandbackPath && req.QueueEpoch > 0:
		err = h.family.HandbackInterruptedSync(ctx, ref, req.Revision, req.Epoch, req.QueueEpoch)
	case r.URL.Path == syncRedrivePath && req.QueueEpoch > 0:
		err = h.family.RedriveFoldedSync(ctx, ref, req.Revision, req.Epoch, req.QueueEpoch)
	default:
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	switch {
	case err == nil:
		w.WriteHeader(http.StatusNoContent)
	case errors.Is(err, finalization.ErrInvalid):
		w.WriteHeader(http.StatusBadRequest)
	case errors.Is(err, finalization.ErrStale), errors.Is(err, queue.ErrState), errors.Is(err, queue.ErrErased), errors.Is(err, queue.ErrAbsent):
		w.WriteHeader(http.StatusConflict)
	default:
		w.WriteHeader(http.StatusServiceUnavailable)
	}
}

func (h syncAdmissionEndpoint) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 4*time.Second)
	defer cancel()
	if !authorizedWorkerCaller(ctx, r.Header.Get("Authorization"), h.audience, h.caller, h.validate) {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	var req syncAdmissionRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2048))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&req); err != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		!validStatusID(req.Owner) || !validStatusID(req.Conversation) || req.PendingEpoch <= 0 {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	intent, err := h.family.Admit(ctx, finalization.AdmissionRequest{
		Ref: finalization.Ref{Owner: req.Owner, ID: req.Conversation}, Trigger: rules.SyncUpdate,
		RequiresDispatch: true, DispatchAvailable: true, PendingOwnerEpoch: req.PendingEpoch,
		ExpectedSourceRevision: req.SourceRevision,
	})
	switch {
	case errors.Is(err, queue.ErrErased), errors.Is(err, finalization.ErrStale):
		w.WriteHeader(http.StatusConflict)
	case errors.Is(err, finalizationdocs.ErrFoldedSize):
		w.WriteHeader(http.StatusUnprocessableEntity)
	case err != nil:
		w.WriteHeader(http.StatusServiceUnavailable)
	case intent.JobID == "":
		w.WriteHeader(http.StatusNoContent)
	default:
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(syncAdmissionResponse{JobID: intent.JobID, Revision: intent.Revision, Epoch: intent.OwnerEpoch}); err != nil {
			return
		}
	}
}
