package batchconv

import (
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
)

func receiptIDs(receipt batch.AssignmentReceipt) []string {
	ids := make([]string, 0, len(receipt.Outputs)+1)
	if receipt.ConversationID != "" {
		ids = append(ids, receipt.ConversationID)
	}
	for _, out := range receipt.Outputs {
		if out.ConversationID != "" && !slices.Contains(ids, out.ConversationID) {
			ids = append(ids, out.ConversationID)
		}
	}
	return ids
}

// Receipt keys are the wire contract's stable part map key. Python's assignment
// fields remain available alongside the downstream, reference-only output list.
func encodeReceipt(receipt batch.AssignmentReceipt, now time.Time) map[string]any {
	outputs := make([]map[string]any, 0, len(receipt.Outputs))
	for _, out := range receipt.Outputs {
		intervals := make([]map[string]any, 0, len(out.Survivors))
		for _, interval := range out.Survivors {
			intervals = append(intervals, map[string]any{"start": interval.Start, "end": interval.End})
		}
		outputs = append(outputs, map[string]any{
			"conversation_id": out.ConversationID, "created": out.Created, "content_revision": out.ContentRevision,
			"language": out.Language, "audio_required": out.PlaybackRequired, "enrichment_required": out.EnrichmentRequired,
			"end_tail": out.EndTail, "survivors": intervals,
		})
	}
	state := "persisted"
	switch receipt.Disposition {
	case batch.PartEmpty, batch.PartSuperseded, batch.PartDeleted:
		state = "ready"
	case batch.PartHeld:
		state = "quarantined"
	case batch.PartAssigned:
	}
	row := map[string]any{
		"digest": receipt.Digest, "disposition": string(receipt.Disposition), "conversation_id": receipt.ConversationID,
		"speech_seconds": receipt.SpeechSeconds, "part_index": receipt.PartIndex, "part_count": receipt.PartCount,
		"capture_at": receipt.CaptureAt, "audio_end": receipt.AudioEnd, "outputs": outputs,
		"audio": map[string]any{"uri": receipt.Audio.URI, "generation": receipt.Audio.Generation},
		"state": state, "persisted_at": float64(now.UnixMicro()) / 1e6,
		"incoming_segment_count": receipt.IncomingSegments, "speaker_scope": receipt.SpeakerScope,
		"privacy_conversation_ids": receipt.ID.Authority.ConversationIDs,
	}
	if receipt.HoldReason != "" {
		row["hold_reason"] = receipt.HoldReason
	}
	if len(receipt.Outputs) > 0 {
		addAssignmentFields(row, receipt.Outputs)
	}
	return row
}

func addAssignmentFields(row map[string]any, outputs []batch.ProjectionOutput) {
	first := outputs[0]
	row["created"], row["language"] = first.Created, first.Language
	row["audio_required"], row["enrichment_required"] = first.PlaybackRequired, first.EnrichmentRequired
	if first.EndTail {
		row["end_tail"] = true
	}
	if len(outputs) > 1 {
		rollover := make([]map[string]any, 0, len(outputs))
		for _, output := range outputs {
			rollover = append(rollover, map[string]any{"conversation_id": output.ConversationID, "created": output.Created})
		}
		row["size_rollover_outputs"] = rollover
	}
}

func (r *Reader) replay(id batch.EffectID, digest string, raw any) (batch.AssignmentReceipt, error) {
	row, ok := raw.(map[string]any)
	stored := value[string](row, "digest")
	if !ok || stored == "" || (digest != "" && digest != stored) {
		return batch.AssignmentReceipt{}, ErrReplayConflict
	}
	audio := value[map[string]any](row, "audio")
	receipt := batch.AssignmentReceipt{
		Disposition: batch.PartDisposition(value[string](row, "disposition")), HoldReason: value[string](row, "hold_reason"),
		PartIndex: int(value[int64](row, "part_index")), PartCount: int(value[int64](row, "part_count")),
		CaptureAt: value[float64](row, "capture_at"), AudioEnd: value[float64](row, "audio_end"),
		IncomingSegments: int(value[int64](row, "incoming_segment_count")), SpeakerScope: value[string](row, "speaker_scope"),
		Audio: batch.ObjectRef{URI: value[string](audio, "uri"), Generation: value[int64](audio, "generation")},
	}
	receipt.ID, receipt.Digest = id, stored
	receipt.ConversationID = value[string](row, "conversation_id")
	receipt.SpeechSeconds = value[float64](row, "speech_seconds")

	for _, item := range value[[]any](row, "outputs") {
		output, err := decodeOutput(item)
		if err != nil {
			return batch.AssignmentReceipt{}, err
		}
		receipt.Outputs = append(receipt.Outputs, output)
	}
	for _, rawID := range value[[]any](row, "privacy_conversation_ids") {
		cid, ok := rawID.(string)
		if !ok || cid == "" {
			return batch.AssignmentReceipt{}, ErrReplayConflict
		}
		if !slices.Contains(receipt.ID.Authority.ConversationIDs, cid) {
			receipt.ID.Authority.ConversationIDs = append(slices.Clone(receipt.ID.Authority.ConversationIDs), cid)
		}
	}
	if err := r.checkIDs(slices.Concat(receiptIDs(receipt), receipt.ID.Authority.ConversationIDs)); err != nil {
		return batch.AssignmentReceipt{}, err
	}
	return receipt, nil
}

func decodeOutput(raw any) (batch.ProjectionOutput, error) {
	row, ok := raw.(map[string]any)
	if !ok {
		return batch.ProjectionOutput{}, ErrReplayConflict
	}
	output := batch.ProjectionOutput{
		ConversationID: value[string](row, "conversation_id"), Created: value[bool](row, "created"),
		ContentRevision: value[int64](row, "content_revision"), Language: value[string](row, "language"),
		PlaybackRequired: value[bool](row, "audio_required"), EnrichmentRequired: value[bool](row, "enrichment_required"),
		EndTail: value[bool](row, "end_tail"),
	}
	for _, item := range value[[]any](row, "survivors") {
		interval, ok := item.(map[string]any)
		if !ok {
			return batch.ProjectionOutput{}, ErrReplayConflict
		}
		output.Survivors = append(output.Survivors, batch.SurvivorInterval{
			Start: value[float64](interval, "start"), End: value[float64](interval, "end"),
		})
	}
	return output, nil
}
