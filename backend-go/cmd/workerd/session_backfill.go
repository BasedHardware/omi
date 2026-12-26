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
		if m.HoldContent != first.HoldContent || m.HoldRelease != first.HoldRelease || m.HoldPeriod != first.HoldPeriod ||
			(m.JournalGeneration == nil) != (first.JournalGeneration == nil) {
			return false
		}
		if !s.validJournal(w, m) || !validHold(w, m) {
			return false
		}
		if (m.JournalGeneration != nil || m.HoldContent != "") && (w.Lane != "backfill" || w.ContentID == "" || m.Fresh) {
			return false
		}
	}
	return true
}

func (s sessionHTTP) validJournal(w sessionAdmissionWire, m session.Metadata) bool {
	if m.JournalGeneration == nil {
		return w.JournalBucket == "" && w.JournalClaim == ""
	}
	g := *m.JournalGeneration
	return g == *w.Chunks[0].Meta.JournalGeneration && g >= 0 && g>>24 == m.PrivacyGeneration &&
		m.ConversationID == "" && m.HoldContent == "" && len(w.JournalClaim) == 32 && w.JournalBucket != "" && w.JournalBucket == s.journalBucket
}

func validHold(w sessionAdmissionWire, m session.Metadata) bool {
	if m.HoldContent == "" {
		return m.HoldRelease == "" && m.HoldPeriod == ""
	}
	_, err := time.Parse("2006-01", m.HoldPeriod)
	return err == nil && m.HoldContent == w.ContentID && (m.HoldRelease == "" || m.HoldRelease == "trial" || m.HoldRelease == "conversion")
}

func (s sessionHTTP) checkClaim(ctx context.Context, wire sessionAdmissionWire, proof sessionOwnerProof) error {
	if len(wire.Chunks) == 0 {
		return nil // only a covered upload sends none, and it is never a journal claim
	}
	generation := wire.Chunks[0].Meta.JournalGeneration
	if generation == nil {
		return nil
	}
	return s.queue.Tenant(ctx, proof.uid, func(sc *queue.Scope) error {
		return s.store.CheckClaim(ctx, sc.Admitting(), *generation, wire.ContentID, wire.JournalClaim, float64(proof.expires.Unix()))
	})
}
