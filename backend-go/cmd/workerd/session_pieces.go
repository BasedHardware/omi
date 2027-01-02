package main

import (
	"context"
	"errors"
	"net/http"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	sessionPiecesPath = "/internal/batch/session-pieces"
	// Python reads at most 64 KiB of an answer, and a piece takes about 150 bytes.
	sessionPiecesLimit = 256
	// The longest stretch one question may cover.
	sessionPiecesSeconds = 24 * 3600
)

type sessionPiecesWire struct {
	Conversation string  `json:"conversation_id"`
	Source       string  `json:"source"`
	Device       string  `json:"client_device_id"`
	Start        float64 `json:"start"`
	End          float64 `json:"end"`
}

func (wire sessionPiecesWire) valid() bool {
	return batchOpaqueID(wire.Conversation, 256) && len(wire.Source) <= 128 && len(wire.Device) <= 256 &&
		wire.Start > 0 && wire.End > wire.Start && wire.End-wire.Start <= sessionPiecesSeconds && wire.End < 1e11
}

// newPiecesTimes shows what a question costs, the wait for a connection included.
func newPiecesTimes(registry *prometheus.Registry) func(time.Duration) {
	seconds := prometheus.NewHistogram(prometheus.HistogramOpts{Name: "omi_session_pieces_seconds",
		Help:    "Seconds that one question about a recording's pieces spent on Postgres.",
		Buckets: []float64{0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 1, 10}})
	registry.MustRegister(seconds)
	return func(took time.Duration) { seconds.Observe(took.Seconds()) }
}

// pieces lists what this service holds of one recording's audio: when, and whether it was heard. It
// changes nothing and carries neither words nor audio. All of one answer is as of one moment; there are no
// pages, because a piece admitted between two pages could be missed.
func (s sessionHTTP) pieces(w http.ResponseWriter, r *http.Request, uid string) {
	var wire sessionPiecesWire
	if !decodeSessionRequest(w, r, &wire) || !wire.valid() {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	window := sessionstore.PieceWindow{Conversation: wire.Conversation, Source: wire.Source, Device: wire.Device, Start: wire.Start, End: wire.End}
	var found []sessionstore.Piece
	var whole bool
	began := time.Now()
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) (err error) {
		found, whole, err = s.store.Pieces(ctx, sc.Admitting(), window, sessionPiecesLimit, func(c session.Chunk) bool {
			return batchconv.CheckResult(c) == nil
		})
		return err
	})
	if s.observePieces != nil {
		s.observePieces(time.Since(began))
	}
	if errors.Is(err, queue.ErrErased) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "gone": true})
		return
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	if !whole {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "too_many": true})
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "pieces": found})
}
