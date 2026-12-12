package taskintegrationsstore

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	laterTTL   = 24 * time.Hour
	dismissTTL = 30 * 24 * time.Hour
)

// Feedback records a response and its attention override atomically. Candidate effects
// happen after commit and run again when the client replays the receipt.
func (s *Store) Feedback(ctx context.Context, call apix.Call, input taskintegrations.Mutation) (taskintegrations.Document, error) {
	record, err := fenced(ctx, call, s.docs, false, func(o ownerTx) (taskintegrations.Document, error) {
		return o.writeFeedback(input)
	})
	if err != nil {
		return nil, err
	}
	if err := s.finishFeedback(ctx, call, input, record); err != nil {
		return nil, err
	}
	return record, nil
}

func (o ownerTx) writeFeedback(input taskintegrations.Mutation) (taskintegrations.Document, error) {
	if err := o.requireGeneration(input.Generation); err != nil {
		return nil, err
	}
	expires, err := overrideExpiry(input)
	if err != nil {
		return nil, err
	}
	id := taskintegrations.StableID("feedback", o.uid, genText(input.Generation), string(input.Key))
	record, err := o.feedbackRecord(input, id)
	if err != nil {
		return nil, err
	}
	ref, err := o.doc(feedback, id)
	if err != nil {
		return nil, err
	}
	stored, err := get(o.tx, ref)
	if err != nil {
		return nil, err
	}
	hash := taskintegrations.RequestHash(input.Body)
	if stored != nil {
		return o.replayFeedback(input.Generation, hash, stored)
	}
	payload := maps.Clone(record)
	payload["account_generation"], payload["_request_hash"] = input.Generation, hash
	payload["_override_expires_at"] = nil
	if !expires.IsZero() {
		payload["_override_expires_at"] = expires
	}
	if err := o.tx.Set(ref, payload); err != nil {
		return nil, err
	}
	return record, o.writeOverride(input.Generation, record, expires, false)
}

func overrideExpiry(input taskintegrations.Mutation) (time.Time, error) {
	switch input.Body["action"] {
	case "later":
		expires, provided := input.Body["later_until"].(time.Time)
		if !provided {
			expires = input.Now.Add(laterTTL)
		}
		if !expires.After(input.Now) {
			return time.Time{}, taskintegrations.ErrInvalidWindow
		}
		return expires, nil
	case "dismiss":
		return input.Now.Add(dismissTTL), nil
	default:
		return time.Time{}, nil
	}
}

func (o ownerTx) feedbackRecord(input taskintegrations.Mutation, id string) (taskintegrations.Document, error) {
	body := input.Body
	record := maps.Clone(body)
	record["feedback_id"], record["created_at"] = id, input.Now
	record["proposed_completion"], record["proposed_completion_candidate_id"] = body["reason"] == "already_handled", nil
	record["dedupe_key"] = nil
	interventionID := taskintegrations.String(body, "intervention_id")
	if interventionID == "" {
		record["attribution_chain_id"] = taskintegrations.StableID("attr", o.uid, genText(input.Generation),
			taskintegrations.String(body, "subject_kind"), taskintegrations.String(body, "subject_id"))
		return record, nil
	}
	source, err := o.get(interventions, interventionID)
	if err != nil {
		return nil, err
	}
	if source["account_generation"] != input.Generation {
		return nil, taskintegrations.ErrIntervention
	}
	if fieldOr(source, "feedback_subject_kind", "subject_kind") != body["subject_kind"] ||
		fieldOr(source, "feedback_subject_id", "subject_id") != body["subject_id"] {
		return nil, taskintegrations.ErrConflict
	}
	chain, dedupe := taskintegrations.String(source, "attribution_chain_id"), taskintegrations.String(source, "dedupe_key")
	if chain == "" || dedupe == "" {
		return nil, taskintegrations.ErrMalformed
	}
	record["attribution_chain_id"], record["dedupe_key"] = chain, dedupe
	return record, nil
}

func fieldOr(row taskintegrations.Document, primary, fallback string) any {
	if value, exists := row[primary]; exists {
		return value
	}
	return row[fallback]
}

func (o ownerTx) replayFeedback(generation int64, hash string, stored taskintegrations.Document) (taskintegrations.Document, error) {
	if stored["_request_hash"] != hash {
		return nil, taskintegrations.ErrConflict
	}
	record, err := storedModel(taskintegrations.FeedbackRecord, stored)
	if err != nil {
		return nil, err
	}
	return record, o.writeOverride(generation, record, taskintegrations.Time(stored, "_override_expires_at"), true)
}

func (o ownerTx) writeOverride(generation int64, record taskintegrations.Document, expires time.Time, replay bool) error {
	dedupe := taskintegrations.String(record, "dedupe_key")
	if dedupe == "" || expires.IsZero() {
		return nil
	}
	id := taskintegrations.StableID("override", o.uid, genText(generation), dedupe)
	ref, err := o.doc(overrides, id)
	if err != nil {
		return err
	}
	if replay {
		row, err := get(o.tx, ref)
		if err != nil || row != nil {
			return err
		}
	}
	return o.tx.Set(ref, taskintegrations.Document{
		"override_id": id, "account_generation": generation, "dedupe_key": dedupe,
		"intervention_id": record["intervention_id"], "feedback_id": record["feedback_id"],
		"action": record["action"], "reason": record["reason"], "created_at": record["created_at"], "expires_at": expires,
	})
}

func (s *Store) finishFeedback(ctx context.Context, call apix.Call, input taskintegrations.Mutation, record taskintegrations.Document) error {
	kind := taskintegrations.String(record, "subject_kind")
	id := taskintegrations.String(record, "subject_id")
	reason := taskintegrations.String(record, "reason")
	switch {
	case kind == "candidate" && (reason == "already_handled" || reason == "not_mine"):
		if s.candidates == nil {
			return taskintegrations.ErrPeerUnavailable
		}
		return fenceError(s.candidates.RejectPending(ctx, call, id, reason, input.Generation))
	case kind == "task" && reason == "already_handled":
		if s.candidates == nil {
			return taskintegrations.ErrPeerUnavailable
		}
		feedbackID := taskintegrations.String(record, "feedback_id")
		candidate, err := s.candidates.CompleteTask(ctx, call, id, feedbackID, input.Generation)
		if err != nil {
			return fenceError(err)
		}
		if candidate == "" {
			return taskintegrations.ErrMalformed
		}
		if err := s.linkCandidate(ctx, call, input.Generation, feedbackID, candidate); err != nil {
			return err
		}
		record["proposed_completion_candidate_id"] = candidate
	}
	return nil
}

func (s *Store) linkCandidate(ctx context.Context, call apix.Call, generation int64, feedbackID, candidate string) error {
	uid := call.Tenant()
	err := s.docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error {
		o := ownerTx{tx: tx, uid: uid}
		if err := o.requireGeneration(generation); err != nil {
			return err
		}
		ref, err := o.doc(feedback, feedbackID)
		if err != nil {
			return err
		}
		row, err := get(tx, ref)
		if err != nil {
			return err
		}
		if row["account_generation"] != generation {
			return taskintegrations.ErrGeneration
		}
		if row["proposed_completion_candidate_id"] == candidate {
			return nil
		}
		return tx.Update(ref, map[string]any{"proposed_completion_candidate_id": candidate})
	})
	if errors.Is(err, taskintegrations.ErrGeneration) {
		return taskintegrations.ErrLinkGeneration
	}
	return fenceError(err)
}
