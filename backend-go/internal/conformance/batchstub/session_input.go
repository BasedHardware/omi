package batchstub

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

func (c KernelCorpus) PolicyDigest() string { return c.view.stream.envelope.PolicyDigest }

const SessionDigestSecret = "omi-batch-replay-v1-synthetic"

// SessionInput is one upload or a prepared PCM chunk from that upload.
// Captures identify the pinned unit intervals used by the reference.
type SessionInput struct {
	Ref, Owner, ContentDigest, Device, Target string
	PrivacyGeneration                         int64
	Untrusted                                 bool
	Start, End                                float64
	Captures                                  []batchcompare.Capture
	OwnKey, Exhausted                         bool
	Valid                                     bool
}

func (c KernelCorpus) SessionMaxAttempts() int {
	flags, _ := c.view.caseData.flags()
	return flags.Flags.MaxAttempts
}

// SessionTargets describes pre-existing targets needed by a scoped delete
// script. Other upload conversation IDs label reference assignment fixtures.
func (c KernelCorpus) SessionTargets() map[string]string {
	owners := make(map[string]bool)
	for _, step := range c.view.caseData.Script {
		if step.Do == "privacy" && step.Op == "delete_conversation" {
			owners[step.Owner] = true
		}
	}
	targets := make(map[string]string)
	for _, u := range c.view.caseData.Uploads {
		if owners[u.Owner] && u.CaptureTrust != "untrusted" {
			targets[u.Ref] = u.Conversation
		}
	}
	return targets
}

func (c KernelCorpus) SessionInput(ref string) (SessionInput, error) {
	u, a, err := c.view.upload(ref)
	if err != nil {
		return SessionInput{}, err
	}
	owner, err := c.view.owner(u.Owner)
	if err != nil {
		return SessionInput{}, err
	}
	offset, err := relative(u.Capture)
	if err != nil {
		return SessionInput{}, err
	}
	start := c.view.caseData.Clock.Epoch.Add(offset)
	funding := c.Funding(owner.ID)
	input := SessionInput{
		Ref: ref, Owner: owner.ID, ContentDigest: a.Digest, Device: u.Device, Target: c.SessionTargets()[ref],
		PrivacyGeneration: owner.Generation, Untrusted: u.CaptureTrust == "untrusted",
		Start: float64(start.UnixMicro()) / 1e6, OwnKey: funding.OwnKey, Exhausted: funding.Exhausted,
	}
	upload, err := c.Upload(ref, time.Time{})
	if err != nil {
		return input, err
	}
	if len(upload.Units) == 0 {
		return input, nil
	}
	input.Valid = true
	for _, unit := range upload.Units {
		p := c.view.pieces[unit.Key.SegmentID]
		end := start.Add(time.Duration(p.end() * float64(time.Second)))
		input.Captures = append(input.Captures, batchcompare.Capture{
			ID: unit.Key.SegmentID, StartUS: p.capture.UnixMicro(), EndUS: end.UnixMicro(),
		})
		input.End = float64(end.UnixMicro()) / 1e6
	}
	return input, nil
}

// SessionSpeech reads the recorded VAD without consuming a compute fault.
func (c KernelCorpus) SessionSpeech(input SessionInput) bool {
	probe := recognizer{timeline: c.view.recognizer.timeline}
	for _, capture := range input.Captures {
		if len(probe.read(c.view.pieces[capture.ID]).vad) > 0 {
			return true
		}
	}
	return false
}

type SessionResult struct {
	Payload json.RawMessage
	Speech  float64
	Fault   string
}

func (c KernelCorpus) SessionResult(input SessionInput) (SessionResult, error) {
	p := c.view.pieces[input.Captures[0].ID]
	unit := batch.Unit{Key: batch.UnitKey{SegmentID: p.id}, DurationSeconds: p.end() - p.start()}
	recorded, err := c.Recognize(batch.ComputeLease{Unit: unit})
	if err != nil {
		return SessionResult{}, err
	}
	return SessionResult{Payload: recorded.Payload, Speech: *recorded.Receipt.SpeechSeconds, Fault: recorded.Fault}, nil
}

// SpeechCaptures maps a published upload to the reference's speech-bearing
// evidence intervals. No provider fault is consumed during observation.
func (c KernelCorpus) SpeechCaptures(input SessionInput) []batchcompare.Capture {
	probe := recognizer{timeline: c.view.recognizer.timeline}
	var captures []batchcompare.Capture
	for _, capture := range input.Captures {
		if len(probe.read(c.view.pieces[capture.ID]).words) > 0 {
			captures = append(captures, capture)
		}
	}
	return captures
}
