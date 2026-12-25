// Package chatread declares the dark GET routes of the Python chat router.
package chatread

import (
	"context"
	"errors"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Name matches the unit directory.
const Name = "chatread"

type row = map[string]any

// ThumbnailCache is the optional derived Redis cache. TTL values are seconds.
// A cache failure must never hide a successfully signed URL.
type ThumbnailCache interface {
	Lookup(context.Context, apix.Call, string) (url string, ttl int64, err error)
	Save(context.Context, apix.Call, string, string, int64) error
}

// Ports are filled at composition time. Shared must read only the share
// owner's fenced snapshot. Sign receives an owner-checked storage path.
type Ports struct {
	Cache   ThumbnailCache
	History func(context.Context, apix.Call, string, string, int, int) ([]row, bool, error)
	Shared  func(context.Context, apix.Call, string) (uid, name string, rows []row, found bool, err error)
	Codec   crypt.Codec
	Bucket  string
	Sign    func(context.Context, apix.Call, string) (string, error)
}

const (
	missingSession apix.Reason = "chat_session_missing"
	missingShare   apix.Reason = "chat_share_missing"
	unavailable    apix.Reason = "chat_share_unavailable"
)

// Reasons lists the closed error labels for these routes.
func Reasons() []apix.Reason { return []apix.Reason{missingSession, missingShare, unavailable} }

// Unit declares both routes without mounting them.
func Unit(p Ports) (apix.Unit, error) {
	if p.History == nil || p.Shared == nil || p.Sign == nil {
		return apix.Unit{}, errors.New("chatread: missing read or signing port")
	}
	history := apix.FirstPartyReadPolicy(apix.DomainChat, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	history.Effect = apix.EffectReadWithCache
	public := apix.Policy{Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, Timeout: apix.TimeoutDefault,
		RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone, DataDomain: apix.DomainChat, Surface: apix.SurfaceSharedPublic, Effect: apix.EffectPureRead}
	return apix.Unit{Name: Name, Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v2/messages", Policy: history, Handle: apix.Typed(decode, p.history, encode[[]row])},
		{Method: "GET", Pattern: "/v2/messages/shared/{token}", Policy: public, Handle: apix.Typed(token, p.shared, encode[row])},
	}}, nil
}

func encode[T any](v T) apix.Output             { return apix.Output{Body: v} }
func token(in apix.Input) (string, *apix.Error) { return in.Path("token"), nil }

type page struct {
	app, session  string
	limit, offset int
}

func decode(in apix.Input) (page, *apix.Error) {
	app, _ := apix.QueryString(in, "app_id")
	if app == "" {
		app, _ = apix.QueryString(in, "plugin_id")
	}
	if app == "null" {
		app = ""
	}
	session, _ := apix.QueryString(in, "chat_session_id")
	limit, a := number(in, "limit", 100, 1)
	offset, b := number(in, "offset", 0, 0)
	if a = append(a, b...); len(a) > 0 {
		return page{}, apix.Invalid(a...)
	}
	return page{app, session, limit, offset}, nil
}

func number(in apix.Input, key string, fallback, lower int) (int, []apix.Issue) {
	if len(in.Query(key)) == 0 {
		return fallback, nil
	}
	n, issues := apix.QueryInt(in, key)
	if len(issues) > 0 {
		return 0, issues
	}
	raw, _ := apix.QueryString(in, key)
	issue := apix.Issue{Loc: []any{"query", key}, Input: raw}
	switch {
	case n < lower:
		issue.Type = "greater_than_equal"
		issue.Msg = "Input should be greater than or equal to " + strconv.Itoa(lower)
	case key == "limit" && n > 1000:
		issue.Type = "less_than_equal"
		issue.Msg = "Input should be less than or equal to 1000"
	default:
		return n, nil
	}
	return 0, []apix.Issue{issue}
}

func (p Ports) history(ctx context.Context, c apix.Call, q page) ([]row, error) {
	rows, found, err := p.History(ctx, c, q.app, q.session, q.limit, q.offset)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, &apix.Error{Status: 404, Reason: missingSession, Detail: "Chat session not found"}
	}
	messages := make([]row, 0, len(rows))
	for _, raw := range rows {
		if msg, valid := p.message(c.Tenant(), raw, false); valid {
			p.thumbnails(ctx, c, msg)
			messages = append(messages, msg)
		}
	}
	return messages, nil
}

func (p Ports) shared(ctx context.Context, c apix.Call, key string) (row, error) {
	uid, name, rows, found, err := p.Shared(ctx, c, key)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: unavailable, Detail: "Shared chat unavailable"}
	}
	if !found {
		return nil, &apix.Error{Status: 404, Reason: missingShare, Detail: "Share link expired or not found"}
	}
	messages := make([]row, 0, len(rows))
	for _, raw := range rows {
		if msg, valid := p.message(uid, raw, true); valid {
			messages = append(messages, row{"id": msg["id"], "text": msg["text"], "sender": msg["sender"], "created_at": msg["created_at"]})
		}
	}
	return row{"messages": messages, "count": len(messages), "sender_name": name}, nil
}
