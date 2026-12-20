// Package chatsessions declares the staged session and message history API.
package chatsessions

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Timestamp formats Firestore's UTC timestamp as a Pydantic datetime.
type Timestamp struct{ time.Time }

// MarshalJSON emits the UTC instant at the Python response precision.
func (t Timestamp) MarshalJSON() ([]byte, error) {
	format := `"2006-01-02T15:04:05Z"`
	if t.Nanosecond()/1000 != 0 {
		format = `"2006-01-02T15:04:05.000000Z"`
	}
	return t.UTC().AppendFormat(nil, format), nil
}

// Session is the v2 chat-session wire record.
type Session struct {
	ID           string    `json:"id"`
	Title        string    `json:"title"`
	Preview      *string   `json:"preview"`
	CreatedAt    Timestamp `json:"created_at"`
	UpdatedAt    Timestamp `json:"updated_at"`
	AppID        *string   `json:"app_id"`
	PluginID     *string   `json:"plugin_id"`
	MessageCount int64     `json:"message_count"`
	Starred      bool      `json:"starred"`
	Channel      *string   `json:"channel"`
	ChannelLink  *string   `json:"channel_link_id"`
	Surface      *string   `json:"surface"`
}

// CreateSession carries optional first-party title and app association.
type CreateSession struct {
	Title *string
	AppID *string
}

// SessionList holds the session filter and requested window.
type SessionList struct {
	AppID   *string
	Starred *bool
	Limit   int
	Offset  int
}

// SessionPatch holds the fields supplied by the caller.
type SessionPatch struct {
	ID      string
	Title   *string
	Starred *bool
}

// MessageScope selects an explicit session or an app partition.
type MessageScope struct {
	AppID     *string
	SessionID string
}

// MessageQuery holds the history filters and pagination state.
type MessageQuery struct {
	MessageScope
	Limit  int
	Offset int
	Cursor string
}

// Message is the projected Python Message response. The adapter fills the
// declared wire fields and their defaults without returning Firestore internals.
type Message map[string]any

// ReconcilePage carries the history rows and the last inspected document cursor.
type ReconcilePage struct {
	Messages   []Message `json:"messages"`
	NextCursor *string   `json:"next_cursor"`
	HasMore    bool      `json:"has_more"`
}

// Status acknowledges a successful deletion.
type Status struct {
	Status string `json:"status"`
}

// Deleted reports the number of messages cleared during a request.
type Deleted struct {
	Status
	Count int `json:"deleted_count"`
}

// Count reports the number of messages outside the reported subset.
type Count struct {
	Count int64 `json:"count"`
}

// SessionStore owns session headers and their message cascade.
type SessionStore interface {
	Create(context.Context, apix.Call, CreateSession) (Session, error)
	List(context.Context, apix.Call, SessionList) ([]Session, error)
	Get(context.Context, apix.Call, string) (Session, error)
	Patch(context.Context, apix.Call, SessionPatch) (Session, error)
	Delete(context.Context, apix.Call, string) (Status, error)
}

// MessageStore owns history, reconciliation, clear and message counts.
type MessageStore interface {
	Messages(context.Context, apix.Call, MessageQuery) ([]Message, error)
	Reconcile(context.Context, apix.Call, MessageQuery) (ReconcilePage, error)
	Clear(context.Context, apix.Call, MessageScope) (Deleted, error)
	Count(context.Context, apix.Call, struct{}) (Count, error)
}

// Closed response reasons emitted by the chat draft.
const (
	SessionMissing apix.Reason = "chat_session_missing"
	InvalidCursor  apix.Reason = "chat_cursor_invalid"
	HistoryGated   apix.Reason = "chat_history_gated"
	// ThumbnailUnsigned is a page holding a chat file thumbnail apid cannot sign: Python's
	// signed URL cache could not answer it and this process has no signer.
	ThumbnailUnsigned apix.Reason = "chat_thumbnail_unsigned"
	StoreFailed       apix.Reason = "chat_store_failed"
)

// Reasons returns the closed response reasons registered with apix.
func Reasons() []apix.Reason {
	return []apix.Reason{SessionMissing, InvalidCursor, HistoryGated, ThumbnailUnsigned, StoreFailed}
}

// Unit mounts the draft on the shared authenticated API shell.
func Unit(sessionsStore SessionStore, messageStore MessageStore) apix.Unit {
	const sessions = "/v2/chat-sessions"
	const session = sessions + "/{session_id}"
	// Both history endpoints can cache signed thumbnail URLs in Python.
	const messages = "/v2/desktop/messages"
	return apix.Unit{Name: "chat-sessions", Reasons: Reasons(),
		Routes: []apix.Route{
			route(apix.EffectMutation, "POST", sessions, true, decodeCreate, sessionsStore.Create),
			route(apix.EffectPureRead, "GET", sessions, false, decodeSessionList, sessionsStore.List),
			route(apix.EffectPureRead, "GET", session, false, decodeID, sessionsStore.Get),
			route(apix.EffectMutation, "PATCH", session, true, decodePatch, sessionsStore.Patch),
			route(apix.EffectMutation, "DELETE", session, false, decodeID, sessionsStore.Delete),
			route(apix.EffectReadWithCache, "GET", messages, false, decodeMessages, messageStore.Messages),
			route(apix.EffectReadWithCache, "GET", messages+"/reconcile", false, decodeReconcile, messageStore.Reconcile),
			route(apix.EffectMutation, "DELETE", messages, false, func(in apix.Input) (MessageScope, *apix.Error) {
				return messageScope(in), nil
			}, messageStore.Clear),
			route(apix.EffectPureRead, "GET", "/v1/users/stats/chat-messages", false, func(apix.Input) (struct{}, *apix.Error) {
				return struct{}{}, nil
			}, messageStore.Count),
		}}
}

func route[Req, Resp any](effect apix.Effect, method, path string, body bool, decode func(apix.Input) (Req, *apix.Error),
	handle func(context.Context, apix.Call, Req) (Resp, error)) apix.Route {
	p := apix.Policy{
		Effect: effect,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainChat,
	}
	if body {
		p.MaxBodyBytes = 32 << 10
		p.JSONBody = true
	}
	return apix.Route{Method: method, Pattern: path, Policy: p,
		Handle: apix.Typed(decode, handle, func(out Resp) apix.Output { return apix.Output{Body: out} })}
}
