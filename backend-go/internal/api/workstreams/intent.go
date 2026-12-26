package workstreams

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Intent carries one task or goal origin and its generation-scoped retry key.
type Intent struct {
	Mutation
	TaskID, GoalID, Anchor string
	Title, Objective       *string
}

// IntentReceipt identifies the original task and stream on retries.
type IntentReceipt struct {
	ID       string    `json:"receipt_id" firestore:"receipt_id"`
	StreamID string    `json:"workstream_id" firestore:"workstream_id"`
	TaskID   string    `json:"task_id" firestore:"task_id"`
	GoalID   *string   `json:"goal_id" firestore:"goal_id"`
	Created  bool      `json:"newly_created" firestore:"newly_created"`
	At       time.Time `json:"created_at" firestore:"created_at"`
}

// IntentStore commits a source link and its receipt together.
type IntentStore interface {
	ResolveIntent(context.Context, apix.Call, Intent) (IntentReceipt, error)
}

// IntentUnit requires the action-item writer fence and full mode.
func IntentUnit(store IntentStore) apix.Unit {
	p := workflowWritePolicy()
	p.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	p.AuthActivity = apix.AuthWithActivityHooks
	route := apix.Route{Method: "POST", Pattern: "/v1/work-intents", Policy: p, Handle: apix.Typed(decodeIntent, func(ctx context.Context, c apix.Call, in Intent) (IntentReceipt, error) {
		receipt, err := store.ResolveIntent(ctx, c, in)
		return receipt, workflowError(err)
	}, jsonResponse[IntentReceipt])}
	return apix.Unit{Name: "work-intents", Routes: []apix.Route{route}, Reasons: []apix.Reason{reasonWorkflowMissing, reasonWorkflowConflict, reasonBlankID}}
}

func decodeIntent(in apix.Input) (Intent, *apix.Error) {
	headers, err := mutationHeaders(in)
	if err != nil {
		return Intent{}, err
	}
	d, err := requestBody(in.Body)
	if err != nil {
		return Intent{}, err
	}
	var result Intent
	result.Mutation = headers
	origin, ok := d.payload["origin"].(string)
	if !ok {
		origin = ""
	}
	switch origin {
	case "task":
		result.TaskID = d.requiredText("task_id", 1, 128)
		result.Title = d.text("title", 0, 256, false)
		result.Objective = d.text("objective", 0, 2048, false)
		d.extras("origin", "task_id", "title", "objective")
	case "goal":
		result.GoalID = d.requiredText("goal_id", 1, 128)
		result.Title = d.text("title", 1, 256, true)
		result.Objective = d.text("objective", 1, 2048, true)
		result.Anchor = d.requiredText("anchor_task_description", 1, 2000)
		d.extras("origin", "goal_id", "title", "objective", "anchor_task_description")
	default:
		issue := apix.Issue{Type: "union_tag_not_found", Loc: []any{"body"}, Msg: "Unable to extract tag using discriminator 'origin'", Context: map[string]any{"discriminator": "'origin'"}, Input: d.payload}
		if raw, ok := d.payload["origin"]; ok {
			issue.Type = "union_tag_invalid"
			issue.Context = map[string]any{"discriminator": "'origin'", "tag": fmt.Sprint(raw), "expected_tags": "'task', 'goal'"}
			issue.Msg = fmt.Sprintf("Input tag '%v' found using 'origin' does not match any of the expected tags: 'task', 'goal'", raw)
		}
		return Intent{}, apix.Invalid(issue)
	}
	if len(d.issues) == 0 && !stableID(result.TaskID+result.GoalID) {
		d.add(origin+"_id", "string_pattern_mismatch", "Input should match pattern '^[A-Za-z0-9][A-Za-z0-9._:-]*$'")
	}
	for i := range d.issues {
		issue := &d.issues[i]
		issue.Loc = append([]any{"body", origin}, issue.Loc[1:]...)
	}
	if err = d.finish(); err != nil {
		return Intent{}, err
	}
	if strings.TrimSpace(headers.Key) == "" {
		return Intent{}, &apix.Error{Status: 400, Reason: reasonBlankID, Detail: "idempotency_key must not be empty or whitespace"}
	}
	return result, nil
}
