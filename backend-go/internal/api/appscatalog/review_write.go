package appscatalog

import (
	"context"
	"encoding/json"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ReviewWriter reads Python's shared review set before replacing a review.
type ReviewWriter interface {
	AvailableApp(context.Context, apix.Call, string) (map[string]any, error)
	Reviews(context.Context, apix.Call, []string) (map[string][]rules.ReviewEntry, error)
	PutReview(context.Context, apix.Call, string, string, map[string]any) error
}

// DisplayName looks up the signed-in reviewer's or developer's public name.
type DisplayName func(context.Context, apix.Call) string

type reviewWriter struct {
	store  ReviewWriter
	clock  clock.Clock
	sender Delivery
	name   DisplayName
}

// ReviewUnit serves ratings and developer replies.
func ReviewUnit(store ReviewWriter, c clock.Clock, sender Delivery, name DisplayName) apix.Unit {
	p := policy(true, apix.EffectMutation)
	p.AuthActivity = apix.AuthWithActivityHooks
	p.JSONBody = true
	p.MaxBodyBytes = 1 << 20
	w := reviewWriter{store, c, sender, name}
	const path = "/v1/apps/{app_id}/review"
	return apix.Unit{Name: "app-reviews", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: "/v1/apps/review", Policy: p, Handle: w.change("post")},
		{Method: "PATCH", Pattern: path, Policy: p, Handle: w.change("edit")},
		{Method: "PATCH", Pattern: path + "/reply", Policy: p, Handle: w.change("reply")},
	}}
}

func reviewInput(in apix.Input, op string) (string, map[string]any, error) {
	id := in.Path("app_id")
	var issues []apix.Issue
	if op == "post" {
		q := query{in: in}
		var ok bool
		if id, ok = q.last("app_id"); !ok {
			issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"query", "app_id"}, Msg: "Field required"})
		}
	}
	var raw any
	if len(in.Body) > 0 {
		if err := json.Unmarshal(in.Body, &raw); err != nil {
			return "", nil, apix.BadJSON(0)
		}
	}
	data, ok := raw.(map[string]any)
	switch {
	case raw == nil:
		issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	case !ok:
		issues = append(issues, apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: raw})
	default:
		issues = append(issues, reviewIssues(data, op == "reply")...)
	}
	if len(issues) > 0 {
		return "", nil, apix.Invalid(issues...)
	}
	return id, data, nil
}

func reviewIssues(data map[string]any, reply bool) []apix.Issue {
	var issues []apix.Issue
	names := []string{"score", "review", "username", "response"}
	if reply {
		names = []string{"reviewer_uid", "response"}
	}
	for _, name := range names {
		value, exists := data[name]
		issue := apix.Issue{Loc: []any{"body", name}, Input: value}
		switch {
		case !exists && (reply || name == "score"):
			issue.Type, issue.Msg, issue.Input = "missing", "Field required", data
		case name == "score":
			if _, ok := value.(bool); ok {
				continue
			}
			if _, ok := asFloat(value); ok {
				continue
			}
			issue.Type, issue.Msg = "float_type", "Input should be a valid number"
			if _, ok := value.(string); ok {
				issue.Type, issue.Msg = "float_parsing", "Input should be a valid number, unable to parse string as a number"
			}
		case !reply && value == nil:
			continue
		default:
			if _, ok := value.(string); ok {
				continue
			}
			issue.Type, issue.Msg = "string_type", "Input should be a valid string"
		}
		issues = append(issues, issue)
	}
	return issues
}

func reviewTarget(app *App, uid, op string, data map[string]any) (string, error) {
	if op == "reply" {
		if app.owner() != uid {
			return "", refusal(403, apix.ReasonForbidden, "You are not authorized to reply to this app review")
		}
		reviewer, ok := data["reviewer_uid"].(string)
		if !ok || reviewer == "" {
			return "", refusal(422, apix.ReasonInvalidRequest, "Reviewer UID is required")
		}
		if body, ok := data["response"].(string); !ok || strings.TrimSpace(body) == "" {
			return "", refusal(422, apix.ReasonInvalidRequest, "Response is required")
		}
		return reviewer, nil
	}
	if app.owner() == uid {
		return "", refusal(403, apix.ReasonForbidden, "You are not authorized to review your own app")
	}
	if app.Private {
		return "", refusal(403, apix.ReasonForbidden, "You are not authorized to review this app")
	}
	return uid, nil
}

func (w reviewWriter) change(op string) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		id, data, err := reviewInput(in, op)
		if err != nil {
			return apix.Output{}, err
		}
		row, err := w.store.AvailableApp(ctx, c, id)
		if err != nil {
			return apix.Output{}, refused(err)
		}
		app, ok := BuildApp(row)
		if !ok {
			return apix.Output{}, notFound()
		}
		reviewer, err := reviewTarget(&app, c.Tenant(), op, data)
		if err != nil {
			return apix.Output{}, err
		}
		sets, err := w.store.Reviews(ctx, c, []string{id})
		if err != nil {
			return apix.Output{}, refused(err)
		}
		var old map[string]any
		for _, entry := range sets[id] {
			if entry.Reviewer == reviewer {
				old = entry.Fields
				break
			}
		}
		fields, err := updatedReview(op, reviewer, isoUTC(w.clock.Now()), data, old)
		if err != nil {
			return apix.Output{}, err
		}
		if err = w.store.PutReview(ctx, c, id, reviewer, fields); err != nil {
			return apix.Output{}, refused(err)
		}
		w.notify(ctx, c, &app, id, reviewer, op, fields)
		return apix.Output{Body: map[string]string{"status": "ok"}}, nil
	}
}

func updatedReview(op, reviewer, now string, data, old map[string]any) (map[string]any, error) {
	if op != "post" && len(old) == 0 {
		return nil, refusal(404, ReasonAppNotFound, "Review not found")
	}
	if op == "reply" {
		old["response"] = data["response"]
		old["responded_at"] = now
		if score, ok := old["score"]; ok {
			old["score"] = rules.ClampScore(score)
		}
		return old, nil
	}
	score := rules.ClampScore(data["score"])
	if math.IsNaN(score) {
		score = 5
	}
	fields := map[string]any{"score": score, "review": "", "username": "", "response": "", "rated_at": now, "uid": reviewer}
	for _, k := range []string{"review", "username"} {
		if data[k] != nil {
			fields[k] = data[k]
		}
	}
	if response, ok := old["response"]; ok {
		fields["response"] = response
	}
	if present(old["responded_at"]) {
		fields["responded_at"] = old["responded_at"]
	}
	if op == "edit" {
		rated, ok := old["rated_at"]
		if !ok {
			return nil, internalRefusal(ReasonRecordMalformed)
		}
		fields["rated_at"], fields["updated_at"] = rated, now
		if username, exists := old["username"]; exists && data["username"] == nil {
			fields["username"] = username
		}
	}
	return fields, nil
}

func (w reviewWriter) notify(ctx context.Context, c apix.Call, app *App, id, reviewer, op string, fields map[string]any) {
	target, key, kind, fallback := app.owner(), "review", "new_app_review", "A user"
	if op == "reply" {
		target, key, kind, fallback = reviewer, "response", "app_review_reply", "The developer"
	}
	body, ok := fields[key].(string)
	if !ok || body == "" {
		return
	}
	name := w.name(ctx, c)
	if name == "" {
		name = fallback
	}
	title := name + " reviewed " + app.Name
	if op == "reply" {
		title = name + " (" + app.Name + ")"
	}
	w.sender.Deliver(ctx, c, target, title, body, map[string]string{"app_id": id, "type": kind, "navigate_to": "/apps/" + id})
}
