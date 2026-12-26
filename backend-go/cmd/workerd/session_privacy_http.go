package main

import (
	"net/http"
	"slices"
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

type privacyHiddenWire struct {
	batchWireVersion
	UID             string   `json:"uid"`
	ConversationIDs []string `json:"conversation_ids"`
}

func registerSessionPrivacy(mux intakeRoutes, auth batchComputeEndpoint, store sessionprivacy.Store) {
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
	mux.HandleFunc("POST "+sessionPrivacyPath+"/conversation-delete", auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *privacyConversationWire) {
		if !sessionprivacy.ValidID(body.UID) || !sessionprivacy.ValidID(body.ConversationID) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		if err := store.EnqueueConversation(r.Context(), body.UID, body.ConversationID); err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusNoContent)
	})))
	// The owner deleted these conversations. Merges and clean-ups send only the notice above.
	mux.HandleFunc("POST "+sessionPrivacyPath+"/hidden-delete", auth.authenticate(batchRequest(deleteHidden(store))))
	mux.HandleFunc("POST "+sessionPrivacyPath+"/conversation-close", auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *privacyConversationWire) {
		if !sessionprivacy.ValidID(body.UID) || !sessionprivacy.ValidID(body.ConversationID) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		closed, err := store.CloseConversation(r.Context(), body.UID, body.ConversationID)
		switch {
		case err != nil:
			batchComputeError(w, http.StatusServiceUnavailable)
		case !closed:
			batchComputeError(w, http.StatusConflict)
		default:
			w.Header().Set("Cache-Control", "no-store")
			w.WriteHeader(http.StatusNoContent)
		}
	})))
}

func deleteHidden(store sessionprivacy.Store) func(http.ResponseWriter, *http.Request, *privacyHiddenWire) {
	return func(w http.ResponseWriter, r *http.Request, body *privacyHiddenWire) {
		if !sessionprivacy.ValidID(body.UID) || len(body.ConversationIDs) == 0 || len(body.ConversationIDs) > sessionprivacy.MaxHiddenDeletions ||
			slices.ContainsFunc(body.ConversationIDs, func(id string) bool { return !sessionprivacy.ValidID(id) }) {
			batchComputeError(w, http.StatusBadRequest)
			return
		}
		if err := store.DeleteHidden(r.Context(), body.UID, body.ConversationIDs); err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusNoContent)
	}
}
