package chatwritestore

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"regexp"
)

// RatingTx permits only the two global Python feedback collections in addition
// to the owner subtree. The adapter must reject cross-owner score replacement.
type RatingTx interface {
	Tx
	Feedback(collection, id string, fields Fields) error
}

func scoreID(id string) string {
	sum := sha256.Sum256([]byte("chat_message" + id))
	sum[6] = sum[6]&15 | 64
	sum[8] = sum[8]&63 | 128
	return fmt.Sprintf("%x-%x-%x-%x-%x", sum[:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
}

func kind(data Fields) string {
	metadata, ok := data["metadata"].(map[string]any)
	if !ok && json.Unmarshal([]byte(str(data["metadata"])), &metadata) != nil {
		metadata = nil
	}
	key := str(metadata["continuityKey"])
	if key == "" {
		key = str(data["client_message_id"])
	}
	match := regexp.MustCompile(`^notification:(?:([A-Za-z0-9_]+):)?[0-9a-fA-F-]{8,}$`).FindStringSubmatch(key)
	if match == nil {
		return ""
	}
	if match[1] == "" {
		return "general"
	}
	return match[1]
}

// Rate applies a rating and writes the score and ledger from the same snapshot.
// Missing or foreign messages are a successful no-op.
func Rate(tx RatingTx, uid, id string, input Fields) (string, error) {
	row, err := message(tx, id)
	if err != nil || row.ID == "" {
		return "", err
	}
	event := maps.Clone(input)
	delete(event, "rating")
	event["uid"], event["surface"], event["target_kind"], event["target_id"] = uid, "chat_text", "chat_message", id
	if app := str(row.Data["app_id"]); app != "" {
		event["app_id"] = app
	} else if plugin := str(row.Data["plugin_id"]); plugin != "" {
		event["app_id"] = plugin
	}
	score := maps.Clone(event)
	for _, field := range []string{"surface", "target_kind", "target_id", "comment"} {
		delete(score, field)
	}
	score["type"], score["message_id"], score["id"] = "chat_message", id, scoreID(id)
	if k := kind(row.Data); k != "" {
		score["notification_kind"] = k
	}
	if err := tx.Feedback("analytics", scoreID(id), score); err != nil {
		return "", err
	}
	for _, k := range []string{"chat_session_id", "langsmith_run_id", "prompt_name", "prompt_commit"} {
		if row.Data[k] != nil {
			event[k] = row.Data[k]
		}
	}
	if row.Data["created_at"] != nil {
		event["target_created_at"] = row.Data["created_at"]
	}
	if n := number(event["value"]); n >= -1 && n <= 1 {
		if err := tx.Feedback("feedback_events", str(event["id"]), event); err != nil {
			return "", err
		}
	}
	row.Data["rating"] = input["rating"]
	return str(row.Data["langsmith_run_id"]), tx.Set("messages", row.ID, row.Data)
}
