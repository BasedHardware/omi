package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"slices"
	"strconv"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	sessionAudioPath      = "/internal/batch/session-audio"
	sessionAudioSavedPath = "/internal/batch/session-audio-saved"
	sessionAudioOwnedPath = "/internal/batch/session-audio-owned"
	sessionAudioCutPath   = "/internal/batch/session-audio-cut"
	// Python reads at most 64 KiB of a page.
	sessionAudioPage = 64
	// A published revision this old without saved audio needs a person.
	sessionAudioOverdue = 24 * time.Hour
)

type sessionAudioChunk struct {
	Key      session.IdempotencyKey `json:"key"`
	Start    float64                `json:"capture_start"`
	End      float64                `json:"capture_end"`
	Audio    string                 `json:"audio_uri"`
	Segments int                    `json:"segments"`
	Saved    bool                   `json:"saved,omitempty"`
}

// decodeSessionRequest accepts one JSON object. Python settles or asks about at
// most 5,000 pieces of about 70 bytes in one call.
func decodeSessionRequest(w http.ResponseWriter, r *http.Request, dst any) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 512<<10))
	decoder.DisallowUnknownFields()
	return decoder.Decode(dst) == nil && errors.Is(decoder.Decode(new(any)), io.EOF)
}

func audioReference(c session.Chunk) string {
	if c.Object.URI == "" {
		return ""
	}
	return c.Object.URI + "#" + strconv.FormatInt(c.Object.Generation, 10)
}

// audio lists the pieces of the proved owner's own session that have no saved
// audio. An absent session answers 200 so a caller cannot mistake a worker
// without this route for a deletion.
func (s sessionHTTP) audio(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Session string                 `json:"session"`
		After   session.IdempotencyKey `json:"after"`
		// Saved asks for the pieces with saved audio too, and for those whose staged copy was missing.
		Saved bool `json:"saved"`
	}
	if !decodeSessionRequest(w, r, &request) || !batchOpaqueID(request.Session, 256) ||
		(request.After != "" && !sessionstore.ValidKey(request.After)) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	list, valid := s.leaveOut(w)
	if !valid {
		return
	}
	var row session.Session
	var chunks []sessionstore.AudioPiece
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		row, chunks, err = s.store.UnsavedAudio(ctx, sc.Admitting(), request.Session, request.After, sessionAudioPage+1, request.Saved, list)
		return err
	})
	if errors.Is(err, session.ErrAbsent) || errors.Is(err, queue.ErrErased) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "gone": true})
		return
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	more := len(chunks) > sessionAudioPage
	if more {
		chunks = chunks[:sessionAudioPage]
	}
	items := make([]sessionAudioChunk, len(chunks))
	for i, c := range chunks {
		items[i] = sessionAudioChunk{Key: c.Key, Start: c.CaptureStart, End: c.CaptureEnd, Audio: audioReference(c.Chunk), Segments: batchconv.SegmentCount(c.Chunk), Saved: c.Saved}
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{
		"version": 1, "conversation_id": row.ConversationID, "chunks": items, "more": more,
	})
}

// audioOwned says whether every given key is a transcribed piece of the proved
// owner's session, and which of them have recorded audio.
func (s sessionHTTP) audioOwned(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Session string   `json:"session"`
		Keys    []string `json:"keys"`
	}
	if !decodeSessionRequest(w, r, &request) || !batchOpaqueID(request.Session, 256) || len(request.Keys) == 0 ||
		slices.ContainsFunc(request.Keys, func(key string) bool { return !sessionstore.ValidKey(session.IdempotencyKey(key)) }) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	var owned bool
	var recorded []string
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		if owned, err = s.store.OwnsPieces(ctx, sc.Admitting(), request.Session, request.Keys); err != nil {
			return err
		}
		recorded, err = s.store.RecordedPieces(ctx, sc.Admitting(), request.Session, request.Keys)
		return err
	})
	if err != nil && !errors.Is(err, queue.ErrErased) {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "owned": err == nil && owned, "recorded": recorded})
}

func (s sessionHTTP) audioSaved(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Session  string              `json:"session"`
		Pieces   map[string][]string `json:"pieces"`
		Finished bool                `json:"finished"`
		HandBack bool                `json:"hand_back"`
		// Into is the conversation the audio is saved in, when a merge made that another one.
		Into string `json:"into"`
	}
	if !decodeSessionRequest(w, r, &request) || !batchOpaqueID(request.Session, 256) || request.Into != "" && !batchOpaqueID(request.Into, 256) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	list, valid := s.leaveOut(w)
	if !valid {
		return
	}
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		if request.HandBack {
			return s.store.HandBackAudio(ctx, sc.Admitting(), request.Session, s.clock.Now(), list)
		}
		return s.store.SettleAudio(ctx, sc.Admitting(), request.Session, request.Into, request.Pieces, request.Finished, s.clock.Now(), list)
	})
	switch {
	case errors.Is(err, session.ErrInvalid):
		batchComputeError(w, http.StatusUnprocessableEntity)
	case err != nil && !errors.Is(err, session.ErrAbsent) && !errors.Is(err, queue.ErrErased):
		batchComputeError(w, http.StatusServiceUnavailable)
	default:
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "saved": err == nil})
	}
}

// audioCut makes the sessions of the proved owner's conversations owe a save, after a part of each was deleted.
func (s sessionHTTP) audioCut(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Conversations []string `json:"conversations"`
	}
	if !decodeSessionRequest(w, r, &request) || len(request.Conversations) == 0 ||
		slices.ContainsFunc(request.Conversations, func(id string) bool { return !batchOpaqueID(id, 256) }) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		return s.store.OweCutAudio(ctx, sc.Admitting(), request.Conversations, s.clock.Now())
	})
	if err != nil && !errors.Is(err, queue.ErrErased) {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1})
}

type audioTasks struct {
	send         func(context.Context, docstore.Live, sessionstore.AudioTarget) error
	offered      *prometheus.CounterVec
	owed, oldest prometheus.Gauge
	on           bool
}

func newAudioTasks(registry *prometheus.Registry, send func(context.Context, docstore.Live, sessionstore.AudioTarget) error) *audioTasks {
	t := &audioTasks{send: send, offered: prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_session_audio_tasks_total",
		Help: "Requests to save a published session's playable audio: first, next (more pieces were published during a save), retry, overdue (unsaved for a day) or error.",
	}, []string{"outcome"}), owed: prometheus.NewGauge(prometheus.GaugeOpts{
		Name: "omi_go_batch_session_audio_unsaved",
		Help: "Sessions that still owe a save of their playable audio. Every replica counts all of them: use max.",
	}), oldest: prometheus.NewGauge(prometheus.GaugeOpts{
		Name: "omi_go_batch_session_audio_oldest_owed_seconds",
		Help: "Age of the oldest owed session publication regardless of dispatch mode or lease. Use max.",
	})}
	registry.MustRegister(t.offered, t.owed, t.oldest)
	for _, outcome := range []string{"first", "next", "retry", "overdue", "error"} {
		t.offered.WithLabelValues(outcome)
	}
	return t
}

func openAudioTasks(on, pull bool, registry *prometheus.Registry, outbox batchfollow.SessionOutbox, store *sessionstore.Store) *audioTasks {
	tasks := newAudioTasks(registry, func(ctx context.Context, g docstore.Live, t sessionstore.AudioTarget) error {
		return outbox.SendAudio(ctx, g, t.UID, t.ID, t.Revision, t.Retry)
	})
	// Without a dispatcher the audio stays in staging and the sessions stay owed.
	tasks.on = on && outbox.Tasks != nil
	if store.AudioPull = pull; tasks.on || pull && outbox.Tasks != nil {
		store.Audio = tasks
	}
	return tasks
}

// OfferAudio asks Python to save one published revision.
func (t *audioTasks) OfferAudio(ctx context.Context, g queue.Admitting, target sessionstore.AudioTarget) {
	outcome := "first"
	if err := t.send(ctx, g, target); err != nil {
		outcome = "error"
		slog.WarnContext(ctx, "go_session_audio", "outcome", "task_unavailable")
	} else if !target.Retry.IsZero() {
		outcome = "retry"
		if waited := target.Retry.Sub(target.Published); waited > sessionAudioOverdue {
			outcome = "overdue"
		} else if waited == 0 {
			outcome = "next"
		}
	}
	t.offered.WithLabelValues(outcome).Inc()
}

// saveAudio repeats the requests Python never answered. Switched off, it only counts.
func (s *sessionRuntime) saveAudio(ctx context.Context) error {
	// Without a valid list everything counts as owed.
	list, _, _ := s.audioList.read(time.Now())
	owed, oldest, err := s.store.OwedAudio(ctx, list)
	if err != nil {
		return err
	}
	s.audio.owed.Set(float64(owed))
	s.audio.oldest.Set(oldest)
	if !s.audio.on {
		return nil
	}
	targets, err := s.store.OverdueAudio(ctx, time.Now())
	for _, target := range targets {
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		tenantErr := s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
			s.audio.OfferAudio(work, scope.Admitting(), target)
			return nil
		})
		cancel()
		if tenantErr != nil && !errors.Is(tenantErr, queue.ErrErased) {
			err = errors.Join(err, tenantErr)
		}
	}
	return err
}
