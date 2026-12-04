package batchfollow

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// LoadPart reads the complete, ordered part set already persisted by assignment.
// It reads reference-only facts from the protected ledger and never decodes
// the transcript result to recreate follow-up input.
func (s Store) LoadPart(ctx context.Context, g queue.Guarded, snapshot batch.ProjectionSnapshot, index int) (batch.FollowupPart, error) {
	part := batch.FollowupPart{ID: batch.EffectID{Authority: snapshot.Authority, SegmentID: snapshot.Unit.Key.SegmentID}}
	var assignment batch.AssignmentReceipt
	var raw document
	err := s.fenced(ctx, g, part, func(_ *docstore.Tx, _ docstore.Ref, row document) error {
		var err error
		parts := field[document](field[document](row, "batch_go"), "parts")
		assignment, raw, err = assignmentPart(parts, part.ID, index)
		return err
	})
	if err != nil {
		return batch.FollowupPart{}, err
	}
	assignment.ID.Authority.ConversationIDs = slices.Clone(assignment.ID.Authority.ConversationIDs)
	for _, value := range field[[]any](raw, "privacy_conversation_ids") {
		id, ok := value.(string)
		if !ok || id == "" {
			return batch.FollowupPart{}, batch.ErrProjectionInvariant
		}
		assignment.ID.Authority.ConversationIDs = append(assignment.ID.Authority.ConversationIDs, id)
	}
	part = batch.FollowupPartFromAssignment(batch.FollowupRequest{Snapshot: snapshot, Assignment: assignment})
	part.SpeakerScope = field[string](raw, "speaker_scope")
	part.IncomingSegments = int(field[int64](raw, "incoming_segment_count"))
	part.Silent = field[bool](raw, "silent_redrive")
	part.PublishAudioFiles = s.PublishAudioFiles
	part.Ready = raw["state"] == "ready" || raw["state"] == "quarantined"
	return part, nil
}

func assignmentPart(parts document, id batch.EffectID, index int) (batch.AssignmentReceipt, document, error) {
	var row document
	indices := make(map[int64]bool)
	prefix := id.SegmentID + ":"
	for key, value := range parts {
		partID, ok := strings.CutPrefix(key, prefix)
		if !ok {
			continue
		}
		part, ok := value.(document)
		i, valid := part["part_index"].(int64)
		if !ok || !valid || i < 0 || indices[i] || partID == "" || field[string](part, "digest") == "" {
			return batch.AssignmentReceipt{}, nil, batch.ErrProjectionInvariant
		}
		indices[i] = true
		if i == int64(index) {
			id.PartID, row = partID, part
		}
	}
	count := field[int64](row, "part_count")
	if row == nil || count != int64(len(indices)) || index < 0 || int64(index) >= count {
		return batch.AssignmentReceipt{}, nil, batch.ErrProjectionInvariant
	}
	for i := range count {
		if !indices[i] {
			return batch.AssignmentReceipt{}, nil, batch.ErrProjectionInvariant
		}
	}
	r, err := decodeAssignment(id, row, index, int(count))
	return r, row, err
}

func decodeAssignment(id batch.EffectID, row document, index, count int) (batch.AssignmentReceipt, error) {
	audio := field[document](row, "audio")
	effect := batch.EffectReceipt{
		ID: id, Digest: field[string](row, "digest"), ConversationID: field[string](row, "conversation_id"),
	}
	r := batch.AssignmentReceipt{
		EffectReceipt: effect,
		Disposition:   batch.PartDisposition(field[string](row, "disposition")),
		PartIndex:     index, PartCount: count,
		CaptureAt: number(row["capture_at"]), AudioEnd: number(row["audio_end"]),
		Audio: batch.ObjectRef{URI: field[string](audio, "uri"), Generation: field[int64](audio, "generation")},
	}
	for _, raw := range field[[]any](row, "outputs") {
		out, ok := raw.(document)
		cid := field[string](out, "conversation_id")
		if !ok || cid == "" {
			return batch.AssignmentReceipt{}, batch.ErrProjectionInvariant
		}
		r.Outputs = append(r.Outputs, batch.ProjectionOutput{
			ConversationID: cid, Created: field[bool](out, "created"), Language: field[string](out, "language"),
			PlaybackRequired: field[bool](out, "audio_required"), EnrichmentRequired: field[bool](out, "enrichment_required"),
			EndTail: field[bool](out, "end_tail"),
		})
	}
	if len(r.Outputs) == 0 && r.ConversationID != "" {
		return batch.AssignmentReceipt{}, batch.ErrProjectionInvariant
	}
	return r, nil
}
