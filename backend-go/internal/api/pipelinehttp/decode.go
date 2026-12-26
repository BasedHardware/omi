package pipelinehttp

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func response(code int, b Object) apix.Output { return apix.Output{Status: code, Body: b} }
func detail(code int, msg string) apix.Output { return response(code, Object{"detail": msg}) }
func status(code int, name, reason string) apix.Output {
	b := Object{"status": name}
	if reason != "" {
		b["reason"] = reason
	}
	return response(code, b)
}

func retry(reason string) apix.Output    { return status(409, "retry", reason) }
func str(v any) string                   { return as[string](v) }
func object(v any) Object                { return as[Object](v) }
func list(v any) []any                   { return as[[]any](v) }
func length(v any) int                   { return utf8.RuneCountInString(str(v)) }
func bounded(v any) bool                 { return length(v) > 0 && length(v) <= 128 }
func id(v any) bool                      { return bounded(v) && !strings.Contains(str(v), "/") && v != "." && v != ".." }
func matches(v any, pattern string) bool { return regexp.MustCompile(pattern).MatchString(str(v)) }
func number(v any) bool                  { _, ok := v.(float64); return ok }
func num(v any) float64                  { return as[float64](v) }
func integer(v any, low, high int) bool {
	n, ok := v.(float64)
	return ok && n >= float64(low) && n <= float64(high) && n == float64(int(n))
}

func only(b Object, keys ...string) bool {
	for k := range b {
		if !slices.Contains(keys, k) {
			return false
		}
	}
	return true
}

func invalid(b Object, k string) error {
	v, ok := b[k]
	kind, msg := "value_error", "Invalid value"
	if !ok {
		kind, msg = "missing", "Field required"
	}
	return apix.Invalid(apix.Issue{Type: kind, Msg: msg, Loc: []any{"body", k}, Input: v})
}

func timestamp(v any) time.Time {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", time.DateOnly} {
		if t, e := time.Parse(layout, str(v)); e == nil {
			return t
		}
	}
	return time.Time{}
}

func (p Ports) handle(ctx context.Context, c apix.Call, path string, in apix.Input) (apix.Output, error) {
	if path == user+"task-presence" {
		return p.presence(ctx, c, in.Body)
	}
	b := Object{}
	if policy(path).MaxBodyBytes != apix.BodyNone {
		if err := json.Unmarshal(in.Body, &b); err != nil || b == nil {
			switch path {
			case final, enrich + "run", batch + "provider-stt/run":
				b = Object{}
			default:
				if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
					return apix.Output{}, apix.BadJSON(max(0, syntax.Offset-1))
				}
				return apix.Output{}, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Object required"})
			}
		}
	}
	if scope(path) == "" {
		return p.userCall(ctx, c, path, b, in)
	}
	w := Work{Action: path, Stage: p.Stage}
	if in.Header != nil {
		w.TaskName = in.Header("X-CloudTasks-TaskName")
		w.Queue = in.Header("X-CloudTasks-QueueName")
		if n, e := strconv.ParseInt(in.Header("X-CloudTasks-TaskRetryCount"), 10, 32); e == nil {
			w.RetryCount = max(n, 0)
		}
	}
	switch {
	case strings.HasPrefix(path, v3):
		return p.builder(ctx, c, w, b)
	case path == final || path == enrich+"run" || path == batch+"provider-stt/run":
		return p.delivery(ctx, c, w, b)
	case path == enrich+"sweep":
		if p.ForeignEnrichment {
			return status(200, "foreign_runtime", ""), nil
		}
		return p.run(ctx, c, w)
	default:
		return p.worker(ctx, c, w, b, in)
	}
}

func (p Ports) delivery(ctx context.Context, c apix.Call, w Work, b Object) (apix.Output, error) {
	w.Kind = str(b["kind"])
	switch {
	case w.Action == batch+"provider-stt/run":
		if len(b) != 3 || w.Kind != "provider_stt" || !id(b["row_id"]) || !id(b["wake_token"]) {
			return status(400, "malformed", ""), nil
		}
		w.ID, w.Token = str(b["row_id"]), str(b["wake_token"])
	case w.Action == enrich+"run" || w.Kind == "sync_reprocess":
		if len(b) != 3 || !slices.Contains([]string{"enrichment", "sync_reprocess", "batch_final_pass"}, w.Kind) || !matches(b["key"], "^[a-f0-9]{64}$") || !matches(b["task_token"], "^[a-f0-9]{32}$") {
			return status(400, "invalid_enrichment_task", ""), nil
		}
		if w.Action != final && p.ForeignEnrichment && w.Kind != "batch_final_pass" {
			return status(200, "foreign_runtime", ""), nil
		}
		w.ID, w.Token = str(b["key"]), str(b["task_token"])
	default:
		if len(b) != 2 || !id(b["job_id"]) || !integer(b["dispatch_generation"], 1, 1<<53) {
			return status(200, "dropped", "invalid_payload"), nil
		}
		w.ID, w.Generation = str(b["job_id"]), int64(num(b["dispatch_generation"]))
		w.Kind = "finalize"
		for _, prefix := range []string{"merge", "quiet"} {
			if strings.HasPrefix(w.ID, prefix+"-") {
				w.Kind = prefix
			}
		}
	}
	return p.run(ctx, c, w)
}

func (p Ports) builder(ctx context.Context, c apix.Call, w Work, b Object) (apix.Output, error) {
	if w.Action == v3+"sweep" || w.Action == v3+"legacy-users" {
		return p.run(ctx, c, w)
	}
	if !id(b["uid"]) {
		return apix.Output{}, invalid(b, "uid")
	}
	w.Owner = str(b["uid"])
	if w.Action == v3+"backfill" {
		return p.backfill(ctx, c, w, b)
	}
	if b["cid"] != nil && !id(b["cid"]) {
		return apix.Output{}, invalid(b, "cid")
	}
	w.Conversation = str(b["cid"])
	if w.Action == v3+"reconcile" {
		if err := p.reconcile(&w, b); err != nil {
			return apix.Output{}, err
		}
		if w.Step == "outline_open" && w.Conversation == "" {
			return detail(422, "Missing outline recovery conversation ID"), nil
		}
	}
	return p.run(ctx, c, w)
}

func (p Ports) reconcile(w *Work, b Object) error {
	if t := b["trigger"]; t != nil && t != "native_manual_ready" && (t != "settlement_deadline" || p.Settlement == nil || !p.Settlement(w.Owner)) {
		return invalid(b, "trigger")
	}
	if b["stage"] != nil && b["stage"] != "summary" && b["stage"] != "outline_open" {
		return invalid(b, "stage")
	}
	if b["lane"] != nil && b["lane"] != "user" {
		return invalid(b, "lane")
	}
	if v := b["finish_landed_at"]; v != nil {
		t, err := time.Parse(time.RFC3339Nano, str(v))
		if err != nil {
			return invalid(b, "finish_landed_at")
		}
		w.Finish = t
	}
	if a := list(b["card_wake_ms"]); b["card_wake_ms"] != nil && (len(a) != 2 || !integer(a[0], -1<<53, 1<<53) || !integer(a[1], -1<<53, 1<<53)) {
		return invalid(b, "card_wake_ms")
	}
	w.Trigger, w.Step, w.Lane = str(b["trigger"]), str(b["stage"]), str(b["lane"])
	return nil
}

func as[T any](v any) T {
	if value, ok := v.(T); ok {
		return value
	}
	var zero T
	return zero
}

func (p Ports) backfill(ctx context.Context, c apix.Call, w Work, b Object) (apix.Output, error) {
	if !matches(b["run_id"], "^[A-Za-z0-9-]{1,64}$") {
		return apix.Output{}, invalid(b, "run_id")
	}
	if !integer(b["partition"], 0, 10000) {
		return apix.Output{}, invalid(b, "partition")
	}
	if phase, ok := b["phase"]; ok && phase != "derive" && phase != "drain" {
		return apix.Output{}, invalid(b, "phase")
	}
	if !p.Backfill {
		return detail(404, "Backfill is disabled"), nil
	}
	w.RunID, w.Partition, w.Phase = str(b["run_id"]), int(num(b["partition"])), str(b["phase"])
	if w.Phase == "" {
		w.Phase = "derive"
	}
	return p.run(ctx, c, w)
}
