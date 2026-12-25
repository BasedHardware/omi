package main

import (
	"encoding/base64"
	"encoding/json"
	"math"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const sessionCaptureHeader = "X-Omi-Session-Capture"

type captureFacts struct {
	ClientPlatform string               `json:"client_platform"`
	Geolocation    *session.Geolocation `json:"geolocation"`
	V3             bool                 `json:"v3"`
	HoldAcceptedAt *time.Time           `json:"hold_accepted_at"`
}

// captureHeader reads facts that a worker built before them ignores. The strict
// body decoder would refuse them, so either side can deploy or roll back first.
func captureHeader(r *http.Request) (captureFacts, error) {
	var facts captureFacts
	raw := r.Header.Get(sessionCaptureHeader)
	if raw == "" {
		return facts, nil
	}
	decoded, err := base64.RawURLEncoding.DecodeString(raw)
	if err != nil || len(decoded) > 4<<10 || json.Unmarshal(decoded, &facts) != nil || len(facts.ClientPlatform) > 64 {
		return captureFacts{}, session.ErrInvalid
	}
	if at := facts.Geolocation; at != nil && (math.Abs(at.Latitude) > 90 || math.Abs(at.Longitude) > 180) {
		return captureFacts{}, session.ErrInvalid
	}
	return facts, nil
}

func stampCapture(r *http.Request, chunks []sessionAudioWire) error {
	facts, err := captureHeader(r)
	for i := range chunks {
		m := &chunks[i].Meta
		if m.ClientPlatform != "" || m.Geolocation != nil || m.V3 || m.HoldAcceptedAt != nil {
			return session.ErrInvalid
		}
		m.ClientPlatform, m.Geolocation, m.V3 = facts.ClientPlatform, facts.Geolocation, facts.V3
		if m.HoldContent != "" { // Only held audio was accepted before this request.
			m.HoldAcceptedAt = facts.HoldAcceptedAt
		}
	}
	return err
}
