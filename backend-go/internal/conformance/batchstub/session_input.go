package batchstub

import (
	"encoding/json"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

const SessionDigestSecret = "omi-batch-replay-v1-synthetic"

// SessionInput is one upload. Captures identify the reference's unit-sized
// evidence intervals inside it. The session log still ingests one chunk.
type SessionInput struct {
	Ref, Owner, ContentDigest, Target, Device string
	PrivacyGeneration                         int64
	Untrusted                                 bool
	Start, End                                float64
	Captures                                  []batchcompare.Capture
	OwnKey, Exhausted                         bool
	Valid                                     bool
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
		Ref: ref, Owner: owner.ID, ContentDigest: a.Digest, Target: u.Conversation, Device: u.Device,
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

func (c KernelCorpus) FixtureTime() time.Time { return c.view.now }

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
	var result SessionResult
	words := make([]map[string]any, 0)
	spans, turns := make([]span, 0), make([]span, 0)
	for _, capture := range input.Captures {
		p := c.view.pieces[capture.ID]
		out := c.view.recognizer.read(p)
		if out.fault != "" {
			result.Fault = out.fault
		}
		for _, word := range out.words {
			words = append(words, map[string]any{
				"word": word.Text, "timestamp": []float64{p.start() + word.Start, p.start() + word.End},
				"speaker": word.Speaker,
			})
		}
		for _, vad := range out.vad {
			left := math.Round((p.start()+vad.Start)*16000) / 16000
			right := math.Round((p.start()+vad.End)*16000) / 16000
			if right > left {
				spans = append(spans, span{Start: left, End: right})
				result.Speech += right - left
			}
		}
		for _, turn := range out.turns {
			turn.Start, turn.End = turn.Start+p.start(), turn.End+p.start()
			turns = append(turns, turn)
		}
	}
	payload, err := json.Marshal(map[string]any{
		"words": words, "speech_spans": spans, "diarization": map[string]any{"turns": turns},
		"audio_seconds": input.End - input.Start, "speech_seconds": result.Speech,
		"language": c.view.recognizer.timeline.Language,
	})
	result.Payload = payload
	return result, err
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
