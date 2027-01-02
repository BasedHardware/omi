package main

import (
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

type privacyAccountWire struct {
	batchWireVersion
	UID string `json:"uid"`
}

type privacyConversationWire struct {
	batchWireVersion
	UID            string `json:"uid"`
	ConversationID string `json:"conversation_id"`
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
	mux.HandleFunc("POST "+sessionPrivacyPath+"/account-erased", auth.authenticate(batchRequest(func(w http.ResponseWriter, r *http.Request, body *privacyAccountWire) {
		handleAccountErased(w, r, store, body)
	})))
}

func handleAccountErased(w http.ResponseWriter, r *http.Request, store sessionprivacy.Store, body *privacyAccountWire) {
	if !sessionprivacy.ValidID(body.UID) {
		batchComputeError(w, http.StatusBadRequest)
		return
	}
	erased, err := store.AccountErased(r.Context(), body.UID)
	switch {
	case err != nil:
		batchComputeError(w, http.StatusServiceUnavailable)
	case !erased:
		batchComputeError(w, http.StatusConflict)
	default:
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusNoContent)
	}
}
