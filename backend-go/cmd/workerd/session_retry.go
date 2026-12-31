package main

import (
	"context"
	"errors"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const sessionRetryPath = "/internal/batch/session-retry"

func (s sessionHTTP) retry(w http.ResponseWriter, r *http.Request, uid string) {
	var wire struct {
		Conversation string `json:"conversation_id"`
	}
	if !decodeSessionRequest(w, r, &wire) || !batchOpaqueID(wire.Conversation, 256) {
		batchComputeError(w, 422)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		return s.store.OwnerRetried(ctx, sc.Admitting(), wire.Conversation, s.retrySeconds, s.retryWriter)
	})
	switch {
	case errors.Is(err, queue.ErrErased), errors.Is(err, session.ErrDeleted):
		batchComputeError(w, 404)
	case errors.Is(err, sessionstore.ErrRetryRefused), errors.Is(err, sessionstore.ErrRetryCap):
		code := "audio_unavailable"
		if errors.Is(err, sessionstore.ErrRetryCap) {
			code = "retry_cap"
		}
		writeBatchCompute(w, 409, map[string]any{"code": code})
	case err != nil:
		batchComputeError(w, 503)
	default:
		writeBatchCompute(w, 200, map[string]any{"version": 1, "home_step": "transcribing"})
	}
}

func (s sessionHTTP) mountRetry(mux interface{ Handle(string, http.Handler) }) {
	if s.retryEnabled {
		mux.Handle("POST "+sessionRetryPath, s.auth(s.retry))
	}
}
