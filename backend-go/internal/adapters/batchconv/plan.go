package batchconv

import (
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

// PlanAssignment adapts transaction witnesses and the P-ASSIGN rules to the
// projection shell's atomic write group.
func PlanAssignment(input batch.AssignmentInput) (batch.AssignmentPlan, error) {
	fields, err := incomingFields(input)
	if err != nil {
		return batch.AssignmentPlan{}, err
	}
	policy := assignmentPolicy(input.Policy)
	in := rules.AssignmentInput{
		OwnerID: input.Snapshot.Authority.Owner.ID, Incoming: fields, Now: input.Snapshot.Input.Now,
		TargetID: input.Part.TargetConversationID, Policy: policy, RequireReadWitnesses: true,
		UUIDv5URL: urlUUID, Rows: map[string]rules.AssignmentRow{},
	}
	for _, doc := range input.ReadSet.Documents {
		switch doc.Row.Collection {
		case "closest_candidate":
			in.CandidateID = doc.Row.ID
		case "live_candidate":
			in.LiveCandidateIDs = append(in.LiveCandidateIDs, doc.Row.ID)
		case "candidate_lookup":
		default:
			row, err := firestoreFields(doc.Fields)
			if err != nil {
				return batch.AssignmentPlan{}, err
			}
			if doc.Revision == "" {
				row = nil
			}
			in.Rows[doc.Row.Collection+"/"+doc.Row.ID] = row
		}
	}
	out, err := rules.PlanAssignment(in)
	if err != nil {
		var reason rules.AssignmentError
		if errors.As(err, &reason) && reason == "source_deleted" {
			return batch.AssignmentPlan{Group: batch.ConversationWriteGroup{Receipt: batch.AssignmentReceipt{Disposition: batch.PartDeleted}}}, nil
		}
		return batch.AssignmentPlan{}, err
	}
	return assignmentGroup(input.Part, fields, out)
}

func incomingFields(input batch.AssignmentInput) (rules.AssignmentRow, error) {
	var fields rules.AssignmentRow
	if err := json.Unmarshal(input.Part.Payload, &fields); err != nil || fields == nil {
		return nil, ErrPlan
	}
	for _, field := range []string{"created_at", "started_at", "finished_at"} {
		s, _ := fields[field].(string)
		t, err := time.Parse(time.RFC3339Nano, s)
		if err != nil {
			return nil, ErrPlan
		}
		fields[field] = t
	}
	return fields, nil
}

func assignmentPolicy(input batch.ProjectionPolicy) rules.AssignmentPolicy {
	p := rules.AssignmentPolicy{}
	for name, value := range map[string]*bool{
		"processing_hold": &p.ProcessingHold, "lineage_resolve": &p.LineageResolve,
		"live_overlap": &p.LiveOverlap, "live_dedupe": &p.LiveDedupe, "safety_wal": &p.SafetyWAL,
		"recorded_time": &p.RecordedTime, "v3": &p.V3, "vendor_turns": &p.VendorTurns,
		"require_live_target": &p.RequireLiveTarget, "redrive_target": &p.RedriveTarget,
		"merge_before_processing": &p.MergeBeforeProcessing, "capture_coverage": &p.CaptureCoverage,
		"occasion_relevance": &p.OccasionRelevance, "manual_end_marker": &p.ManualEndMarker,
		"suppress_summary_debt": &p.SuppressSummaryDebt, "flatten": &p.Flatten,
		"flatten_chain_repair": &p.FlattenChainRepair, "end_checkpoint": &p.EndCheckpoint,
	} {
		readContext(input.Fields, name, value)
	}
	readContext(input.Fields, "summary_deadline_seconds", &p.SummaryDeadlineSeconds)
	readContext(input.Fields, "summary_max_age_seconds", &p.SummaryMaxAgeSeconds)
	return p
}

func assignmentGroup(part batch.ProjectionPartInput, incoming rules.AssignmentRow, out rules.AssignmentPlan) (batch.AssignmentPlan, error) {
	var plan batch.AssignmentPlan
	for _, path := range out.PointReads {
		row, err := conversationRow(path)
		if err != nil {
			return plan, err
		}
		plan.PointReads = append(plan.PointReads, row)
	}
	if len(plan.PointReads) > 0 {
		return plan, nil
	}
	receipt := &plan.Group.Receipt
	if out.Empty {
		receipt.Disposition = batch.PartEmpty
		return plan, nil
	}
	receipt.Disposition, receipt.ConversationID, receipt.SpeechSeconds = batch.PartAssigned, out.ConversationID, part.SpeechSeconds
	segs, _ := incoming["transcript_segments"].([]any)
	receipt.IncomingSegments = len(segs)
	if len(segs) > 0 {
		first, _ := segs[0].(map[string]any)
		receipt.SpeakerScope, _ = first["speaker_id_scope"].(string)
	}
	receipt.Outputs = append(receipt.Outputs, projectionOutput(out.ConversationID, out.Conversation, out.Created, out.Survivors))
	for _, extra := range out.Additional {
		receipt.Outputs = append(receipt.Outputs, projectionOutput(extra.ConversationID, extra.Conversation, extra.Created, extra.Survivors))
	}
	for _, path := range slices.Sorted(maps.Keys(out.Changes)) {
		row, err := conversationRow(path)
		if err != nil {
			return plan, err
		}
		fields, err := wireFields(out.Changes[path].Fields)
		if err != nil {
			return plan, err
		}
		plan.Group.Mutations = append(plan.Group.Mutations, batch.ConversationMutation{Row: row, Fields: fields})
	}
	return plan, nil
}

func projectionOutput(id string, row rules.AssignmentRow, created bool, survivors []rules.AssignmentRow) batch.ProjectionOutput {
	out := batch.ProjectionOutput{ConversationID: id, Created: created}
	out.ContentRevision, _ = row["sync_content_revision"].(int64)
	out.Language, _ = row["language"].(string)
	for _, segment := range survivors {
		start, _ := segment["timestamp"].(float64)
		left, _ := segment["start"].(float64)
		right, _ := segment["end"].(float64)
		if start != 0 && right > left {
			out.Survivors = append(out.Survivors, batch.SurvivorInterval{Start: start, End: start + right - left})
		}
	}
	out.PlaybackRequired = len(out.Survivors) != 0 && truthy(row["private_cloud_sync_enabled"])
	out.EnrichmentRequired = len(survivors) != 0 && !strings.EqualFold(value[string](row, "status"), "processing")
	return out
}
