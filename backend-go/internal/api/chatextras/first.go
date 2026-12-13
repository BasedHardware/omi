package chatextras

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type fence struct {
	Surface    string   `json:"source_surface"`
	Generation *integer `json:"control_generation"`
	Owner      string   `json:"owner_fence"`
}

func (f fence) valid() bool {
	return f.Surface == "main_chat" && stable(f.Owner) && f.Generation != nil && *f.Generation >= 0
}

func (p Ports) capability(ctx context.Context, c apix.Call, f fence) string {
	if f.Owner != c.Tenant() {
		return "capability_unavailable"
	}
	gen, err := p.Journal.Generation(ctx, c)
	if err != nil {
		return "capability_unavailable"
	}
	if gen != int64(*f.Generation) {
		return "generation_mismatch"
	}
	return ""
}

func reject(code string) apix.Output {
	return reply(200, object{"accepted": false, "code": code, "blocks": []object{}})
}

func (p Ports) available(ctx context.Context, c apix.Call, b block) bool {
	for _, ref := range b.refs {
		var ok bool
		var err error
		switch ref.Kind {
		case "cold_start":
			return false
		case "memory":
			ok, err = p.Retrieval.Memory(ctx, c, ref.ID)
		default:
			ok, err = p.Journal.Available(ctx, c, ref.Kind, ref.ID)
		}
		if err != nil || !ok {
			return false
		}
	}
	return true
}

func (p Ports) validate(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	var r struct {
		fence
		Run     string            `json:"run_id"`
		Attempt string            `json:"attempt_id"`
		Blocks  []json.RawMessage `json:"blocks"`
	}
	if !json.Valid(in.Body) || hasNullBody(in.Body) {
		return validation(in.Body), nil
	}
	if !decode(in.Body, &r, true) || !r.valid() || !stable(r.Run) || !stable(r.Attempt) || len(r.Blocks) < 1 || len(r.Blocks) > 8 {
		return reject("invalid_request"), nil
	}
	blocks := make([]block, len(r.Blocks))
	for i, raw := range r.Blocks {
		b, ok := parseBlock(raw)
		if !ok {
			return reject("invalid_request"), nil
		}
		blocks[i] = b
	}
	if code := p.capability(ctx, c, r.fence); code != "" {
		return reject(code), nil
	}
	for _, b := range blocks {
		if !p.available(ctx, c, b) {
			return reject("entity_unavailable"), nil
		}
	}
	seen := map[string]bool{}
	out := []object{}
	for _, b := range blocks {
		raw, err := canonical(b.data)
		if err != nil {
			return apix.Output{}, err
		}
		sum := sha256.Sum256([]byte(fmt.Sprintf("%s:%d:%s", c.Tenant(), *r.Generation, raw)))
		id := fmt.Sprintf("cfb_%x", sum[:12])
		if seen[id] {
			return reject("invalid_request"), nil
		}
		seen[id] = true
		var row object
		if err = json.Unmarshal([]byte(raw), &row); err != nil {
			return apix.Output{}, err
		}
		row["id"] = id
		out = append(out, row)
	}
	return reply(200, object{"accepted": true, "code": "accepted", "blocks": out}), nil
}

func hasNullBody(body []byte) bool {
	var raw any
	return decode(body, &raw, false) && raw == nil
}

type prompts struct {
	fence
	Foreground flag `json:"window_foreground"`
	Loaded     flag `json:"initial_page_loaded"`
	Receipts   []struct {
		ID      string `json:"intent_id"`
		Receipt string `json:"receipt_id"`
	} `json:"receipts"`
	Rejections []struct {
		ID      string `json:"intent_id"`
		Code    string `json:"code"`
		Message string `json:"message"`
	} `json:"rejections"`
	Deferrals []struct {
		ID   string `json:"intent_id"`
		Code string `json:"code"`
	} `json:"deferrals"`
	Terminals []struct {
		ID      string `json:"sequence_id"`
		Receipt string `json:"receipt_id"`
		State   string `json:"terminal_state"`
	} `json:"cold_start_sequence_terminal_receipts"`
}

func (r prompts) valid() bool {
	if !r.fence.valid() || max(len(r.Receipts), len(r.Rejections), len(r.Deferrals), len(r.Terminals)) > 16 {
		return false
	}
	seen := map[string]bool{}
	unique := uniqueID(seen)
	return r.outcomes(unique, seen)
}

func uniqueID(seen map[string]bool) func(string) bool {
	return func(id string) bool {
		if seen[id] {
			return false
		}
		seen[id] = true
		return stable(id)
	}
}

func (r prompts) outcomes(unique func(string) bool, seen map[string]bool) bool {
	for _, v := range r.Receipts {
		if !unique(v.ID) || !stable(v.Receipt) {
			return false
		}
	}
	for _, v := range r.Rejections {
		if !unique(v.ID) || !regexp.MustCompile("^[a-z0-9_]{1,64}$").MatchString(v.Code) || length(v.Message) > 300 {
			return false
		}
	}
	for _, v := range r.Deferrals {
		if !unique(v.ID) || v.Code != "tail_question" && v.Code != "streaming_tail" {
			return false
		}
	}
	clear(seen)
	for _, v := range r.Terminals {
		if !unique(v.ID) || !stable(v.Receipt) || v.State != "completed" && v.State != "abandoned" {
			return false
		}
	}
	return true
}

func parsePrompt(body []byte, version int) (fence, string, bool) {
	if version == 0 {
		var r struct {
			fence
			Key      string   `json:"continuity_key"`
			Subject  subject  `json:"subject"`
			Question question `json:"question"`
		}
		ok := decode(body, &r, true) && r.valid() && stable(r.Key) && r.Question.valid() && r.Subject == r.Question.Subject && r.Subject.Kind != "cold_start"
		return r.fence, r.Key, ok
	}
	var r prompts
	ok := decode(body, &r, true) && r.valid() && !hasNull(body, "window_foreground", "initial_page_loaded", "receipts", "rejections", "deferrals", "cold_start_sequence_terminal_receipts")
	return r.fence, "", ok
}

func (p Ports) materialize(version int) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		f, key, ok := parsePrompt(in.Body, version)
		if !ok {
			fields := []string{"source_surface", "control_generation", "owner_fence"}
			if version == 0 {
				fields = append(fields, "continuity_key", "subject", "question")
			}
			return validation(in.Body, fields...), nil
		}
		switch p.capability(ctx, c, f) {
		case "capability_unavailable":
			return detail(404, "Not found"), nil
		case "generation_mismatch":
			return detail(409, "account generation mismatch"), nil
		}
		if version == 0 {
			return reply(200, object{"deferral_id": p.Journal.DeferralID(c.Tenant(), key), "due_at": p.Clock.Now().UTC().Truncate(time.Microsecond), "state": "released"}), nil
		}
		body := object{"intents": []object{}}
		if version == 2 {
			body["receipt_outcomes"] = []object{}
			body["rejection_outcomes"] = []object{}
		}
		return reply(200, body), nil
	}
}
