package main

import (
	"context"
	"math"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const sessionRepeatsPath = "/internal/batch/session-repeats"

// repeats lists the proved owner's held chunks that a decoded unit may repeat
// (SCA-10803): two indexed reads, no audio and no write. The edge compares the
// samples itself and admits everything it cannot prove identical. A retry gets
// its own receipt's pieces instead, and is cut by those.
func (s sessionHTTP) repeats(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Epoch      int64   `json:"epoch"`
		Generation int64   `json:"privacy_generation"`
		Source     string  `json:"source"`
		Device     string  `json:"client_device_id"`
		Locked     bool    `json:"is_locked"`
		Start      float64 `json:"capture_start"`
		End        float64 `json:"capture_end"`
		ContentID  string  `json:"content_id"`
	}
	if !decodeSessionRequest(w, r, &request) || request.Epoch <= 0 || request.Generation < 0 ||
		len(request.Device) > 256 || len(request.Source) > 64 ||
		!sessionstore.ValidKey(session.IdempotencyKey(request.ContentID)) ||
		!(request.End > request.Start && request.End-request.Start <= 7200) ||
		math.Abs(request.Start) >= 1e11 || math.Abs(request.End) >= 1e11 {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	var receipt *sessionstore.RepeatReceipt
	chunks := []sessionstore.RepeatChunk{}
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		receipt, err = s.store.RepeatReceipt(ctx, sc.Admitting(), request.ContentID, request.Epoch)
		if err != nil || receipt != nil || request.Device == "" { // Without a device nothing is comparable.
			return err
		}
		chunks, err = s.store.RepeatCandidates(ctx, sc.Admitting(), sessionstore.RepeatQuery{
			Epoch: request.Epoch, Generation: request.Generation, Source: request.Source, Device: request.Device,
			Locked: request.Locked, Start: request.Start, End: request.End})
		return err
	})
	if err != nil {
		// An erased owner holds nothing to repeat; the edge then sends its audio.
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "chunks": chunks, "receipt": receipt})
}
