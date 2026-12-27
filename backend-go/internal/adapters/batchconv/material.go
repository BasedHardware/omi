package batchconv

import (
	"encoding/json"
	"math"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type speechPayload struct {
	AudioSeconds    float64 `json:"audio_seconds"`
	SpeechSeconds   float64 `json:"speech_seconds"`
	WordsProvider   string  `json:"words_provider"`
	Language        string  `json:"language"`
	RecoveryVersion int     `json:"recovery_version"`
	Words           []struct {
		Text      string    `json:"word"`
		Speaker   string    `json:"speaker"`
		Timestamp []float64 `json:"timestamp"`
	} `json:"words"`
	Diarization struct {
		Turns []timedSpeaker `json:"turns"`
	} `json:"diarization"`
	Spans []timedSpeaker `json:"speech_spans"`
}

type timedSpeaker struct {
	Start   float64 `json:"start"`
	End     float64 `json:"end"`
	Speaker string  `json:"speaker"`
}

func urlUUID(name string) string { return uuid.NewSHA1(uuid.NameSpaceURL, []byte(name)).String() }

// speechRounding is one 16 kHz sample, the tolerance session.SpeechLength
// allows between a chunk's speech and its audio.
const speechRounding = 1.0 / 16000

// repairSpeech replaces an unusable speech total. A total over the audio by
// rounding is the whole chunk; any other is measured from the words, without
// the speech spans that no longer agree with it.
func (p *speechPayload) repairSpeech(stored float64) {
	if p.SpeechSeconds > 0 && p.SpeechSeconds <= p.AudioSeconds+speechRounding && math.Abs(p.SpeechSeconds-stored) <= speechRounding {
		p.SpeechSeconds = min(p.SpeechSeconds, p.AudioSeconds)
		return
	}
	p.Spans, p.SpeechSeconds = nil, 0
	for _, word := range p.Words {
		if len(word.Timestamp) == 2 {
			p.SpeechSeconds += max(0, word.Timestamp[1]-word.Timestamp[0])
		}
	}
	p.SpeechSeconds = min(p.SpeechSeconds, p.AudioSeconds)
}

// CheckResult reports whether publication can read a chunk's result.
func CheckResult(c session.Chunk) error {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return session.ErrInvalid
	}
	_, err := chunkSpan(c, meta, "")
	return err
}

// SegmentCount is the number of segments a chunk contributed when published.
// Publication leaves out a chunk whose result cannot be read, so it has none.
func SegmentCount(c session.Chunk) int {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return 0
	}
	span, err := chunkSpan(c, meta, "")
	if err != nil {
		return 0
	}
	return len(value[[]rules.AssignmentRow](span.Incoming, transcriptField))
}

func chunkSpan(c session.Chunk, meta session.Metadata, conversation string) (rules.SessionSpan, error) {
	media, err := decodeSpeech(c, meta, conversation)
	if err != nil {
		return rules.SessionSpan{}, err
	}
	incoming, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{
		Media: media, UUIDv5URL: urlUUID, AuthoritativeLabels: true, VendorTurns: true,
		Binding: rules.ProjectionBinding{Source: meta.Source, ClientDeviceID: meta.ClientDeviceID, Language: meta.Language},
	})
	return rules.SessionSpan{Start: c.CaptureStart, End: c.CaptureEnd, Scope: "final:batch:" + string(c.Key), Incoming: incoming,
		Rescued: meta.VendorResend == session.ResendRecovered || meta.VendorResend == session.ResendFinal}, err
}

func decodeSpeech(c session.Chunk, meta session.Metadata, conversation string) (rules.AssignmentMedia, error) {
	var p speechPayload
	duration := c.CaptureEnd - c.CaptureStart
	if json.Unmarshal(c.Result, &p) != nil || !(p.AudioSeconds > 0 && p.AudioSeconds <= 7200) ||
		math.Abs(p.AudioSeconds-duration) > 0.1+1.0/16000+1e-9 ||
		p.RecoveryVersion != 0 && p.RecoveryVersion != 1 {
		return rules.AssignmentMedia{}, ErrPlan
	}
	p.repairSpeech(c.SpeechSeconds)
	m := rules.AssignmentMedia{SegmentID: string(c.Key), OwnerID: c.UID, ConversationID: conversation,
		CaptureAt: c.CaptureStart, Duration: duration, AudioSeconds: p.AudioSeconds,
		SpeechSeconds: p.SpeechSeconds, Provider: p.WordsProvider, Language: p.Language, RecoveryVersion: p.RecoveryVersion}
	if meta.UntrustedCapture {
		m.CaptureTrust = "untrusted"
	}
	for _, word := range p.Words {
		if len(word.Timestamp) != 2 {
			return rules.AssignmentMedia{}, ErrPlan
		}
		m.Words = append(m.Words, rules.AssignmentWord{Text: word.Text, Speaker: word.Speaker, Start: word.Timestamp[0], End: word.Timestamp[1]})
	}
	m.Turns, m.SpeechSpans = assignmentTurns(p.Diarization.Turns), assignmentTurns(p.Spans)
	return m, nil
}

func assignmentTurns(values []timedSpeaker) []rules.AssignmentTurn {
	if values == nil {
		return nil
	}
	out := make([]rules.AssignmentTurn, len(values))
	for i, v := range values {
		out[i] = rules.AssignmentTurn{Start: v.Start, End: v.End, Speaker: v.Speaker}
	}
	return out
}

// sessionSpans leaves out a chunk whose result cannot be read, so it does not
// hold back the rest. When no chunk can be read the session stays unpublished.
func (s SessionWriter) sessionSpans(row session.Session, chunks []session.Chunk) ([]rules.SessionSpan, error) {
	spans := make([]rules.SessionSpan, 0, len(chunks))
	var unreadable error
	for _, c := range chunks {
		if c.UID != row.UID || c.SessionID != row.ID || c.State != session.Complete {
			return nil, session.ErrInvalid
		}
		var meta session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
			return nil, session.ErrInvalid
		}
		span, err := chunkSpan(c, meta, row.ConversationID)
		if err != nil {
			if meta.PhoneRetry {
				return nil, err
			}
			unreadable = err
			continue
		}
		spans = append(spans, span)
	}
	if len(spans) == 0 && unreadable != nil {
		return nil, unreadable
	}
	if skipped := len(chunks) - len(spans); skipped > 0 {
		s.count("flush", "skipped_result", skipped)
	}
	return spans, nil
}
