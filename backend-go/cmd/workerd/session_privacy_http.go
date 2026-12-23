package main

import (
	"context"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

const sessionPrivacyPath = "/internal/batch/privacy"

type privacyWire struct {
	batchWireVersion
	UID          string    `json:"uid"`
	Revision     time.Time `json:"revision"`
	Generation   *int64    `json:"generation"`
	MemoToken    string    `json:"memo_token"`
	State        string    `json:"state"`
	Deleting     *bool     `json:"deleting"`
	PurgeStaging bool      `json:"purge_staging"`
}

type privacyConversationWire struct {
	batchWireVersion
	UID            string `json:"uid"`
	ConversationID string `json:"conversation_id"`
}

func registerSessionPrivacy(mux *http.ServeMux, auth batchComputeEndpoint, purger sessionPurger) {
	store := purger.store
	mux.HandleFunc("POST "+sessionPrivacyPath, auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *privacyWire) {
		if body.Generation == nil || body.Deleting == nil || (body.State != "refused" && body.State != "allowed") {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		notice := sessionprivacy.Notice{
			UID: body.UID, Revision: body.Revision, Generation: *body.Generation, MemoToken: body.MemoToken,
			Refused: body.State == "refused", Deleting: *body.Deleting,
			PurgeStaging: body.PurgeStaging,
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
	mux.HandleFunc("POST "+sessionPrivacyPath+"/conversation-delete", auth.authenticate(conversationDelete(store.EnqueueConversation)))
	if v3SourcePurge {
		mux.HandleFunc("POST "+sessionPrivacyPath+"/v3-source-delete", auth.authenticate(conversationDelete(purger.enqueueSource)))
	}
}

// No activation until every worker recognizes quarantined originals.
const v3SourcePurge = false

func conversationDelete(enqueue func(context.Context, string, string) error) http.HandlerFunc {
	return batchRequest(func(w http.ResponseWriter, r *http.Request, body *privacyConversationWire) {
		if !sessionprivacy.ValidID(body.UID) || !sessionprivacy.ValidID(body.ConversationID) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		if err := enqueue(r.Context(), body.UID, body.ConversationID); err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusNoContent)
	})
}
