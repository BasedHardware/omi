package chatwrite

import (
	"cmp"
	"context"
	"crypto/sha256"
	"fmt"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func uuid(seed string) string {
	sum := sha256.Sum256([]byte(seed))
	sum[6] = sum[6]&15 | 64
	sum[8] = sum[8]&63 | 128
	return fmt.Sprintf("%x-%x-%x-%x-%x", sum[:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
}

func sessionPatch(in apix.Input, create bool) (Fields, error) {
	body, err := decode(in)
	if err != nil {
		return nil, err
	}
	title, err := optional[string](body, "title", "string_type")
	if err != nil {
		return nil, err
	}
	patch := Fields{}
	if title != nil {
		if utf8.RuneCountInString(*title) > 500 {
			return nil, invalid("string_too_long", "title")
		}
		if !create || *title != "" {
			patch["title"] = *title
		}
	}
	if create {
		app, err := optional[string](body, "app_id", "string_type")
		if err != nil {
			return nil, err
		}
		if app != nil && utf8.RuneCountInString(*app) > 200 {
			return nil, invalid("string_too_long", "app_id")
		}
		value := nullable(app)
		patch["app_id"], patch["plugin_id"] = value, value
	} else {
		starred, err := optional[bool](body, "starred", "bool_parsing")
		if err != nil {
			return nil, err
		}
		if starred != nil {
			patch["starred"] = *starred
		}
	}
	return patch, nil
}

func (p Ports) session(create bool) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		patch, err := sessionPatch(in, create)
		if err != nil {
			return apix.Output{}, err
		}
		id := in.Path("session_id")
		if create {
			id = uuid(c.Operation("session"))
		}
		result, ok, err := p.Sessions.Session(ctx, c, id, patch, create, p.Clock.Now().UTC())
		if err != nil {
			return apix.Output{}, err
		}
		if !ok {
			return fail(404, "Chat session not found")
		}
		return apix.Output{Body: result}, nil
	}
}

func (p Ports) drop(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	_, err := p.Sessions.Delete(ctx, c, in.Path("session_id"), nil, true)
	return apix.Output{Body: Fields{"status": "ok"}}, err
}

func (p Ports) clear(ctx context.Context, c apix.Call, target InitialRequest) error {
	id := target.SessionID
	if _, err := p.Sessions.Delete(ctx, c, id, target.AppID, false); err != nil {
		return err
	}
	if id == "" {
		return nil
	}
	files, err := p.Sessions.Attachments(ctx, c, id)
	if err != nil {
		return err
	}
	if len(files) > 0 {
		if err := p.Blobs.Remove(ctx, c, c.Operation("cleanup"), files); err != nil {
			return err
		}
	}
	return p.Sessions.Cleanup(ctx, c, id, files, !target.Explicit)
}

func (p Ports) initial(clearHistory, v2 bool) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		app := cmp.Or(query(in, "app_id"), query(in, "plugin_id"))
		var scope any
		if app != "" && (!clearHistory || app != "null") {
			scope = app
		}
		id := ""
		if v2 {
			id = query(in, "chat_session_id")
		}
		return p.start(ctx, c, id, scope, clearHistory)
	}
}

func (p Ports) start(ctx context.Context, c apix.Call, id string, scope any, clearHistory bool) (apix.Output, error) {
	op := c.Operation(fmt.Sprintf("initial:%v:%q", scope, id))
	mid := uuid(op)
	prior, found, err := p.Messages.Saved(ctx, c, mid)
	if err != nil {
		return apix.Output{}, err
	}
	if found {
		return p.greeting(ctx, c, prior)
	}
	target, ownerApp, ok, err := p.Sessions.Target(ctx, c, id, scope)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok {
		return fail(404, "Chat session not found")
	}
	req := InitialRequest{Operation: op, SessionID: target, AppID: ownerApp, Explicit: id != ""}
	if clearHistory {
		if err = p.clear(ctx, c, req); err != nil {
			return apix.Output{}, err
		}
		if !req.Explicit {
			req.SessionID, _, _, err = p.Sessions.Target(ctx, c, "", ownerApp)
			if err != nil {
				return apix.Output{}, err
			}
		}
	}
	return p.generate(ctx, c, req, mid)
}

func (p Ports) generate(ctx context.Context, c apix.Call, req InitialRequest, mid string) (apix.Output, error) {
	fallback := uuid(req.Operation + ":session")
	req.SessionID = cmp.Or(req.SessionID, fallback)
	g, err := p.Services.Initial(ctx, c, req)
	if err != nil {
		return apix.Output{}, err
	}
	if g.StoredText == "" || g.Protection == "" {
		return fail(500, "Failed to create initial message")
	}
	msg := Fields{"id": mid, "text": g.StoredText, "data_protection_level": g.Protection, "sender": "ai", "type": "text",
		"app_id": req.AppID, "plugin_id": req.AppID, "created_at": p.Clock.Now().UTC(), "from_external_integration": false,
		"files_id": []string{}, "files": []Fields{}, "reported": false, "memories_id": []string{}, "content_blocks": []Fields{}}
	for _, key := range []string{"report_reason", "session_id", "langsmith_run_id", "prompt_name", "prompt_commit", "rating", "metadata", "evidence", "client_message_id", "message_source", "journal_revision", "chart_data"} {
		msg[key] = nil
	}
	stored, ok, err := p.Messages.Initial(ctx, c, req.SessionID, fallback, msg)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok {
		return fail(404, "Chat session not found")
	}
	return p.greeting(ctx, c, stored)
}

func (p Ports) greeting(ctx context.Context, c apix.Call, stored Fields) (apix.Output, error) {
	plain, err := p.Services.Reveal(ctx, c, stored)
	if err != nil {
		return apix.Output{}, err
	}
	// The stored row can acquire internal fields after the first response.
	view := Fields{}
	for _, key := range []string{
		"id", "sender", "created_at", "type", "app_id", "plugin_id", "chat_session_id", "session_id",
		"from_external_integration", "reported", "report_reason", "rating", "data_protection_level",
		"langsmith_run_id", "prompt_name", "prompt_commit", "metadata", "evidence", "client_message_id",
		"message_source", "journal_revision", "chart_data", "memories_id", "content_blocks", "files_id",
	} {
		view[key] = stored[key]
	}
	view["files"] = []Fields{}
	view["text"] = plain
	view["memories"] = []Fields{}
	return apix.Output{Body: view}, nil
}

func nullable(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}
