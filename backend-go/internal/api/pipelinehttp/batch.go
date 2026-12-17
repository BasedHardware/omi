package pipelinehttp

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) worker(ctx context.Context, c apix.Call, w Work, b Object, in apix.Input) (apix.Output, error) {
	if p.Stage != "dev" && p.Stage != "prod" {
		return detail(503, "Sync runtime stage is unavailable"), nil
	}
	if w.Action == batch+"metrics" {
		if p.ReadOnlyMetrics {
			w.Step = "refresh"
		} else {
			w.Step = "periodic"
		}
		return p.run(ctx, c, w)
	}
	if b["stage"] != "prod" && b["stage"] != "dev" {
		return apix.Output{}, invalid(b, "stage")
	}
	req := Batch{Stage: p.Stage, Action: strings.TrimPrefix(w.Action, batch)}
	if err := decodeBatch(&req, b); err != nil {
		return apix.Output{}, err
	}
	if b["stage"] != p.Stage {
		return detail(409, "Worker stage mismatch"), nil
	}
	switch req.Action {
	case "commit-wake":
		return p.wake(ctx, c, list(b["owner_ids"]))
	case "recover-quarantine", "shadow-project", "shadow-recover", "reconcile":
		if req.Action == "recover-quarantine" && !p.Recovery {
			return retry("kill_switch_off"), nil
		}
		w.ID, w.Payload = str(b["segment_id"]), object(b["payload"])
		return p.run(ctx, c, w)
	case "authorize-compute":
		if in.Header != nil {
			req.Budget = in.Header("X-Omi-Admission-Seconds")
		}
	}
	r, err := p.Store.Batch(ctx, c, req)
	if err != nil {
		return apix.Output{}, err
	}
	switch req.Action {
	case "pull":
		return response(200, Object{"leases": r.Leases}), nil
	case "heartbeat":
		return response(200, Object{"accepted": r.Accepted}), nil
	case "authorize-compute":
		return response(200, Object{"allowed": r.Accepted, "retry_after": r.Retry, "held_reason": r.Held}), nil
	default:
		return response(200, Object{"accepted": len(r.Accepted) > 0}), nil
	}
}

func (p Ports) wake(ctx context.Context, c apix.Call, owners []any) (apix.Output, error) {
	seen := map[string]bool{}
	accepted := 0
	for _, v := range owners {
		owner := str(v)
		if !id(v) || seen[owner] || p.CommitWake == nil || !p.CommitWake(owner) {
			continue
		}
		seen[owner] = true
		cl, err := p.Store.Claim(ctx, c, Work{Owner: owner, Action: batch + "commit-wake", Stage: p.Stage})
		if err != nil {
			return apix.Output{}, err
		}
		if cl.Stop == "" {
			if err = p.Dispatcher.Dispatch(ctx, c, Wake{Kind: "commit", Owner: owner, Key: cl.Work.Operation}); err != nil {
				return apix.Output{}, err
			}
			accepted++
		}
	}
	return response(200, Object{"accepted": accepted}), nil
}

func checkKeys(r *Batch, b Object) error {
	keys := map[string][]string{"pull": {"capacity", "limit"}, "heartbeat": {"leases"}, "authorize-compute": {"leases"}, "complete": {"result", "token"}, "fail": {"segment_id", "token"}, "shadow-project": {"segment_id", "payload"}, "commit-wake": {"owner_ids"}, "reconcile": {}}
	fields, ok := keys[r.Action]
	if !ok {
		fields = []string{"segment_id"}
	}
	for k, v := range b {
		if k != "stage" && !slices.Contains(fields, k) {
			return apix.Invalid(apix.Issue{Type: "extra_forbidden", Loc: []any{"body", k}, Msg: "Extra inputs are not permitted", Input: v})
		}
	}
	return nil
}

func decodeBatch(r *Batch, b Object) error {
	if err := checkKeys(r, b); err != nil {
		return err
	}
	switch r.Action {
	case "reconcile":
		return nil
	case "pull":
		return capacity(r, b)
	case "heartbeat", "authorize-compute":
		return leases(r, b)
	case "commit-wake":
		a := list(b["owner_ids"])
		if len(a) < 1 || len(a) > 32 {
			return invalid(b, "owner_ids")
		}
		for _, v := range a {
			if _, ok := v.(string); !ok {
				return invalid(b, "owner_ids")
			}
		}
		return nil
	case "complete":
		r.Result = object(b["result"])
		if !validResult(r.Result) {
			return invalid(b, "result")
		}
	case "shadow-project":
		if object(b["payload"]) == nil {
			return invalid(b, "payload")
		}
	}
	key := b["segment_id"]
	if r.Action == "complete" {
		key = r.Result["segment_id"]
	}
	if !id(key) {
		return invalid(b, "segment_id")
	}
	if (r.Action == "complete" || r.Action == "fail") && !bounded(b["token"]) {
		return invalid(b, "token")
	}
	r.Leases = []Lease{{SegmentID: str(key), Token: str(b["token"])}}
	return nil
}

func capacity(r *Batch, b Object) error {
	m := object(b["capacity"])
	if _, ok := b["limit"]; !ok {
		b["limit"] = float64(8)
	}
	if !integer(b["limit"], 1, 32) {
		return invalid(b, "limit")
	}
	if _, ok := m["observed_at"]; !ok {
		return invalid(b, "capacity")
	}
	if _, ok := m["reserved_fresh_slots"]; !ok {
		m["reserved_fresh_slots"] = float64(0)
	}
	if _, ok := m["max_item_seconds"]; !ok {
		m["max_item_seconds"] = float64(7200)
	}
	if !number(m["observed_at"]) || !number(m["max_item_seconds"]) || !integer(m["available_slots"], -1<<31, 1<<31) || !integer(m["reserved_fresh_slots"], -1<<31, 1<<31) {
		return invalid(b, "capacity")
	}
	r.Capacity = Capacity{int(num(b["limit"])), int(num(m["available_slots"])), int(num(m["reserved_fresh_slots"])), num(m["observed_at"]), num(m["max_item_seconds"])}
	return nil
}

func leases(r *Batch, b Object) error {
	a := list(b["leases"])
	if len(a) < 1 || len(a) > 32 {
		return invalid(b, "leases")
	}
	for _, v := range a {
		m := object(v)
		if len(m) != 2 || !id(m["segment_id"]) || !bounded(m["token"]) {
			return invalid(b, "leases")
		}
		r.Leases = append(r.Leases, Lease{str(m["segment_id"]), str(m["token"])})
	}
	return nil
}

func validResult(m Object) bool {
	if !id(m["segment_id"]) || str(m["result_uri"]) == "" || len(str(m["result_uri"])) > 2048 {
		return false
	}
	if _, ok := m["outcome"]; !ok {
		m["outcome"] = "success"
	}
	if !slices.Contains([]string{"unknown", "success", "silence", "no_recoverable_speech"}, str(m["outcome"])) {
		return false
	}
	if d := m["worker_image_digest"]; d != nil && !matches(d, "^sha256:[a-f0-9]{64}$") {
		return false
	}
	for k, v := range m {
		if v == nil || !slices.Contains([]string{"outcome", "segment_id", "result_uri", "language_receipt", "worker_image_digest"}, k) {
			delete(m, k)
		}
	}
	return m["language_receipt"] == nil || language(object(m["language_receipt"]))
}

func language(m Object) bool {
	counts := object(m["scripts"])
	if len(m) != 7 || len(counts) != 4 || num(m["version"]) != 1 || !integer(m["word_count"], 0, 100000000) || !integer(m["letters"], 0, 100000000) {
		return false
	}
	if !matches(m["route"], "^(parakeet|modulate|soniox|live_record|multilingual_recovery|none|other)$") {
		return false
	}
	sum := 0.0
	for _, k := range []string{"latin", "cyrillic", "greek", "other"} {
		if !integer(counts[k], 0, 100000000) {
			return false
		}
		sum += num(counts[k])
	}
	if sum != num(m["letters"]) {
		return false
	}
	script := "latin"
	switch str(m["language"]) {
	case "und", "unsupported":
		return m["incompatible_letters"] == nil
	case "bg", "ru", "uk":
		script = "cyrillic"
	case "el":
		script = "greek"
	default:
		if !matches(m["language"], "^(cs|da|de|en|es|et|fi|fr|hr|hu|it|lt|lv|mt|nl|pl|pt|ro|sk|sl|sv)$") {
			return false
		}
	}
	return m["incompatible_letters"] == sum-num(counts[script])
}
