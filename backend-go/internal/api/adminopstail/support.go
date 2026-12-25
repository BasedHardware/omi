package adminopstail

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) operator(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
	q.Note = q.export.Note
	q.Principal = c.Principal().RateKey
	id, err := p.Audit.Start(ctx, c, q.Action)
	if err != nil || id == "" {
		return apix.Output{}, fault(503, "Support audit unavailable")
	}
	q.ID = id
	result, err := p.action(ctx, c, q)
	if finish := p.Audit.Finish(ctx, c, id, err == nil); finish != nil {
		return apix.Output{}, actionError(500, "support_audit_incomplete", id)
	}
	if err != nil {
		if known, ok := errors.AsType[*apix.Error](err); ok {
			if known.Status == 409 {
				return apix.Output{}, actionError(409, "support_action_conflict", id)
			}
			return apix.Output{}, known
		}
		return apix.Output{}, actionError(500, "support_action_failed", id)
	}
	out := Object{"action_id": id, "apply": q.Apply}
	for k, v := range result {
		if k != "action_id" && k != "apply" {
			out[k] = v
		}
	}
	return apix.Output{Status: 200, Body: out}, nil
}

func actionError(status int, reason, id string) *apix.Error {
	e := fault(status, reason)
	e.Detail = Object{"error": reason, "action_id": id}
	return e
}

func (p Ports) action(ctx context.Context, c apix.Call, q request) (Object, error) {
	if q.UID != "" {
		if err := p.Store.Check(ctx, c, q.UID, q.name == "cancel" && q.Apply); err != nil {
			return nil, err
		}
	}
	switch q.name {
	case "resolveAccount":
		uid, err := p.Support.Resolve(ctx, c, q.email)
		if err != nil {
			return nil, err
		}
		if uid == "" {
			return nil, fault(404, "Account not found")
		}
		if err = p.Store.Check(ctx, c, uid, false); err != nil {
			return nil, err
		}
		return Object{"uid": uid}, nil
	case "dossier":
		return p.dossier(ctx, c, q.UID)
	case "trace":
		rows, err := p.Support.Trace(ctx, c, q.UID, q.from, q.to, 51)
		if err != nil {
			return nil, err
		}
		if rows == nil {
			rows = []Object{}
		}
		return Object{"uid": q.UID, "from": q.from, "to": q.to, "rows": rows[:min(50, len(rows))], "truncated": len(rows) > 50}, nil
	case "conversation":
		doc, err := p.Support.Conversation(ctx, c, q.UID, q.Conversation)
		if err != nil {
			return nil, err
		}
		if doc == nil {
			return nil, fault(404, "Conversation not found")
		}
		return conversation(q, doc), nil
	case "retention":
		return p.Support.Retention(ctx, c, q.UID, q.Conversation, q.month)
	case "listHolds", "holdStatus", "place", "release":
		return p.Commands.Holds(ctx, c, q.Action, q.all, q.reviewBy)
	case "credits", "grant", "revoke":
		return p.Commands.Credits(ctx, c, q.Action, q.credit)
	case "exportAccount":
		return p.Storage.Export(ctx, c, q.Action, q.export)
	case "uploads", "cancel":
		return p.Commands.Uploads(ctx, c, q.Action, q.cancel)
	}
	return nil, fault(403, "unsupported command")
}

func (p Ports) dossier(ctx context.Context, c apix.Call, uid string) (Object, error) {
	doc, err := p.Support.Dossier(ctx, c, uid)
	if err != nil {
		return nil, err
	}
	if doc == nil {
		doc = Object{"exists": false}
	}
	unavailable := []string{}
	if doc["exists"] == true {
		for _, k := range []string{"transcription", "transcription_credit", "conversation_health"} {
			data, readErr := p.Support.Section(ctx, c, uid, k)
			doc[k] = data
			if readErr != nil {
				doc[k] = nil
				unavailable = append(unavailable, k)
			}
		}
	}
	doc["unavailable_sections"] = unavailable
	return doc, nil
}

func pick(doc Object, keys ...string) Object {
	out := Object{}
	for _, k := range keys {
		if v, ok := doc[k]; ok {
			out[k] = v
		}
	}
	return out
}
func object(v any) Object {
	if m, ok := v.(Object); ok {
		return m
	}
	return nil
}
func array(v any) []any {
	if a, ok := v.([]any); ok {
		return a
	}
	return nil
}
func text(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}
func (q *request) digest(body []byte) string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte(fmt.Sprintf("%q", []string{q.Command, q.UID, q.email, q.Conversation, q.month, q.from.String(), q.to.String(), q.credit.Namespace, fmt.Sprint(q.all), string(body)}))))
}

func project(items []any, limit int, fields ...string) []Object {
	out := []Object{}
	for _, item := range items[:min(len(items), limit)] {
		if row := object(item); row != nil {
			out = append(out, pick(row, fields...))
		}
	}
	return out
}
func conversation(q request, doc Object) Object {
	meta := pick(doc, "id", "created_at", "started_at", "finished_at", "status", "language", "source", "discarded", "deleted", "visibility", "postprocessing_status")
	if _, ok := meta["postprocessing_status"]; !ok {
		meta["postprocessing_status"] = object(doc["postprocessing"])["status"]
	}
	meta["audio_files"] = len(array(doc["audio_files"]))
	meta["transcript_decoded"] = doc["_recovery_transcript_decoded"]
	s := object(doc["structured"])
	summary := pick(s, "title", "overview", "emoji", "category")
	summary["action_items"] = project(array(s["action_items"]), 100, "description", "completed")
	segments := array(doc["transcript_segments"])
	return Object{"uid": q.UID, "conversation_id": q.Conversation, "metadata": meta, "structured": summary,
		"segments_total": len(segments), "segments_truncated": len(segments) > 2000,
		"transcript_segments": project(segments, 2000, "id", "text", "speaker", "speaker_id", "is_user", "person_id", "start", "end")}
}
