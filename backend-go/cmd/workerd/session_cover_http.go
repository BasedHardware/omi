package main

import (
	"net/http"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const (
	sessionCoverDuePath = "/internal/batch/session-cover-due"
	coverPageLimit      = 200
)

type sessionCoverWire struct {
	batchWireVersion
	After string `json:"after"`
	Limit int    `json:"limit"`
}

// registerSessionCover lists owners whose allowance the backend must resolve
// again: held audio due within a day, or expired audio that still exists. The
// list spans owners, so it takes the backend's identity and no owner proof.
func registerSessionCover(mux *http.ServeMux, auth batchComputeEndpoint, store *sessionstore.Store) {
	mux.HandleFunc("POST "+sessionCoverDuePath, auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *sessionCoverWire) {
		if body.Limit < 1 || body.Limit > coverPageLimit || body.After != "" && !sessionprivacy.ValidID(body.After) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		owners, err := store.CoverCandidates(r.Context(), body.After, body.Limit)
		if err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": batchComputeVersion, "owners": owners})
	})))
}

type coverChunks struct{ *prometheus.CounterVec }

func newCoverChunks(registry *prometheus.Registry) coverChunks {
	c := coverChunks{prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_cover_release_chunks_total",
		Help: "Held or expired chunks seen by a covered release, by outcome: released, reopened after expiry, " +
			"over_limit, no_audio or blocked. A chunk that stays is counted again by the next release."}, []string{"outcome"})}
	c.observe(sessionstore.PaidRelease{})
	registry.MustRegister(c)
	return c
}

func (c coverChunks) observe(r sessionstore.PaidRelease) {
	for outcome, n := range map[string]int64{"released": r.Held, "reopened": r.Reopened,
		"over_limit": r.OverLimit, "no_audio": r.NoAudio, "blocked": r.Blocked} {
		c.WithLabelValues(outcome).Add(float64(n))
	}
}
