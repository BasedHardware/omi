package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	sessionCancelPath = "/internal/batch/session-cancel"
	// Python waits 15 seconds for the answer.
	sessionCancelTime = 13 * time.Second
)

func validUploadHandle(handle string) bool {
	key, ok := strings.CutPrefix(handle, "bp_go_")
	return ok && sessionstore.ValidKey(session.IdempotencyKey(key))
}

// cancel stops an upload that the proved owner deleted. An unknown handle and another owner's
// answer alike. No answer means that nothing is known, and the caller must ask again.
func (s sessionHTTP) cancel(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Handle string `json:"handle"`
	}
	if !decodeSessionRequest(w, r, &request) || !validUploadHandle(request.Handle) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, stop := context.WithTimeout(r.Context(), sessionCancelTime)
	defer stop()
	var done sessionstore.Cancellation
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) (err error) {
		done, err = s.store.CancelUpload(ctx, sc.Admitting(), request.Handle)
		return err
	})
	if errors.Is(err, queue.ErrErased) {
		// The account's own erasure takes the upload.
		done, err = sessionstore.Cancellation{Outcome: sessionstore.CancelAbsent}, nil
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{
		"version": 1, "outcome": done.Outcome, "erased": done.Erased, "conversation_ids": append([]string{}, done.Conversations...),
	})
}
