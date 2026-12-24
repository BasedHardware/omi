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

const (
	sessionPiecesPath = "/internal/batch/session-pieces"
	// Python reads at most 64 KiB of a page, and a piece takes about 150 bytes.
	sessionPiecesPage = 256
	// The longest stretch one question may cover.
	sessionPiecesSeconds = 7 * 24 * 3600
)

type sessionPiecesWire struct {
	Conversation string                 `json:"conversation_id"`
	Source       string                 `json:"source"`
	Device       string                 `json:"client_device_id"`
	Start        float64                `json:"start"`
	End          float64                `json:"end"`
	After        session.IdempotencyKey `json:"after"`
}

func (wire sessionPiecesWire) valid() bool {
	return batchOpaqueID(wire.Conversation, 256) && len(wire.Source) <= 128 && len(wire.Device) <= 256 &&
		wire.Start > 0 && wire.End > wire.Start && wire.End-wire.Start <= sessionPiecesSeconds && wire.End < 1e11 &&
		(wire.After == "" || sessionstore.ValidKey(wire.After))
}

// pieces lists what this service holds of one recording's audio: when, and whether it was heard. It
// changes nothing and carries neither words nor audio.
func (s sessionHTTP) pieces(w http.ResponseWriter, r *http.Request, uid string) {
	var wire sessionPiecesWire
	if !decodeSessionRequest(w, r, &wire) || !wire.valid() {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	window := sessionstore.PieceWindow{Conversation: wire.Conversation, Source: wire.Source, Device: wire.Device, Start: wire.Start, End: wire.End}
	found := []sessionstore.Piece{}
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		page, err := s.store.Pieces(ctx, sc.Admitting(), window, wire.After, sessionPiecesPage+1)
		found = append(found, page...)
		return err
	})
	if errors.Is(err, queue.ErrErased) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "gone": true})
		return
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	more := len(found) > sessionPiecesPage
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "pieces": found[:min(len(found), sessionPiecesPage)], "more": more})
}
