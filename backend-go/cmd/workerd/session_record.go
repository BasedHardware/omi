package main

import (
	"context"
	"errors"
	"log/slog"
	"maps"
	"net/http"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// nativeRecordEnv turns on admission of the native_record and wal session
// kinds. It is closed-valued: unset, empty or "off" keeps the session log on
// external uploads only; "on" admits record kinds.
const nativeRecordEnv = "GO_BATCH_SESSION_NATIVE_RECORD"

// recordHandoffPark is how long a session whose replacement needs a rollover
// stays out of the publish pass before it is tried again.
const recordHandoffPark = 10 * time.Minute

func parseNativeRecord(raw string, set bool) (bool, error) {
	if !set {
		return false, nil
	}
	switch raw {
	case "", "off":
		return false, nil
	case "on":
		return true, nil
	}
	return false, errors.New(nativeRecordEnv + " must be on or off")
}

// sessionRecordWire is the record evidence an admission may carry. Every
// field is optional; an admission naming none is an external upload.
type sessionRecordWire struct {
	Kind         session.Kind          `json:"kind,omitempty"`
	RecordRanges []session.RecordRange `json:"record_ranges,omitempty"`
	Finish       *session.Finish       `json:"finish,omitempty"`
}

// recordDetails validates the record evidence before any store call and
// returns the admitted kind, or the refusal status. Malformed evidence is
// 422 whether or not record kinds are enabled; well-formed record evidence
// is 403 while they are off.
func (w sessionRecordWire) recordDetails(enabled bool, chunks []sessionAudioWire) (session.Kind, int, string) {
	kind, known := w.Kind.Normalize()
	if !known {
		return "", http.StatusUnprocessableEntity, "record_kind"
	}
	if kind == session.ExternalUpload {
		if len(w.RecordRanges) != 0 || w.Finish != nil {
			return "", http.StatusUnprocessableEntity, "record_external_evidence"
		}
		return kind, 0, ""
	}
	if _, ok := rules.MergeRanges(nil, w.RecordRanges); !ok || len(w.RecordRanges) == 0 {
		return "", http.StatusUnprocessableEntity, "record_invalid_ranges"
	}
	if f := w.Finish; f != nil && (kind != session.NativeRecord || !f.Valid() ||
		!slices.ContainsFunc(w.RecordRanges, func(r session.RecordRange) bool { return r.Revision == f.UploadRevision })) {
		return "", http.StatusUnprocessableEntity, "record_invalid_finish"
	}
	if kind == session.NativeRecord && slices.ContainsFunc(chunks, func(c sessionAudioWire) bool {
		return c.Meta.ConversationID == "" || c.Meta.UntrustedCapture
	}) {
		return "", http.StatusUnprocessableEntity, "record_target"
	}
	if !enabled {
		return "", http.StatusForbidden, ""
	}
	return kind, 0, ""
}

// recordPublisher publishes sessions by kind and promotes finished
// recordings. A replacement that needs a rollover is parked rather than
// retried every pass; the next phase hands it to the Python lane.
type recordPublisher struct {
	publicationSchedule
	writer batchconv.RecordWriter
	logger *slog.Logger
	parked map[sessionprivacy.PublicationTarget]time.Time
}

func (p *recordPublisher) sweep(now time.Time) {
	maps.DeleteFunc(p.parked, func(_ sessionprivacy.PublicationTarget, until time.Time) bool {
		return !now.Before(until)
	})
}

func (p *recordPublisher) park(target sessionprivacy.PublicationTarget, now time.Time) {
	p.deferUntil(target, now.Add(recordHandoffPark))
}

func (p *recordPublisher) deferUntil(target sessionprivacy.PublicationTarget, until time.Time) {
	if p.parked == nil {
		p.parked = map[sessionprivacy.PublicationTarget]time.Time{}
	}
	p.parked[target] = until
}

// promote records the promotion of every finished recording whose latest
// revision is published, so it summarizes without the idle wait.
func (s *sessionRuntime) promote(ctx context.Context) error {
	const page = 32
	targets, err := s.store.PromotionTargets(ctx, page, s.promotionAfter)
	if err != nil {
		return err
	}
	var passErr error
	for _, target := range targets {
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		err := s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
			promoted, err := s.store.PromoteFinished(work, scope.Admitting(), target.ID, target.Finish)
			if err == nil && !promoted {
				// Leave the Finish intact. Seek past refused rows even if a whole page is marked.
				s.promotionAfter = target.PromotionCursor
				if s.promotionRetry.IsZero() {
					s.promotionRetry = time.Now().Add(time.Minute)
				}
			}
			return err
		})
		cancel()
		if !errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrAbsent) {
			s.observeStep("promote", err)
			passErr = errors.Join(passErr, err)
		}
	}
	// Never wrap mid-page traversal. Revisit skipped rows after the cooldown
	// with the same live marker, deletion and Finish checks.
	if len(targets) < page && !s.promotionRetry.IsZero() && !time.Now().Before(s.promotionRetry) {
		s.promotionAfter = sessionstore.PromotionCursor{}
		s.promotionRetry = time.Time{}
	}
	return passErr
}

// observeHandoff counts and logs a parked rollover without naming the owner.
func (s *sessionRuntime) observeHandoff() {
	if s.steps != nil {
		s.steps.WithLabelValues("publish", "handoff").Inc()
	}
	if s.records.logger != nil {
		s.records.logger.Warn("native record publication needs a rollover; session parked", "operation", "publish")
	}
}

func (wire sessionAdmissionWire) uploadDetails(enabled bool) (session.UploadDetails, int, string) {
	details := session.UploadDetails{Files: wire.Files, Lane: wire.Lane, Keys: wire.Keys,
		EngineEpoch: wire.Chunks[0].Meta.EngineEpoch, ContentID: wire.ContentID,
		Kind: wire.Kind, RecordRanges: wire.RecordRanges, Finish: wire.Finish}
	if !details.ValidManifest() {
		return session.UploadDetails{}, http.StatusUnprocessableEntity, "manifest_evidence"
	}
	if wire.ContentID != "" && (!sessionstore.ValidKey(session.IdempotencyKey(wire.ContentID)) || len(wire.Keys) == 0) {
		return session.UploadDetails{}, http.StatusUnprocessableEntity, "manifest_content"
	}
	for _, key := range wire.Keys {
		if !sessionstore.ValidKey(key) {
			return session.UploadDetails{}, http.StatusUnprocessableEntity, "manifest_key"
		}
	}
	kind, refusal, detail := wire.recordDetails(enabled, wire.Chunks)
	details.Kind = kind
	return details, refusal, detail
}
