package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"log/slog"
	"net/http"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const summaryDeliveryPath = "/internal/batch/session-summary-delivery"

// The optional Downward API volume projects the monitored image label at startup.
func readSummaryRevision(projection fs.FS, logger *slog.Logger) string {
	revision, err := fs.ReadFile(projection, "revision")
	if errors.Is(err, fs.ErrNotExist) {
		return ""
	}
	if err != nil || !regexp.MustCompile(`^[0-9a-f]{40}$`).Match(revision) {
		logger.Warn("summary cohort disabled: invalid or unreadable workerd revision")
		return ""
	}
	return string(revision)
}

// A committed delivery can bring forward verification of existing words.
// It never creates a session or attests that the card covers the latest revision.
func (s sessionHTTP) summaryDelivery(w http.ResponseWriter, r *http.Request, uid string) {
	var body struct {
		Session      string    `json:"session_id"`
		Conversation string    `json:"conversation_id"`
		Committed    time.Time `json:"committed_at"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&body) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		!batchOpaqueID(body.Session, 128) || !batchOpaqueID(body.Conversation, 256) || body.Committed.IsZero() {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	if s.store.SummaryRevision == "" {
		batchComputeError(w, http.StatusNotFound)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), time.Second)
	defer cancel()
	var recorded bool
	err := s.admitUpload(ctx, uid, nil, session.CaptureGap.Seconds(), func() error {
		return s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			var err error
			recorded, err = s.store.RecordSummaryDelivery(ctx, sc.Admitting(), body.Session, body.Conversation, body.Committed)
			if err == nil && recorded && s.recordingSeal {
				// A lost hint is harmless. The ordinary deadline remains durable.
				if wakeErr := s.store.WakeRecording(ctx, sc.Admitting(), body.Session, body.Conversation, body.Committed); wakeErr != nil {
					slog.Warn("recording wake failed, retaining scheduled retry")
				}
			}
			return err
		})
	})
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]bool{"recorded": recorded})
}
