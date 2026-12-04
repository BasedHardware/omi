package main

import (
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

const sessionPrivacyPath = "/internal/batch/privacy"

type privacyWire struct {
	batchWireVersion
	UID        string    `json:"uid"`
	Revision   time.Time `json:"revision"`
	Generation *int64    `json:"generation"`
	MemoToken  string    `json:"memo_token"`
	State      string    `json:"state"`
	Deleting   *bool     `json:"deleting"`
}

func registerSessionPrivacy(mux *http.ServeMux, auth batchComputeEndpoint, store sessionprivacy.Store) {
	mux.HandleFunc("POST "+sessionPrivacyPath, auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *privacyWire) {
		if body.Generation == nil || body.Deleting == nil || (body.State != "refused" && body.State != "allowed") {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		notice := sessionprivacy.Notice{
			UID: body.UID, Revision: body.Revision, Generation: *body.Generation, MemoToken: body.MemoToken,
			Refused: body.State == "refused", Deleting: *body.Deleting,
		}
		if !notice.Valid() {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		if err := store.Apply(r.Context(), notice); err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusNoContent)
	})))
}
