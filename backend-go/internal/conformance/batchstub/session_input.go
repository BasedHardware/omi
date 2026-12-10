package batchstub

import (
	"encoding/json"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

type SessionCorpus struct{ view *Replay }

func OpenSessionCorpus(c Case, timeline []byte, sha string) (SessionCorpus, error) {
	view, err := New(c, timeline, sha, nil, nil)
	if err == nil {
		view.stream.envelope.Emitter = "go-batch"
	}
	return SessionCorpus{view}, err
}

func (c SessionCorpus) Owners() map[string]string {
	out := make(map[string]string)
	for _, o := range c.view.caseData.Owners {
		out[o.Ref] = o.ID
	}
	return out
}

func (c SessionCorpus) Elapsed() time.Duration {
	return c.view.now.Sub(c.view.caseData.Clock.Epoch)
}

func (c SessionCorpus) ObserveFunding(ref string, generation int64, exhausted bool) {
	id := c.Owners()[ref]
	f := c.view.funding[id]
	if generation > f.Generation {
		f.Generation, f.Exhausted = generation, exhausted
		c.view.funding[id] = f
	}
}

func (c SessionCorpus) Advance(step Step) error {
	if step.Do == "advance" || step.Do == "upload" && step.At != "" {
		offset, err := relative(step.At)
		if err != nil {
			return err
		}
		c.view.now = c.view.caseData.Clock.Epoch.Add(offset)
	}
	return nil
}

func (c SessionCorpus) Funding(id string) funding { return c.view.funding[id] }
func (c SessionCorpus) PolicyDigest() string      { return c.view.stream.envelope.PolicyDigest }

// SessionDigestSeed is public fixture material for matching replay digests.
const SessionDigestSeed = "omi-batch-replay-v1-synthetic"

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

func (c SessionCorpus) SessionMaxAttempts() int {
	return c.view.maxAttempts
}

// SessionTargets describes pre-existing targets needed by a scoped delete
// script. Other upload conversation IDs label reference assignment fixtures.
func (c SessionCorpus) SessionTargets() map[string]string {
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

func (c SessionCorpus) SessionInput(ref string) (SessionInput, error) {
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
	pieces, err := c.preparedPieces(u, a, owner.ID, start)
	switch {
	case errors.Is(err, errInput):
		// Invalid fixture audio represents a refused upload in the reference.
		return input, nil
	case err != nil:
		return input, err
	}
	input.Valid = true
	for _, p := range pieces {
		c.view.pieces[p.id] = p
		end := start.Add(time.Duration(p.end() * float64(time.Second)))
		input.Captures = append(input.Captures, batchcompare.Capture{
			ID: p.id, StartUS: p.capture.UnixMicro(), EndUS: end.UnixMicro(),
		})
		input.End = float64(end.UnixMicro()) / 1e6
	}
	return input, nil
}

// SessionSpeech reads the recorded VAD without consuming a compute fault.
func (c SessionCorpus) SessionSpeech(input SessionInput) bool {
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

func (c SessionCorpus) SessionResult(input SessionInput) (SessionResult, error) {
	p := c.view.pieces[input.Captures[0].ID]
	out := c.view.recognizer.read(p)
	spans := make([]span, 0, len(out.vad))
	var speech float64
	for _, s := range out.vad {
		left, right := math.Round(s.Start*16000), math.Round(s.End*16000)
		if right > left {
			spans = append(spans, span{Start: left / 16000, End: right / 16000})
			speech += right - left
		}
	}
	speech /= 16000
	words := make([]map[string]any, 0, len(out.words))
	for _, w := range out.words {
		words = append(words, map[string]any{"word": w.Text, "timestamp": []float64{w.Start, w.End}, "speaker": w.Speaker})
	}
	payload, err := json.Marshal(map[string]any{"audio_seconds": p.end() - p.start(), "speech_seconds": speech,
		"speech_spans": spans, "language": out.language, "words": words, "diarization": map[string]any{"turns": out.turns}})
	return SessionResult{Payload: payload, Speech: speech, Fault: out.fault}, err
}

// SpeechCaptures maps a published upload to the reference's speech-bearing
// evidence intervals. No provider fault is consumed during observation.
func (c SessionCorpus) SpeechCaptures(input SessionInput) []batchcompare.Capture {
	probe := recognizer{timeline: c.view.recognizer.timeline}
	var captures []batchcompare.Capture
	for _, capture := range input.Captures {
		if len(probe.read(c.view.pieces[capture.ID]).words) > 0 {
			captures = append(captures, capture)
		}
	}
	return captures
}

func (c SessionCorpus) preparedPieces(u upload, a audio, uid string, start time.Time) ([]piece, error) {
	identity, err := batchcompare.CanonicalJSON([]string{uid, u.Ref, a.Digest})
	if err != nil {
		return nil, err
	}
	if u.DurationOverride != nil {
		if json.Unmarshal(u.DurationOverride, &a.Seconds) != nil {
			return nil, errInput
		}
	}
	return split(start, u, uid, a, digest(identity), c.view.maxSeconds)
}
