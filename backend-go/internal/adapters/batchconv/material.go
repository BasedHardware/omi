package batchconv

import (
	"context"
	"encoding/json"
	"math"
	"strings"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ResultBytes reads authenticated plaintext for the exact committed generation.
type ResultBytes interface {
	ReadResult(context.Context, queue.Guarded, batch.ProjectionSnapshot) ([]byte, error)
}

// Results decodes the existing Python worker format and freezes the assignment
// inputs for this attempt. Payloads only live in memory until the fenced write.
type Results struct {
	Bytes         ResultBytes
	Policy        batch.ProjectionPolicy
	MaxVADSeconds float64
}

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

// ReadProjectionResult follows projection.py:1094-1115 and projection_parts.py:64-119.
func (r Results) ReadProjectionResult(ctx context.Context, g queue.Guarded, snapshot batch.ProjectionSnapshot) (batch.ProjectionMaterial, rules.TerminalEmptyEvidence, error) {
	var evidence rules.TerminalEmptyEvidence
	material := batch.ProjectionMaterial{Policy: r.Policy}
	if err := g.Err(); err != nil {
		return material, evidence, err
	}
	if r.Bytes == nil || snapshot.Authority.Owner.ID != g.Tenant() {
		return material, evidence, batch.ErrProjectionInvariant
	}
	if snapshot.Input.Entry.Result.Outcome != rules.Success {
		return material, evidence, batch.ErrProjectionInvariant
	}
	raw, err := r.Bytes.ReadResult(ctx, g, snapshot)
	if err != nil {
		return material, evidence, err
	}
	media, err := decodeSpeech(raw, snapshot)
	if err != nil {
		return material, evidence, err
	}
	parts, err := rules.SplitAssignmentMedia(media, r.MaxVADSeconds, urlUUID)
	if err != nil {
		return material, evidence, err
	}
	for i, part := range parts {
		input, err := makePart(snapshot, r.Policy, part, i, len(parts))
		if err != nil {
			return material, evidence, err
		}
		material.Parts = append(material.Parts, input)
	}
	return material, evidence, nil
}

func decodeSpeech(raw []byte, snapshot batch.ProjectionSnapshot) (rules.AssignmentMedia, error) {
	return decodeSpeechFor(raw, snapshot, false)
}

func decodeSpeechFor(raw []byte, snapshot batch.ProjectionSnapshot, recovery bool) (rules.AssignmentMedia, error) {
	var p speechPayload
	unit, receipt := snapshot.Unit, snapshot.Input.Entry.Result
	if json.Unmarshal(raw, &p) != nil || !(p.AudioSeconds > 0 && p.AudioSeconds <= 7200) ||
		math.Abs(p.AudioSeconds-unit.DurationSeconds) > 0.1+1.0/16000+1e-9 ||
		!(p.SpeechSeconds > 0 && p.SpeechSeconds <= p.AudioSeconds) ||
		receipt.SpeechSeconds == nil || math.Abs(p.SpeechSeconds-*receipt.SpeechSeconds) > 1.0/16000 ||
		p.RecoveryVersion != 0 && !(recovery && p.RecoveryVersion == 1) {
		return rules.AssignmentMedia{}, ErrPlan
	}
	target := unit.TargetConversationID
	if target == "" {
		target = snapshot.Upload.ConversationID
	}
	m := rules.AssignmentMedia{SegmentID: unit.Key.SegmentID, OwnerID: unit.Key.OwnerID, ConversationID: target,
		CaptureAt: unit.Position.CaptureAt, Duration: unit.DurationSeconds, AudioSeconds: p.AudioSeconds,
		SpeechSeconds: p.SpeechSeconds, TimingStore: unit.TimingStore, RequiresAdmission: unit.RequiresAdmission,
		Provider: p.WordsProvider, Language: p.Language, RecoveryVersion: p.RecoveryVersion}
	if unit.UntrustedCapture {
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

func makePart(s batch.ProjectionSnapshot, policy batch.ProjectionPolicy, p rules.AssignmentMedia, i, count int) (batch.ProjectionPartInput, error) {
	var vendorTurns bool
	readContext(policy.Fields, "vendor_turns", &vendorTurns)
	input := batch.ProjectionPartInput{ID: p.SegmentID, Index: i, Count: count, Audio: s.Unit.Audio,
		CaptureAt: p.CaptureAt, AudioEnd: p.CaptureAt + p.Duration, SpeechSeconds: p.SpeechSeconds,
		TargetConversationID: p.ConversationID}
	if len(p.Words) == 0 {
		input.Disposition = batch.PartEmpty
		return input, nil
	}
	row, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{
		Media: p, Binding: s.Upload.Binding, AuthoritativeLabels: policy.AuthoritativeSpeakerLabels,
		VendorTurns: vendorTurns, UUIDv5URL: urlUUID,
	})
	if err != nil {
		return input, err
	}
	if p.CaptureTrust == "untrusted" && p.ConversationID != "" {
		input.PrivacyConversationIDs = []string{p.ConversationID}
	}
	input.Payload, err = json.Marshal(row)
	if err != nil {
		return input, err
	}
	input.Context, err = wireFields(copyFields(row, "id", "source", "client_device_id", "sync_clock_run", "is_locked"))
	return input, err
}

func conversationRow(path string) (batch.ConversationRow, error) {
	collection, id, ok := strings.Cut(path, "/")
	if !ok || collection == "" || id == "" || strings.Contains(id, "/") {
		return batch.ConversationRow{}, ErrPlan
	}
	return batch.ConversationRow{Collection: collection, ID: id}, nil
}
