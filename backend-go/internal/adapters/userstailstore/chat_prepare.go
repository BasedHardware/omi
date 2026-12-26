package userstailstore

import (
	"crypto/sha256"
	"encoding/hex"
	"path"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	goalID      = "chat-first-e2e-goal-v1"
	secondaryID = "chat-first-e2e-secondary-goal-v1"
	taskID      = "chat-first-e2e-task-v1"
	captureID   = "chat-first-e2e-capture-v1"
	questionID  = "chat-first-e2e-question-v1"
	sequenceID  = "cold-start:1"
	dailyID     = "daily:chat-first-e2e"
)

func fixtureID(prefix string, parts ...string) string {
	sum := sha256.Sum256([]byte(strings.Join(parts, "\x1f")))
	return prefix + "_" + hex.EncodeToString(sum[:16])
}

func prepareChat(tx *docstore.Tx, user docstore.Ref, uid, scenario string, now time.Time) error {
	cold := fixtureID("cfi", uid, "1", "cold_start", sequenceID)
	daily := fixtureID("cfi", uid, "1", "daily_opener", dailyID)
	question := fixtureID("cfi", uid, "1", "deferral_reraise", questionID)
	deferral := fixtureID("cfd", uid, "1", questionID)
	if err := resetChat(tx, user, uid, question, cold, daily, deferral); err != nil {
		return err
	}
	type entry struct {
		collection, id string
		fields         doc
	}
	source, sourceErr := uuid.NewRandom()
	if sourceErr != nil {
		return sourceErr
	}
	entries := []entry{
		{"task_intelligence_control", "state", doc{"account_generation": 1, "workflow_mode": "read"}},
		{"goals", goalID, fixtureGoal(goalID, "E2E fixture goal", now)},
		{"goals", secondaryID, fixtureGoal(secondaryID, "E2E fixture next goal", now)},
		{"action_items", taskID, doc{"id": taskID, "description": "E2E fixture task", "goal_id": goalID, "status": "active", "completed": false, "owner": "user", "source": "transcription:omi", "conversation_id": captureID, "provenance": []any{}, "sort_order": 0, "indent_level": 0, "created_at": now, "updated_at": now, "account_generation": 1}},
		{"conversations", captureID, doc{"home_content_invalidated": false, "home_source_version": hex.EncodeToString(source[:]), "id": captureID, "source": "omi", "status": "completed", "discarded": false, "created_at": now, "started_at": now.Add(-20 * time.Minute), "finished_at": now.Add(-5 * time.Minute), "structured": doc{"title": "E2E fixture capture"}, "transcript_segments": []any{}, "data_protection_level": "standard", "relevance_decision": doc{"trigger": "fixture_seed", "reason": "fixture_seed_default", "verdict": "keep", "decided_by": "policy", "rules_version": 5}}},
	}
	switch scenario {
	case "enabled":
		entries = append(entries, entry{fixtureIntents, daily, fixtureIntent(daily, dailyID, "daily_opener", now)})
	case "cold_start":
		entries = append(entries, entry{fixtureIntents, cold, fixtureIntent(cold, sequenceID, "cold_start_sparse", now)})
	case "question", "unreachable_control":
		if scenario == "question" {
			entries = append(entries, entry{fixtureIntents, cold, fixtureIntent(cold, sequenceID, "cold_start_rich", now)})
		}
		entries = append(entries, entry{fixtureIntents, question, fixtureIntent(question, questionID, "deferral_reraise", now)})
	}
	for _, e := range entries {
		ref, err := docstore.Doc("users", uid, e.collection, e.id)
		if err != nil {
			return err
		}
		if err = tx.Set(ref, e.fields); err != nil {
			return err
		}
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	link, err := docstore.Doc("users", uid, "episode_links", captureID)
	if err != nil {
		return err
	}
	if err = tx.Merge(link, doc{"home_dirty": true}); err != nil {
		return err
	}
	control, err := docstore.Doc("users", uid, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	return tx.Merge(control, doc{"ready": false, "generation": hex.EncodeToString(generation[:])})
}

func fixtureGoal(id, title string, now time.Time) doc {
	goal := doc{"id": id, "goal_id": id, "title": title, "desired_outcome": "Validate the Chat-first fixture loop", "why_it_matters": nil, "success_criteria": []any{}, "horizon_at": nil, "status": "background", "focus_rank": nil, "metric": nil, "source": "user", "latest_progress_sequence": 0, "is_active": true, "created_at": now, "updated_at": now, "account_generation": 1}
	if id == goalID {
		goal["status"], goal["focus_rank"] = "focused", 0
	}
	return goal
}

func fixtureIntent(id, continuity, source string, now time.Time) doc {
	subject := doc{"kind": "goal", "id": goalID}
	d := doc{"intent_id": id, "continuity_key": continuity, "account_generation": 1, "source": source, "subject": subject,
		"blocks":         []doc{{"type": "goalLink", "goal_id": goalID, "summary": "E2E fixture goal"}, {"type": "taskCard", "task_id": taskID}},
		"delivery_state": "ready", "created_at": now, "delivered_at": nil, "materialization_receipt_id": nil, "materialization_attempts": 0, "last_rejection_code": nil, "last_rejection_at": nil, "fetch_count": 0, "last_fetched_at": nil, "first_deferred_at": nil, "last_deferral_at": nil, "dead_letter_reason": nil, "requeue_count": 0, "cold_start_sequence_terminal_state": nil, "cold_start_sequence_terminal_receipt_id": nil}
	switch source {
	case "cold_start_rich":
		d["delivery_state"], d["created_at"], d["delivered_at"], d["materialization_receipt_id"] = "delivered", now.Add(-time.Second), now, "chat-first-e2e-completed-cold-start-v1"
	case "cold_start_sparse":
		subject["kind"], subject["id"] = "cold_start", sequenceID
		d["delivery_state"] = "pending_kernel_receipt"
		d["blocks"] = []doc{{"type": "questionCard", "question_id": "chat-first-e2e-cold-start-question-v1", "text": "What should Omi help with first?", "subject": subject, "options": []doc{{"option_id": "start", "label": "Start", "prepared_answer": "Start", "defer": false}}, "cold_start_sequence": doc{"sequence_id": sequenceID, "step": 1}}}
	case "deferral_reraise":
		d["blocks"] = []doc{{"type": "questionCard", "question_id": questionID, "text": "Which fixture path should continue?", "subject": subject, "options": []doc{{"option_id": "continue", "label": "Continue", "prepared_answer": "Continue", "defer": false}, {"option_id": "later", "label": "Ask me later", "prepared_answer": "Ask me later", "defer": true}}, "cold_start_sequence": nil}}
	}
	return d
}

func resetChat(tx *docstore.Tx, user docstore.Ref, uid, question, cold, daily, deferral string) error {
	type child struct{ collection, id string }
	var reset []child
	for _, collection := range []string{fixtureIntents, "chat_first_dead_letters", "chat_first_delivery_attempts", fixtureDeferrals} {
		rows, err := fixtureRows(tx, user, collection, "account_generation")
		if err != nil {
			return err
		}
		for _, row := range rows {
			reset = append(reset, child{collection, path.Base(row.Path)})
		}
	}
	reset = append(reset, child{fixtureIntents, question}, child{fixtureIntents, cold}, child{fixtureIntents, daily}, child{fixtureDeferrals, deferral}, child{"chat_first_proactive_state", "budget"})
	seen := map[child]bool{}
	for _, key := range reset {
		if seen[key] {
			continue
		}
		seen[key] = true
		ref, err := docstore.Doc("users", uid, key.collection, key.id)
		if err != nil {
			return err
		}
		if err = tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}
