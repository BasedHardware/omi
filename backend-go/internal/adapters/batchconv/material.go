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

func decodeSpeech(c session.Chunk, meta session.Metadata, conversation string) (rules.AssignmentMedia, error) {
	var p speechPayload
	duration := c.CaptureEnd - c.CaptureStart
	if json.Unmarshal(c.Result, &p) != nil || !(p.AudioSeconds > 0 && p.AudioSeconds <= 7200) ||
		math.Abs(p.AudioSeconds-duration) > 0.1+1.0/16000+1e-9 ||
		!(p.SpeechSeconds > 0 && p.SpeechSeconds <= p.AudioSeconds) ||
		math.Abs(p.SpeechSeconds-c.SpeechSeconds) > 1.0/16000 ||
		p.RecoveryVersion != 0 && p.RecoveryVersion != 1 {
		return rules.AssignmentMedia{}, ErrPlan
	}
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
