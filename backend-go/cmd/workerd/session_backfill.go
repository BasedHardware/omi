package main

import (
	"context"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (s sessionHTTP) backfill(w http.ResponseWriter, r *http.Request, uid string) {
	content := r.PathValue("content")
	if !sessionstore.ValidKey(session.IdempotencyKey(content)) {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	var row sessionstore.BackfillReceipt
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		row, err = s.store.Backfill(ctx, sc.Admitting(), content)
		return err
	})
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, row)
}

func (s sessionHTTP) validBackfill(w sessionAdmissionWire) bool {
	first := w.Chunks[0].Meta
	for _, c := range w.Chunks {
		m := c.Meta
		if m.HoldContent != first.HoldContent || m.HoldRelease != first.HoldRelease || m.HoldPeriod != first.HoldPeriod {
			return false
		}
		if m.JournalGeneration != nil || !validHold(w, m) {
			return false
		}
		if m.HoldContent != "" && (w.Lane != "backfill" || w.ContentID == "" || m.Fresh) {
			return false
		}
	}
	return true
}

func validHold(w sessionAdmissionWire, m session.Metadata) bool {
	if m.HoldContent == "" {
		return m.HoldRelease == "" && m.HoldPeriod == ""
	}
	_, err := time.Parse("2006-01", m.HoldPeriod)
	return err == nil && m.HoldContent == w.ContentID && (m.HoldRelease == "" || m.HoldRelease == "trial" || m.HoldRelease == "conversion")
}

func (s sessionHTTP) closeBackfill(w http.ResponseWriter, r *http.Request, uid string) {
	content, handle := r.PathValue("content"), r.PathValue("handle")
	if !sessionstore.ValidBackfillAttempt(content, handle) {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	var closed bool
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		closed, err = s.store.CloseBackfill(ctx, sc.Admitting(), content, handle)
		return err
	})
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"schema": "backfill_close.v1", "content_id": content, "job_id": handle, "closed": closed})
}
