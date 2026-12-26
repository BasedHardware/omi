package main

import (
	"errors"
	"net/http"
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

// registerLateSound lets backend/utils/support/late_sound.py show sound that a deletion hid. The caller
// has already written on the deletion mark that its late sound may be shown.
func registerLateSound(mux intakeRoutes, auth batchComputeEndpoint, store *sessionstore.Store) {
	mux.HandleFunc("POST "+sessionPrivacyPath+"/show-late-sound", auth.authenticateWithin(lateSoundTimeout, batchRequest(func(w http.ResponseWriter, r *http.Request, body *lateSoundWire) {
		if !sessionprivacy.ValidID(body.UID) || body.First <= 0 || body.Last <= body.First || body.Last-body.First > lateSoundWindow {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		sessions, err := store.ShowHidden(r.Context(), body.UID, body.First, body.Last)
		switch {
		case errors.Is(err, queue.ErrErased):
			batchComputeError(w, http.StatusGone)
		case err != nil:
			batchComputeError(w, http.StatusServiceUnavailable)
		default:
			writeBatchCompute(w, http.StatusOK, map[string]any{"version": batchComputeVersion, "sessions": sessions})
		}
	})))
}
