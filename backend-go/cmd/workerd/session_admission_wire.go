package main

import (
	"net/http"
	"slices"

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
	// Covered names keys of Keys whose audio Go already holds (SCA-10803). An
	// upload of only such audio sends no chunk, so it states its epoch here.
	Covered []session.IdempotencyKey `json:"covered_keys,omitempty"`
	Epoch   int64                    `json:"engine_epoch,omitempty"`
	sessionRecordWire
}

// validRepeat requires covered keys to be named in the manifest of an
// ordinary content upload of one epoch. Only such an upload may send no chunk.
func (wire sessionAdmissionWire) validRepeat() bool {
	if len(wire.Covered) == 0 {
		return len(wire.Chunks) > 0 && wire.Epoch == 0
	}
	if wire.ContentID == "" || wire.Epoch <= 0 || wire.JournalBucket != "" || wire.JournalClaim != "" ||
		len(wire.RecordRanges) != 0 || wire.Finish != nil {
		return false
	}
	if kind, known := wire.Kind.Normalize(); !known || kind != session.ExternalUpload {
		return false
	}
	for i, key := range wire.Covered {
		if !slices.Contains(wire.Keys, key) || slices.Contains(wire.Covered[:i], key) {
			return false
		}
	}
	return !slices.ContainsFunc(wire.Chunks, func(c sessionAudioWire) bool {
		return c.Meta.EngineEpoch != wire.Epoch || c.Meta.JournalGeneration != nil || c.Meta.HoldContent != ""
	})
}

func (wire sessionAdmissionWire) uploadDetails(enabled bool) (session.UploadDetails, int, string) {
	details := session.UploadDetails{Files: wire.Files, Lane: wire.Lane, Keys: wire.Keys,
		EngineEpoch: wire.Epoch, Covered: wire.Covered, ContentID: wire.ContentID,
		Kind: wire.Kind, RecordRanges: wire.RecordRanges, Finish: wire.Finish}
	if len(wire.Chunks) > 0 {
		details.EngineEpoch = wire.Chunks[0].Meta.EngineEpoch
	}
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
	return details, refusal, detail
}
