package adminopstail

import (
	"context"
	"errors"
	"time"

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
	record := Outcome{Summary: Object{}}
	result, err := p.action(ctx, c, q, &record)
	if err != nil && record.ErrorType == "" {
		record.ErrorType = "HTTPException"
	}
	if finish := p.Audit.Finish(ctx, c, id, record); finish != nil {
		return apix.Output{}, actionError(500, "support_audit_incomplete", id)
	}
	if err != nil {
		if known, ok := errors.AsType[*apix.Error](err); ok {
			if known.Status == 409 {
				if detail, ok := known.Detail.(string); ok {
					return apix.Output{}, actionError(409, detail, id)
				}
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

func (p Ports) action(ctx context.Context, c apix.Call, q request, record *Outcome) (Object, error) {
	if q.UID != "" && q.name != "grant" {
		if err := p.Store.Check(ctx, c, q.UID, q.name == "cancel" && q.Apply); err != nil {
			return nil, err
		}
	}
	switch q.name {
	case "resolveAccount":
		uid, err := p.Inspections.Resolve(ctx, c, q.email)
		if err != nil {
			record.ErrorType = "ValueError"
			return nil, err
		}
		record.Summary["found"] = uid != ""
		if uid == "" {
			return nil, fault(404, "Account not found")
		}
		if err = p.Store.Check(ctx, c, uid, false); err != nil {
			return nil, err
		}
		return Object{"uid": uid}, nil
	case "dossier":
		return p.dossier(ctx, c, q.UID, record)
	case "trace":
		return p.trace(ctx, c, q, record)
	case "revoke":
		return p.revoke(ctx, c, q, record)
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
		if q.month == "" && q.monthPresent {
			record.ErrorType = "ArgumentTypeError"
			return nil, errors.New("empty month")
		}
		return p.Retention(ctx, c, q.UID, q.Conversation, q.month, record)
	case "listHolds":
		return p.listHolds(ctx, c, q.all, record)
	case "holdStatus", "place", "release":
		return p.Commands.Holds(ctx, c, q.Action, q.all, q.reviewBy)
	case "credits":
		return p.balance(ctx, c, q, record)
	case "grant":
		return p.grant(ctx, c, q, record)
	case "exportAccount":
		return p.Storage.Export(ctx, c, q.Action, q.export)
	case "uploads":
		return p.uploadListing(ctx, c, q.UID, record)
	case "cancel":
		return p.Commands.Uploads(ctx, c, q.Action, q.cancel)
	}
	return nil, fault(403, "unsupported command")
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
func actionStamp(t time.Time) string {
	if t.Nanosecond() == 0 {
		return t.UTC().Format("2006-01-02 15:04:05+00:00")
	}
	return t.UTC().Format("2006-01-02 15:04:05.000000+00:00")
}

func (p Ports) trace(ctx context.Context, c apix.Call, q request, record *Outcome) (Object, error) {
	rows, err := p.Inspections.Trace(ctx, c, q.UID, q.from, q.to, 51)
	if err != nil {
		record.ErrorType = "ValidationError"
		if err.Error() == "missing conversation status" {
			record.ErrorType = "KeyError"
		}
		return nil, err
	}
	truncated := len(rows) > 50
	if rows == nil {
		rows = []Object{}
	}
	rows = rows[:min(50, len(rows))]
	failed := 0
	for _, row := range rows {
		if row["failed"] == true {
			failed++
		}
	}
	record.Summary = Object{"rows": len(rows), "failed": failed, "truncated": truncated}
	return Object{"uid": q.UID, "from": actionStamp(q.from), "to": actionStamp(q.to), "rows": rows, "truncated": truncated}, nil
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
