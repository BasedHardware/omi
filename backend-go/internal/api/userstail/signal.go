package userstail

import (
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"time"
)

// Participant is a bounded projection of a reported attendee.
type Participant struct {
	Name  *string `json:"name"`
	Email *string `json:"email"`
}

// Signal is the encrypted evidence payload.
type Signal struct {
	Kind         string        `json:"kind"`
	Start        time.Time     `json:"started_at"`
	End          *time.Time    `json:"ended_at"`
	Title        *string       `json:"title"`
	Link         *string       `json:"meeting_link"`
	Controls     *bool         `json:"call_controls_detected"`
	Platform     *string       `json:"call_platform"`
	Participants []Participant `json:"participants"`
	Confidence   float64       `json:"confidence"`
	Device       *string       `json:"source_device"`
	External     *string       `json:"external_id"`
}

func signal(raw json.RawMessage) (Signal, error) {
	v := Signal{Participants: []Participant{}, Confidence: 1}
	var fields map[string]json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || string(fields["confidence"]) == "null" {
		return v, invalid("body", "signal")
	}
	for _, k := range []string{"started_at", "ended_at"} {
		var s string
		if json.Unmarshal(fields[k], &s) != nil || s == "" {
			continue
		}
		s = strings.Replace(s, " ", "T", 1)
		if _, err := time.Parse("2006-01-02T15:04:05", s); err == nil {
			s += "Z"
		}
		fields[k] = json.RawMessage(strconv.Quote(s))
	}
	normalized, err := json.Marshal(fields)
	if err != nil {
		return v, err
	}
	if json.Unmarshal(normalized, &v) != nil || v.Start.IsZero() || v.Participants == nil || v.Confidence < 0 || v.Confidence > 1 || !slices.Contains([]string{"calendar_event", "desktop_meeting", "screen_meeting", "phone_call", "media_playback"}, v.Kind) {
		return v, invalid("body", "signal")
	}
	if v.End != nil && v.End.Before(v.Start) {
		return v, Refuse(422, "Boundary end precedes start")
	}
	return v, nil
}

func (p Ports) evidence(ctx context.Context, c call, in input) (output, error) {
	var items []json.RawMessage
	if json.Unmarshal(in.Body, &items) != nil || items == nil || len(items) > 64 {
		return output{}, invalid("body", "signals")
	}
	signals := make([]Signal, 0, len(items))
	size := 0
	for _, raw := range items {
		v, err := signal(raw)
		if err != nil {
			return output{}, err
		}
		data, err := json.Marshal(v)
		if err != nil {
			return output{}, err
		}
		size += len(data)
		signals = append(signals, v)
	}
	if size > 262144 {
		return output{}, Refuse(413, "Boundary evidence payload too large")
	}
	n, err := p.Data.Record(ctx, c, signals)
	return output{Body: object{"stored": n}}, err
}
