package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"net/http"
	"strconv"
	"strings"
	"time"
)

const sessionAudioClaimPath = "/internal/batch/session-audio-claim"

func signedSessionRequest(r *http.Request, encoded string, proof, key []byte) bool {
	if len(key) == 0 {
		return false
	}
	expected := hmac.New(sha256.New, key)
	expected.Write([]byte(r.Method + "\n" + r.URL.Path + "\n" + encoded))
	return hmac.Equal(proof, expected.Sum(nil))
}

// audioOwner accepts the saver's key, and only while the leave-out list is checked: switched off or on, workerd has no
// list, so a saver still at work is refused and its sessions stay owed.
func (s sessionHTTP) audioOwner(r *http.Request, encoded string, proof []byte) bool {
	if s.audioList == nil {
		return false
	}
	switch r.URL.Path {
	case sessionAudioPath, sessionAudioSavedPath, sessionAudioOwnedPath:
		return r.Method == http.MethodPost && signedSessionRequest(r, encoded, proof, s.saverKey)
	default:
		return false
	}
}

// The claim subject is empty. It never goes through the owner-proof parser.
func (s sessionHTTP) claimAudio(w http.ResponseWriter, r *http.Request) {
	encoded, signature, ok := strings.Cut(r.Header.Get("X-Omi-Session-Owner"), ".")
	if !ok || len(encoded) > 32 || !strings.HasPrefix(encoded, ":") {
		batchComputeError(w, http.StatusUnauthorized)
		return
	}
	expires, err := strconv.ParseInt(encoded[1:], 10, 64)
	now := s.clock.Now()
	proof, decodeErr := base64.RawURLEncoding.DecodeString(signature)
	if err != nil || decodeErr != nil || expires < now.Unix() || expires > now.Unix()+60 || !signedSessionRequest(r, encoded, proof, s.saverKey) {
		batchComputeError(w, http.StatusUnauthorized)
		return
	}
	var request struct {
		Limit int `json:"limit"`
	}
	if !decodeSessionRequest(w, r, &request) || request.Limit < 1 || request.Limit > 64 {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	type claim struct {
		UID     string `json:"uid"`
		Session string `json:"session"`
	}
	sessions := make([]claim, 0, request.Limit)
	if s.audioList != nil {
		list, _, reason := s.audioList.read(now)
		if reason != "" {
			s.audioList.refused.WithLabelValues(reason).Inc()
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
		defer cancel()
		targets, claimErr := s.store.ClaimAudio(ctx, now, request.Limit, list)
		if claimErr != nil {
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		for _, target := range targets {
			sessions = append(sessions, claim{target.UID, target.ID})
		}
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "sessions": sessions})
}
