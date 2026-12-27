package main

import (
	"encoding/base64"
	"encoding/json"
	"math"
	"net/http"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const sessionCaptureHeader = "X-Omi-Session-Capture"

type captureFacts struct {
	ClientPlatform string               `json:"client_platform"`
	Geolocation    *session.Geolocation `json:"geolocation"`
	V3             bool                 `json:"v3"`
	HoldAcceptedAt json.RawMessage      `json:"hold_accepted_at"`
}

// timeOrNil drops a value that is not a time: the card is ordinary then, and the audio is not refused.
func timeOrNil(raw json.RawMessage) *time.Time {
	var at *time.Time
	if json.Unmarshal(raw, &at) != nil {
		return nil
	}
	return at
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
			m.HoldAcceptedAt = timeOrNil(facts.HoldAcceptedAt)
		}
	}
	return err
}

// newCaptureText times each piece from the end of its sound to its first words
// in a conversation. The buckets and arrival classes are Python's
// omi_batch_pipeline_capture_to_text_seconds and arrival_class; the name differs
// because that series carries rollout labels Go does not have.
func newCaptureText(registry *prometheus.Registry) func(wait, late time.Duration) {
	h := prometheus.NewHistogramVec(prometheus.HistogramOpts{
		Name: "omi_go_batch_capture_to_text_seconds",
		Help: "End of captured audio to its first words committed into a conversation, by how old the audio was on arrival",
		Buckets: []float64{5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600, 21600, 86400,
			172800, 345600, 604800, 1209600, 2592000},
	}, []string{"arrival"})
	registry.MustRegister(h)
	for _, arrival := range []string{"on_time", "late", "backlog"} {
		h.WithLabelValues(arrival)
	}
	return func(wait, late time.Duration) {
		arrival := "backlog"
		switch {
		case late <= 10*time.Minute:
			arrival = "on_time"
		case late <= 6*time.Hour:
			arrival = "late"
		}
		h.WithLabelValues(arrival).Observe(max(0, wait.Seconds()))
	}
}
