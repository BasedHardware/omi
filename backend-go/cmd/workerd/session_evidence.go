package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	sessionEvidencePath = "/internal/batch/session-evidence"
	// The most batch units Python's speaker step looks up for one conversation.
	sessionEvidenceKeys = 480
	// One answer stops adding results here. Python asks again for the rest.
	sessionEvidenceBytes = 4 << 20
)

type sessionEvidencePiece struct {
	Key          session.IdempotencyKey `json:"key"`
	State        string                 `json:"state"`
	Conversation string                 `json:"conversation_id,omitempty"`
	Start        float64                `json:"capture_start,omitempty"`
	End          float64                `json:"capture_end,omitempty"`
	Audio        string                 `json:"audio_uri,omitempty"`
	Generation   int64                  `json:"privacy_generation"`
	Language     string                 `json:"language,omitempty"`
	Digest       string                 `json:"result_sha256,omitempty"`
	Result       json.RawMessage        `json:"result,omitempty"`
}

func evidencePiece(e sessionstore.Evidence) (sessionEvidencePiece, error) {
	piece := sessionEvidencePiece{Key: e.Chunk.Key, State: "ready"}
	switch {
	case e.Refused:
		piece.State = "refused"
		return piece, nil
	case e.Expired:
		piece.State = "expired"
		return piece, nil
	}
	var meta session.Metadata
	if err := json.Unmarshal(e.Chunk.Metadata, &meta); err != nil {
		return piece, err
	}
	digest := sha256.Sum256(e.Chunk.Result)
	piece.Conversation, piece.Start, piece.End = e.Conversation, e.Chunk.CaptureStart, e.Chunk.CaptureEnd
	piece.Audio, piece.Generation, piece.Language = audioReference(e.Chunk), meta.PrivacyGeneration, meta.Language
	piece.Digest = hex.EncodeToString(digest[:])
	return piece, nil
}

// evidence gives Python's speaker step what it reads from Firestore for its own units: whose piece it is,
// the conversation it was published to, its clock, its staged audio and, when asked, its words. It changes
// nothing. A refused or expired piece answers only with its state.
func (s sessionHTTP) evidence(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Keys    []string `json:"keys"`
		Results bool     `json:"results"`
	}
	if !decodeSessionRequest(w, r, &request) || len(request.Keys) == 0 || len(request.Keys) > sessionEvidenceKeys ||
		slices.ContainsFunc(request.Keys, func(key string) bool { return !sessionstore.ValidKey(session.IdempotencyKey(key)) }) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	var found []sessionstore.Evidence
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) (err error) {
		found, err = s.store.Evidence(ctx, sc.Admitting(), request.Keys)
		return err
	})
	if errors.Is(err, queue.ErrErased) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "gone": true})
		return
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	pieces, size := make([]sessionEvidencePiece, 0, len(found)), 0
	for _, e := range found {
		piece, err := evidencePiece(e)
		if err != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		if request.Results && piece.State == "ready" && (size == 0 || size+len(e.Chunk.Result) <= sessionEvidenceBytes) {
			piece.Result = e.Chunk.Result
			size += len(e.Chunk.Result)
		}
		pieces = append(pieces, piece)
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "pieces": pieces})
}
