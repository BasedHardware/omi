package main

import (
	"context"
	"crypto/rand"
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
	Source       *recordSource         `json:"record_source,omitempty"`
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
	parked map[sessionprivacy.PublicationTarget]publicationHold
}

// publicationHold is what this replica remembers of a session's last failed
// attempt. New text ends it, except that it cannot avoid a handoff or make an
// oversized transcript smaller.
type publicationHold struct {
	until    time.Time
	revision int64
	failures int
	handoff  bool
	size     bool
}

// sweep forgets sessions that stopped being offered, such as erased ones. A
// session waiting for its turn keeps its failure count.
func (p *recordPublisher) sweep(now time.Time) {
	maps.DeleteFunc(p.parked, func(_ sessionprivacy.PublicationTarget, hold publicationHold) bool {
		return now.Sub(hold.until) > publicationForget
	})
}

func (p *recordPublisher) hold(row sessionprivacy.PublicationCandidate) (publicationHold, bool) {
	hold, ok := p.parked[row.PublicationTarget]
	return hold, ok && (hold.handoff || hold.size || hold.revision == row.Revision)
}

func (p *recordPublisher) park(row sessionprivacy.PublicationCandidate, now time.Time) {
	p.set(row, publicationHold{until: now.Add(recordHandoffPark), handoff: true})
}

func (p *recordPublisher) failed(row sessionprivacy.PublicationCandidate, err error, now time.Time) {
	failures := 1
	if prior, held := p.hold(row); held {
		failures += prior.failures
	}
	delay := publicationSpread(row.PublicationTarget, publicationDelay(err, now.Sub(row.Since), failures))
	p.set(row, publicationHold{until: now.Add(delay),
		revision: row.Revision, failures: failures, size: sessionFailureCause(err) == "size"})
}

func (p *recordPublisher) set(row sessionprivacy.PublicationCandidate, hold publicationHold) {
	if p.parked == nil {
		p.parked = map[sessionprivacy.PublicationTarget]publicationHold{}
	}
	p.parked[row.PublicationTarget] = hold
}

// promote records the promotion of every finished recording whose latest
// revision is published, so it summarizes without the idle wait.
func (s *sessionRuntime) promote(ctx context.Context) error {
	targets, err := s.store.PromotionTargets(ctx, 32)
	if err != nil {
		return err
	}
	var passErr error
	for _, target := range targets {
		if !target.Finish.Valid() {
			s.observeStep("promote", session.ErrInvalid)
			passErr = errors.Join(passErr, session.ErrInvalid)
			continue
		}
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		err := s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
			_, err := s.store.PromoteFinished(work, scope.Admitting(), target.ID, target.Finish)
			return err
		})
		cancel()
		if !errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrAbsent) {
			s.observeStep("promote", err)
			passErr = errors.Join(passErr, err)
		}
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

// admissionLimit bounds acceptance by the proof, not only the request's start:
// a body that arrives after the proof expires is refused, and admission stops by then.
func (s sessionHTTP) admissionLimit(proof sessionOwnerProof) (time.Duration, bool) {
	limit := 25 * time.Second
	if proof.expires.IsZero() {
		return limit, true
	}
	remaining := proof.expires.Sub(s.clock.Now())
	return min(limit, remaining), remaining > 0
}

// Start replicas at different points in the owner index so frequent restarts
// do not keep revisiting the first page. The normal scan wraps at the end.
func initialFinishCursor() sessionstore.FinishCursor {
	const alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
	var prefix [5]byte
	rand.Read(prefix[:])
	for i := range prefix {
		prefix[i] = alphabet[int(prefix[i])%len(alphabet)]
	}
	return sessionstore.FinishCursor{UID: string(prefix[:])}
}

// Take the same subject lock and privacy checks as ordinary publication.
func (s *sessionRuntime) repairFinishes(ctx context.Context) error {
	targets, next, err := s.store.FinishPage(ctx, s.finishCursor)
	if err != nil {
		return err
	}
	s.finishCursor = next
	var passErr error
	for _, target := range targets {
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		err := s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
			if err := scope.TrySubject(work, "session.publish", target.ID); err != nil {
				return err
			}
			refused, err := s.privacy.PublicationRefused(work, target.UID, target.ID)
			if err != nil || refused {
				return err
			}
			return s.store.RepairFinish(work, scope.Admitting(), target.ID, s.records.writer)
		})
		cancel()
		if !errors.Is(err, queue.ErrDeferred) && !errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrAbsent) && !errors.Is(err, session.ErrRetained) {
			passErr = errors.Join(passErr, err)
		}
	}
	return passErr
}
