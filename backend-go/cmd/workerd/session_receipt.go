package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// receipt resolves a lost upload response without sealing the epoch or decoding again.
// Only an explicit miss permits fresh admission. Do not return conversation results.
func (s sessionHTTP) receipt(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Epoch   int64  `json:"epoch"`
		Content string `json:"content_id"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&request) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		request.Epoch <= 0 || !sessionstore.ValidKey(session.IdempotencyKey(request.Content)) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	var status *sessionstore.UploadStatus
	err := s.admitUpload(ctx, uid, nil, session.CaptureGap.Seconds(), func() error {
		return s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			a := sc.Admitting()
			handle, err := s.store.ExternalUpload(ctx, a, request.Content, request.Epoch)
			if err != nil || handle == "" {
				return err
			}
			if err = s.store.CheckVendorDeletion(ctx, a, "", handle); err != nil {
				return err
			}
			// A miss sends the phone's retry to admission, which reopens it.
			if reopen, lookupErr := s.store.ReopenableUpload(ctx, a, handle); reopen || lookupErr != nil {
				return lookupErr
			}
			projection, err := s.store.Status(ctx, a, handle)
			if err != nil {
				return err
			}
			projection.Result = nil
			status = &projection
			return a.Err()
		})
	})
	if errors.Is(err, session.ErrDeleted) {
		batchComputeError(w, http.StatusConflict)
		return
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "epoch": request.Epoch, "content_id": request.Content, "receipt": status})
}
