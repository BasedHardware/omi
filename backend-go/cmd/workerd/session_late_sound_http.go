package main

import (
	"errors"
	"net/http"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// lateSoundTimeout lets a call renew many copies. Each one is kept, so a repeat goes on from there.
	lateSoundTimeout = 25 * time.Second
	// lateSoundWindow is the longest time, in seconds, that one call may show. The command has the same limit.
	lateSoundWindow = 24 * 60 * 60
)

type lateSoundWire struct {
	batchWireVersion
	UID   string  `json:"uid"`
	First float64 `json:"first"`
	Last  float64 `json:"last"`
}

type hiddenUntilWire struct {
	lateSoundWire
	Recordings []string `json:"recordings"`
}

func (w lateSoundWire) valid() bool {
	return sessionprivacy.ValidID(w.UID) && w.First > 0 && w.Last > w.First
}

// registerLateSound lets backend/utils/support/late_sound.py show sound that a deletion hid. The caller
// has already written on the deletion mark that its late sound may be shown.
func registerLateSound(mux intakeRoutes, auth batchComputeEndpoint, store *sessionstore.Store, deletions sessionstore.OpenedDeletions) {
	mux.HandleFunc("POST "+sessionPrivacyPath+"/show-late-sound", auth.authenticateWithin(lateSoundTimeout, batchRequest(func(w http.ResponseWriter, r *http.Request, body *lateSoundWire) {
		if !body.valid() || body.Last-body.First > lateSoundWindow {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		sessions, err := store.ShowHidden(r.Context(), body.UID, body.First, body.Last, deletions)
		answerLateSound(w, map[string]any{"version": batchComputeVersion, "sessions": sessions}, err)
	})))
	// The builder's part of the same wait (backend/database/conversations_v3_hidden_speech.py) does not end before this.
	mux.HandleFunc("POST "+sessionPrivacyPath+"/hidden-until", auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *hiddenUntilWire) {
		if !body.valid() || len(body.Recordings) == 0 || slices.ContainsFunc(body.Recordings, func(id string) bool { return !sessionprivacy.ValidID(id) }) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		until, sound, err := store.HiddenUntil(r.Context(), body.UID, body.Recordings, body.First, body.Last)
		answerLateSound(w, map[string]any{"version": batchComputeVersion, "until": until, "sound_waits": sound}, err)
	})))
}

func answerLateSound(w http.ResponseWriter, answer map[string]any, err error) {
	switch {
	case errors.Is(err, queue.ErrErased):
		batchComputeError(w, http.StatusGone)
	case err != nil:
		batchComputeError(w, http.StatusServiceUnavailable)
	default:
		writeBatchCompute(w, http.StatusOK, answer)
	}
}
