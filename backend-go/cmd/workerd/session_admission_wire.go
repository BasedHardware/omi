package main

import (
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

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

func (wire sessionAdmissionWire) uploadDetails(enabled bool) (session.UploadDetails, int, string) {
	details := session.UploadDetails{Files: wire.Files, Lane: wire.Lane, Keys: wire.Keys,
		EngineEpoch: wire.Chunks[0].Meta.EngineEpoch, ContentID: wire.ContentID,
		Kind: wire.Kind, RecordRanges: wire.RecordRanges, Finish: wire.Finish}
	if !details.ValidManifest() {
		return session.UploadDetails{}, http.StatusUnprocessableEntity, "manifest_evidence"
	}
	if wire.ContentID != "" && (!sessionstore.ValidKey(session.IdempotencyKey(wire.ContentID)) || len(wire.Keys) == 0) {
		return session.UploadDetails{}, http.StatusUnprocessableEntity, "manifest_content"
	}
	for _, key := range wire.Keys {
		if !sessionstore.ValidKey(key) {
			return session.UploadDetails{}, http.StatusUnprocessableEntity, "manifest_key"
		}
	}
	kind, refusal, detail := wire.recordDetails(enabled, wire.Chunks)
	details.Kind = kind
	details.PartialContent = wire.Chunks[0].Meta.PartialContent
	return details, refusal, detail
}
