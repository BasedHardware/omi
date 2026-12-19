package main

import "github.com/BasedHardware/omi/backend-go/internal/session"

type sessionAudioWire struct {
	Bytes   []byte           `json:"wav"`
	Capture float64          `json:"capture_at"`
	Route   session.Route    `json:"route"`
	Meta    session.Metadata `json:"meta"`
}

type sessionAdmissionWire struct {
	JournalClaim  string                   `json:"journal_claim,omitempty"`
	JournalBucket string                   `json:"journal_bucket,omitempty"`
	Version       int                      `json:"version"`
	Files         int                      `json:"total_files"`
	Lane          string                   `json:"lane"`
	ContentID     string                   `json:"content_id,omitempty"`
	Keys          []session.IdempotencyKey `json:"chunk_keys"`
	Chunks        []sessionAudioWire       `json:"chunks"`
	sessionRecordWire
}
