package batchstub

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

// KernelSilence returns the recorded one-unit zero-VAD input and report for
// the Go kernel replay. The supplied custody deadline is on the local queue's
// clock; recorded capture and recognizer timings stay on the case clock.
func KernelSilence(caseJSON, timelineJSON []byte, deadline time.Time) (batch.Upload, batch.ResultReceipt, error) {
	var c Case
	if json.Unmarshal(caseJSON, &c) != nil || len(c.Owners) != 1 || len(c.Uploads) != 1 || len(c.Audio) != 1 {
		return batch.Upload{}, batch.ResultReceipt{}, errInput
	}
	flags, err := c.flags()
	if err != nil {
		return batch.Upload{}, batch.ResultReceipt{}, err
	}
	u, o, a := c.Uploads[0], c.Owners[0], c.Audio[0]
	if u.Mode != "sync_v2" || u.Owner != o.Ref || len(u.Audio) != 1 || u.Audio[0] != a.Ref {
		return batch.Upload{}, batch.ResultReceipt{}, errInput
	}
	capture, err := relative(u.Capture)
	if err != nil {
		return batch.Upload{}, batch.ResultReceipt{}, err
	}
	pieces, err := split(c.Clock.Epoch.Add(capture), u, o.ID, a, a.Digest, flags.Flags.MaxUnitSeconds)
	if err != nil || len(pieces) != 1 {
		return batch.Upload{}, batch.ResultReceipt{}, errInput
	}
	recognizer, err := newRecognizer(c.Replay, timelineJSON)
	if err != nil {
		return batch.Upload{}, batch.ResultReceipt{}, err
	}
	p := pieces[0]
	result := recognizer.read(p)
	if len(result.words) != 0 || len(result.vad) != 0 || result.fault != "" {
		return batch.Upload{}, batch.ResultReceipt{}, errInput
	}
	audio := batch.ObjectRef{URI: "gs://recorded-fixtures/audio/" + a.Digest, Generation: 1}
	unit := batch.Unit{Key: batch.UnitKey{SegmentID: p.id},
		Position:        rules.Position{CaptureAt: float64(p.capture.Unix()), SegmentID: p.id},
		DurationSeconds: p.end() - p.start(), Route: rules.Parakeet, Funding: rules.Platform,
		CustodyDeadline: deadline, PrivacyGeneration: o.Generation, RequiresAdmission: true}
	unit.Audio, unit.Language, unit.FreshCapture = audio, result.language, true
	unit.TargetConversationID = u.Conversation
	upload := batch.Upload{OwnerID: o.ID, Epoch: 1, UploadID: "bp_go_" + u.Ref, ContentID: a.Digest,
		Lane: rules.FreshLane, TotalFiles: 1, Archive: []batch.ObjectRef{audio}, PrivacyGeneration: o.Generation, ConversationID: u.Conversation,
		Binding: rules.ProjectionBinding{Source: "omi", ClientDeviceID: u.Device, Language: result.language}, Units: []batch.Unit{unit}}
	zero := 0.0
	report := batch.ResultReceipt{
		Outcome: rules.Silence, SpeechSeconds: &zero,
		Object: batch.ObjectRef{URI: "gs://recorded-fixtures/result/" + a.Digest, Generation: 1},
		VAD: &rules.VADReceipt{Version: 1, State: "measured", SampleRateHz: 16000,
			CaptureSamples: int64(unit.DurationSeconds * 16000), InputURISHA256: digest([]byte(audio.URI))},
	}
	return upload, report, nil
}
