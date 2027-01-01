package conversations

import (
	"context"
	"encoding/json"
	"maps"
	"strings"
	"time"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (s Store) decode(ctx context.Context, g queue.Guarded, ref Ref, row map[string]any) (Conversation, error) {
	revision, err := rowRevision(ref, row)
	if err != nil {
		return Conversation{}, err
	}
	transcript, err := s.snapshotTranscript(ctx, g, ref, row)
	if err != nil {
		return Conversation{}, err
	}
	return snapshotFields(revision, row, transcript), nil
}

// InlineSnapshot decodes a transaction-local snapshot without a remote reader.
// The caller owns the account and source fences for this exact row.
func (s Store) InlineSnapshot(ref Ref, row map[string]any) (Conversation, error) {
	revision, err := rowRevision(ref, row)
	if err != nil {
		return Conversation{}, err
	}
	transcript, err := s.transcript(ref.Owner, row["transcript_segments"], field[bool](row, "transcript_segments_compressed"))
	if err != nil {
		return Conversation{}, err
	}
	return snapshotFields(revision, row, transcript), nil
}

func snapshotFields(revision Revision, row map[string]any, transcript []json.RawMessage) Conversation {
	syncRevision := field[int64](row, "sync_content_revision")
	syncMinimum := syncRevision > 0 && field[string](row, "finalization_engine") == "go" &&
		syncRevision == field[int64](row, finalization.SyncMinimumRevisionField)
	structured := field[map[string]any](row, "structured")
	sections, integrity := readNotesSections(structured["sections"])
	outputHash := ""
	if integrity {
		outputHash = field[string](row, notesOutputHashField)
	}
	return Conversation{
		Revision:             revision,
		Status:               Status(field[string](row, "status")),
		FinalizationStatus:   FinalizationStatus(field[string](row, "finalization_status")),
		FinalizationJobID:    field[string](row, "finalization_job_id"),
		FinalizationRevision: field[int64](row, "finalization_revision"),
		SyncContentRevision:  syncRevision,
		SyncMinimumApplied:   syncMinimum,
		ProtectionLevel:      field[string](row, "data_protection_level"),
		Discarded:            field[bool](row, "discarded"),
		RecordingLayer:       field[bool](row, "recording") || field[bool](row, "v3_derived"),
		NoDerivedEffects:     field[bool](row, "terminal_no_derived_effects"),
		UntrustedCapture:     field[string](row, "capture_time_trust") == "untrusted",
		PendingMinimum:       finalizerMinimum(row, structured, sections),
		BatchOwned:           batchOwned(field[string](row, "record_lane_owner")),
		HasAudio:             len(field[[]any](row, "audio_files")) != 0,
		HasPhotos:            len(field[[]any](row, "photos")) != 0,
		AppPlatform:          field[string](row, "client_platform"),
		Title:                effectiveTitle(row, field[string](structured, "title")),
		Overview:             effectiveOverview(row, field[string](structured, "overview")),
		Sections:             sections, NotesInputHash: field[string](row, notesInputHashField), NotesOutputHash: outputHash,
		CreatedAt:            field[time.Time](row, "created_at"),
		StartedAt:            field[time.Time](row, "started_at"),
		FinishedAt:           field[time.Time](row, "finished_at"),
		SummaryCoversThrough: field[time.Time](row, "summary_covers_through"),
		Transcript:           transcript,
	}
}

func (s Store) snapshotTranscript(ctx context.Context, g queue.Guarded, ref Ref, row map[string]any) ([]json.RawMessage, error) {
	raw := row["transcript_segments"]
	if pointer, ok := raw.(map[string]any); ok && s.Offload != nil {
		return s.Offload.Read(ctx, g, ref.Owner, ref.ID, pointer)
	}
	return s.transcript(ref.Owner, raw, field[bool](row, "transcript_segments_compressed"))
}

func (s Store) transcript(owner string, value any, compressed bool) ([]json.RawMessage, error) {
	segments, err := s.decodeTranscript(owner, value, compressed)
	if err != nil {
		return nil, err
	}
	return stripIdentitySidecars(segments)
}

func (s Store) decodeTranscript(owner string, value any, compressed bool) ([]json.RawMessage, error) {
	switch raw := value.(type) {
	case nil:
		// Python's v3 reader defaults a missing or null field to an empty list.
		return []json.RawMessage{}, nil
	case []any:
		// Lists predate the compression flag. Python accepts them even with a stale flag.
		compressed = false
	case []byte:
		if !compressed {
			return nil, crypt.ErrUnreadable
		}
		value = map[string][]byte{"base64": raw}
	case string:
		// The codec authenticates before interpreting encrypted JSON or encrypted zlib hex.
	case map[string]any:
		return nil, ErrPointer
	default:
		return nil, crypt.ErrUnreadable
	}
	wire, err := json.Marshal(value)
	if err != nil {
		return nil, crypt.ErrUnreadable
	}
	return s.Codec.Decode(owner, crypt.Transcript{Segments: wire, Compressed: compressed})
}

func stripIdentitySidecars(segments []json.RawMessage) ([]json.RawMessage, error) {
	for i, segment := range segments {
		var fields map[string]json.RawMessage
		if err := json.Unmarshal(segment, &fields); err != nil {
			return nil, crypt.ErrUnreadable
		}
		// These storage sidecars require separate authority or Python's internal hydration.
		for _, name := range []string{"recurring_voice_id", "speaker_grouping_internal", "provider_speaker",
			"speaker_grouping_shadow", "speaker_grouping_shadow_expires_at"} {
			delete(fields, name)
		}
		plain, err := json.Marshal(fields)
		if err != nil {
			return nil, crypt.ErrUnreadable
		}
		segments[i] = plain
	}
	return segments, nil
}

// stageLegacySyncTranscript canonicalizes legacy plaintext text during the
// existing sync write. Work from the checked storage row so corrections and
// identity fields are preserved without copying reader projections back.
func (s Store) stageLegacySyncTranscript(owner string, fields, row map[string]any) error {
	segments, plain := row["transcript_segments"].([]any)
	if !plain || row["data_protection_level"] != "standard" {
		return nil
	}
	var normalized []any
	for i, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			return nil
		}
		text, ok := segment["text"].(string)
		if !ok {
			continue
		}
		trimmed := strings.TrimFunc(text, pythonTranscriptWhitespace)
		if trimmed == text {
			continue
		}
		if normalized == nil {
			normalized = append([]any(nil), segments...)
		}
		updated := maps.Clone(segment)
		updated["text"] = trimmed
		normalized[i] = updated
	}
	if normalized == nil {
		return nil
	}
	raw, err := json.Marshal(normalized)
	if err != nil {
		return err
	}
	blob, err := s.Codec.ProtectJSON(owner, raw, false)
	if err != nil {
		return err
	}
	fields["transcript_segments"] = blob
	fields["transcript_segments_compressed"] = true
	return nil
}

func pythonTranscriptWhitespace(r rune) bool {
	// Python str.strip also removes the four ASCII information separators.
	return unicode.IsSpace(r) || r >= '\x1c' && r <= '\x1f'
}

func batchOwned(owner string) bool {
	return owner == "batch_live_v1" || owner == "batch_sync_v1"
}
