package chatextras

import (
	"context"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Turn is supplied context, never a stored message.
type Turn struct {
	Text   string `json:"text"`
	Sender string `json:"sender"`
}

// Draft has no session or citation mode.
type Draft struct {
	Turns     []Turn
	AppID     *string
	Platform  string
	CreatedAt time.Time
}

// Retrieval resolves accessible, deserializable apps and canonical memories.
type Retrieval interface {
	App(context.Context, apix.Call, string) (string, error)
	Memory(context.Context, apix.Call, string) (bool, error)
}

// Generator drains the stateless stream and returns its final answer and callback reason.
type Generator interface {
	Reply(context.Context, apix.Call, Draft) (string, string, error)
}

func draftRequest(body []byte) (Draft, bool) {
	var req struct {
		Text    string  `json:"text"`
		History []Turn  `json:"history"`
		App     *string `json:"app_id"`
	}
	if !decode(body, &req, false) || hasNull(body, "history") || len(req.History) > 50 || req.App != nil && length(*req.App) > 200 {
		return Draft{}, false
	}
	turns := req.History
	turns = append(turns, Turn{Text: req.Text, Sender: "human"})
	for _, t := range turns {
		if t.Text == "" || length(t.Text) > 100000 || t.Sender != "ai" && t.Sender != "human" {
			return Draft{}, false
		}
	}
	if req.App != nil && (*req.App == "" || *req.App == "null") {
		req.App = nil
	}
	return Draft{Turns: turns, AppID: req.App}, true
}

func (p Ports) generate(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	if o := p.limit(ctx, c, "chat:send_message", 120, 3600, false); o.Status != 0 {
		return o, nil
	}
	d, ok := draftRequest(in.Body)
	if !ok {
		return validation(in.Body, "text"), nil
	}
	d.Platform = in.Header("X-App-Platform")
	if _, o := p.budget(ctx, c, "chat_agent", d.Platform); o.Status != 0 {
		return o, nil
	}
	if d.AppID != nil {
		id, err := p.Retrieval.App(ctx, c, *d.AppID)
		if err != nil {
			return apix.Output{}, err
		}
		if id == "" {
			return detail(404, object{"error": "app_not_found"}), nil
		}
		d.AppID = &id
	}
	d.CreatedAt = p.Clock.Now().UTC()
	answer, reason, err := p.Generator.Reply(ctx, c, d)
	if err != nil {
		reason = "stream_failure"
	}
	if reason == "" && answer == "" {
		reason = "no_answer"
	}
	if reason != "" {
		return detail(502, object{"error": reason}), nil
	}
	return reply(200, object{"text": regexp.MustCompile(`\[\p{Nd}+\]`).ReplaceAllString(answer, ""), "app_id": d.AppID}), nil
}

// Receipt contains only the public block. Missing and conflict are internal outcomes.
type Receipt struct {
	Status string         `json:"status"`
	Block  map[string]any `json:"block"`
}

func (p Ports) undo(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	id := in.Path("receipt_id")
	missing := detail(404, "Receipt not found")
	if !regexp.MustCompile("^[a-f0-9]{32}$").MatchString(id) {
		return missing, nil
	}
	r, err := p.Store.Undo(ctx, c, id)
	if err != nil {
		return apix.Output{}, err
	}
	switch r.Status {
	case "missing":
		return missing, nil
	case "conflict":
		return detail(409, "Receipt can no longer be undone"), nil
	}
	return reply(200, r), nil
}
