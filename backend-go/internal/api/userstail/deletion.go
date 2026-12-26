package userstail

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// DeleteRequest is the owner-supplied account intent.
type DeleteRequest struct {
	Grace, EraseNow bool
	Reason, Details string
}

// AccountActions owns deletion admission, restore and the authenticated wipe callback.
type AccountActions interface {
	Start(context.Context, apix.Call, DeleteRequest) (time.Time, error)
	Restore(context.Context, apix.Call) (string, error)
	Wipe(context.Context, apix.Call, string) (string, error)
}

// DeletionUnit is only used by isolated HTTP replay.
func DeletionUnit(a AccountActions) apix.Unit {
	owner := apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateOpen, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainAuth, MaxBodyBytes: 1 << 20, Effect: apix.EffectMutation}
	restore := owner
	restore.MaxBodyBytes = apix.BodyNone
	task := owner
	task.Auth, task.Deletion, task.Timeout, task.Surface = []apix.AuthClass{apix.AuthInternalOIDC}, apix.GateNone, apix.TimeoutAccountDeletionWipe, apix.SurfaceInternalTask
	h := accountHandler{a}
	return apix.Unit{Name: "account-actions", Reasons: []apix.Reason{"tail_refusal", "task_retry"}, Routes: []apix.Route{
		route("POST", "/v1/users/account-deletion-wipes/run", task, h.wipe),
		route("DELETE", "/v1/users/delete-account", owner, h.start),
		route("POST", "/v1/users/restore-account", restore, h.restore),
	}}
}

type accountHandler struct{ AccountActions }

func (a accountHandler) wipe(ctx context.Context, c call, in input) (output, error) {
	var data object
	valid := json.Unmarshal(in.Body, &data) == nil
	job, ok := data["job_id"].(string)
	if !valid || !ok || job == "" {
		return dropped("invalid_payload"), nil
	}
	if data["speaker_evidence_verification"] != nil {
		return retryWipe(), nil
	}
	status, err := a.Wipe(ctx, c, job)
	if err == nil {
		return wipeReply(status), nil
	}
	return retryWipe(), nil
}
func wipeReply(status string) output {
	switch status {
	case "locked", "running", "retry":
		return output{Status: 409, Reason: "task_retry", Body: object{"status": status}}
	case "acked":
		return output{Body: object{"status": status, "job_status": "completed"}}
	case "done", "failed_final", "blocked_legal_hold", "blocked_operational_hold":
		return output{Body: object{"status": status}}
	default:
		return dropped(status)
	}
}

func dropped(reason string) output {
	return output{Body: object{"status": "dropped", "reason": reason}}
}

func retryWipe() output {
	return output{Status: 500, Reason: "task_retry", Body: object{"status": "retry"}}
}

func (a accountHandler) restore(ctx context.Context, c call, _ input) (output, error) {
	status, err := a.Restore(ctx, c)
	if err != nil {
		return output{}, Refuse(503, "Could not restore account. Please retry.")
	}
	if status != "restored" {
		return output{}, Refuse(409, object{"code": "account_deletion_not_restorable", "status": status})
	}
	return output{Body: object{"status": status, "restored": true, "billing_cancelled": true}}, nil
}

func (a accountHandler) start(ctx context.Context, c call, in input) (output, error) {
	req, err := deleteInput(in)
	if err != nil {
		return output{}, err
	}
	due, err := a.Start(ctx, c, req)
	if err != nil {
		return output{}, err
	}
	var at *time.Time
	if !due.IsZero() {
		at = &due
	}
	return output{Body: object{"status": "ok", "message": "Account deletion started", "pending_deletion": at != nil, "wipe_at": at}}, nil
}

func deleteInput(in input) (DeleteRequest, error) {
	var req DeleteRequest
	var issues []apix.Issue
	if _, ok := query(in, "grace"); ok {
		req.Grace, issues = apix.QueryBool(in, "grace")
	}
	var value any
	if len(in.Body) > 0 && json.Unmarshal(in.Body, &value) != nil {
		return req, apix.BadJSON(0)
	}
	body, ok := value.(object)
	if !ok && value != nil {
		issues = append(issues, apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: value})
	}
	for _, f := range []struct {
		key string
		dst *string
	}{{"reason", &req.Reason}, {"reason_details", &req.Details}} {
		if text, valid := body[f.key].(string); valid {
			*f.dst = text
		} else if body[f.key] != nil {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", f.key}, Msg: "Input should be a valid string", Input: body[f.key]})
		}
	}
	if v, present := body["erase_now"]; present {
		var bad []apix.Issue
		req.EraseNow, bad = eraseNow(v)
		issues = append(issues, bad...)
	}
	if len(issues) > 0 {
		return req, apix.Invalid(issues...)
	}
	return req, nil
}

func eraseNow(v any) (bool, []apix.Issue) {
	issue := apix.Issue{Type: "bool_type", Loc: []any{"body", "erase_now"}, Msg: "Input should be a valid boolean", Input: v}
	switch x := v.(type) {
	case bool:
		return x, nil
	case float64:
		if x == 0 || x == 1 {
			return x == 1, nil
		}
		if float64(int64(x)) == x {
			issue.Type = "bool_parsing"
		}
	case string:
		switch strings.ToLower(x) {
		case "1", "true", "t", "yes", "y", "on":
			return true, nil
		case "0", "false", "f", "no", "n", "off":
			return false, nil
		}
		issue.Type = "bool_parsing"
	}
	if issue.Type == "bool_parsing" {
		issue.Msg += ", unable to interpret input"
	}
	return false, []apix.Issue{issue}
}
