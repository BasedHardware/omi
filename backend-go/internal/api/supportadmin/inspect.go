package supportadmin

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func output(body any) (apix.Output, error) { return apix.Output{Body: body}, nil }

func (s service) inspect(ctx context.Context, call apix.Call, r route, req request, id string, op Operator) (apix.Output, error) {
	out, runErr := s.inspectTarget(ctx, call, r, &req)
	if runErr == nil && r.auth == apix.AuthSupportCaller {
		action := "lookup"
		if !req.attributes.WindowFrom.IsZero() {
			action = "trace"
		}
		if err := s.ports.Audit.Legacy(ctx, call, LegacyAudit{ActorUID: op.Actor, Action: action, Target: req.target,
			From: req.attributes.WindowFrom, To: req.attributes.WindowTo}); err != nil {
			runErr = unavailable("Support audit unavailable")
		}
	}
	status := 200
	if runErr != nil {
		status = 500
		if refusal, ok := errors.AsType[*apix.Error](runErr); ok {
			status = refusal.Status
		}
	}
	if err := s.ports.Audit.Finish(ctx, call, id, AuditFinish{Target: req.target, Status: status}); err != nil {
		return apix.Output{}, fault(500, reasonAuditIncomplete, map[string]string{
			"code": "support_audit_incomplete", "action_id": id,
		})
	}
	return out, runErr
}

func (s service) inspectTarget(ctx context.Context, call apix.Call, r route, req *request) (apix.Output, error) {
	if err := s.resolve(ctx, call, req); err != nil {
		return apix.Output{}, err
	}
	if req.target.String() != "" {
		state, err := s.readTarget(ctx, call, req.target, r.content)
		if err != nil {
			return apix.Output{}, err
		}
		req.state = state
	}
	return r.run(ctx, call, *req)
}

func (s service) readTarget(ctx context.Context, call apix.Call, uid TargetUID, content bool) (TargetState, error) {
	state, err := s.ports.Targets.ReadTarget(ctx, call, uid)
	if err != nil {
		return TargetState{}, unavailable("target_state_unavailable")
	}
	if content && state.DeletionBlocks {
		return state, fault(409, reasonTargetDeleting, "target_deleting")
	}
	return state, nil
}

func (s service) resolve(ctx context.Context, call apix.Call, req *request) error {
	var owner string
	var err error
	switch req.attributes.TargetSource {
	case "case_ref":
		req.locator, err = s.ports.FairUse.FindCase(ctx, call, req.attributes.CaseRef)
		owner = req.locator.Owner
	case "feedback_event":
		owner, err = s.ports.Feedback.EventOwner(ctx, call, req.attributes.EventID)
	case "diagnostics_ticket":
		owner, err = s.ports.Diagnostics.TicketOwner(ctx, call, req.attributes.TicketID)
	case "email_lookup":
		owner, err = s.ports.Directory.ResolveEmail(ctx, call, req.email)
	default:
		return nil
	}
	message := recordMissing(req.attributes.TargetSource)
	if errors.Is(err, ErrNotFound) {
		return missing(absentRecordMessage(req.attributes))
	}
	if err != nil {
		return unavailable(readFailure(req.attributes.TargetSource))
	}
	uid, ok := ParseTarget(owner)
	if !ok {
		return missing(message)
	}
	req.target = uid
	return nil
}

func absentRecordMessage(attrs Attributes) string {
	switch attrs.Route {
	case "/v1/admin/fair-use/case/{case_ref}":
		return "Case " + attrs.CaseRef + " not found"
	case "/v1/admin/feedback/events/{event_id}/context":
		return "No feedback event " + attrs.EventID
	default:
		return recordMissing(attrs.TargetSource)
	}
}

func recordMissing(source string) string {
	switch source {
	case "case_ref":
		return "Case not found"
	case "feedback_event":
		return "No feedback event"
	case "diagnostics_ticket":
		return "Ticket not found"
	default:
		return "Account not found"
	}
}

func readFailure(source string) string {
	if source == "email_lookup" {
		return "Support lookup unavailable"
	}
	return "Support read unavailable"
}

func readError(err error, absent string) error {
	if errors.Is(err, ErrNotFound) {
		return missing(absent)
	}
	return unavailable("Support read unavailable")
}
