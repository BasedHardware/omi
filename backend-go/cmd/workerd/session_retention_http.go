package main

import (
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

type retentionWire struct {
	batchWireVersion
	UID            string    `json:"uid"`
	ConversationID string    `json:"conversation_id"`
	Operation      time.Time `json:"operation_at"`
	VersionAt      time.Time `json:"document_version"`
	Action         string    `json:"action"`
}

// Only the existing privacy writer may fence a recording. Never accept the
// compute identity or supply the operator with a jobs database credential.
func registerRecordRetention(mux *http.ServeMux, auth batchComputeEndpoint, store *sessionstore.Store) {
	mux.HandleFunc("POST "+sessionPrivacyPath+"/record-retention", auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *retentionWire) {
		if !sessionprivacy.ValidID(body.UID) || !sessionprivacy.ValidID(body.ConversationID) || body.Operation.IsZero() || body.VersionAt.IsZero() || (body.Action != "block" && body.Action != "check-undo" && body.Action != "undo") {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		var err error
		if body.Action == "check-undo" {
			err = store.CheckRetentionUndo(r.Context(), body.UID, body.ConversationID, body.Operation)
		} else {
			err = store.RecordRetention(r.Context(), body.UID, body.ConversationID, body.Operation, body.VersionAt, body.Action == "undo")
		}
		if err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusNoContent)
	})))
}
