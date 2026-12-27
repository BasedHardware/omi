package chatsessions

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// MobileStore resolves mobile history and applies owner-scoped moderation.
type MobileStore interface {
	Save(context.Context, apix.Call, SaveRequest) (Saved, error)
	MobileMessages(context.Context, apix.Call, MessageQuery) ([]Message, error)
	Report(context.Context, apix.Call, string) (ReportResponse, error)
	Deliver(context.Context, apix.Call, DeviceResult) (Status, error)
}

// ShareStore issues and resolves public links.
type ShareStore interface {
	Share(context.Context, apix.Call, []string) (Link, error)
	Shared(context.Context, apix.Call, string) (SharedChat, error)
}

// ReportResponse uses the mobile message field instead of desktop status.
type ReportResponse struct {
	Message string `json:"message"`
}

// Model limits in models/chat_first.py, allowing a JSON surrogate pair
// per code point plus space for keys, punctuation and the request envelope.
const (
	escapedRuneBytes    = 12
	stableIDChars       = 128
	reviewItemChars     = stableIDChars + 1000 + 64
	reviewCardChars     = 128 + 32 + 8*reviewItemChars
	validationBodyBytes = escapedRuneBytes*(3*stableIDChars+8*reviewCardChars) + (64 << 10)

	// Each of the four lists holds 16 entries. One deferred question
	// (300 characters and four options) also fits this budget.
	receiptChars    = 2 * stableIDChars
	rejectionChars  = stableIDChars + 64 + 300
	deferralChars   = stableIDChars + len("streaming_tail")
	terminalChars   = 2*stableIDChars + len("completed")
	outboxBodyBytes = int64(escapedRuneBytes*16*(receiptChars+rejectionChars+deferralChars+terminalChars) + (32 << 10))

	// ShareChatMessagesRequest has no count or ID length bound. Use the
	// existing transport ceiling for saves and device results.
	unboundedBodyBytes = 1 << 20
)

// Mobile keeps mobile routes independently selectable from desktop sync.
func Mobile(store MobileStore, shares ShareStore, journal Journal) apix.Unit {
	share := route(apix.EffectMutation, "POST", "/v2/messages/share", true, decodeShare, shares.Share)
	share.Policy.MaxBodyBytes = unboundedBodyBytes
	return apix.Unit{Name: "chat-data", Reasons: Reasons(), Routes: []apix.Route{
		route(apix.EffectReadWithCache, "GET", "/v2/messages", false, decodeMobile, store.MobileMessages),
		deviceRoute(store),
		saveRoute(store),
		validationRoute(journal),
		journalRoute(journal, "/v1/chat/materialize-prompts"), journalRoute(journal, "/v2/chat/materialize-prompts"), journalRoute(journal, "/v1/chat/deferrals"),
		sharedRoute(shares),
		share,
		route(apix.EffectMutation, "POST", "/v2/messages/{message_id}/report", false, func(in apix.Input) (string, *apix.Error) { return in.Path("message_id"), nil }, store.Report),
	}}
}

func decodeMobile(in apix.Input) (MessageQuery, *apix.Error) {
	req, err := decodeMessages(in)
	if req.AppID == nil || *req.AppID == "" {
		req.AppID = query(in, "plugin_id")
	}
	if req.AppID != nil && (*req.AppID == "null" || *req.AppID == "") {
		req.AppID = nil
	}
	req.SessionID = ""
	if id := query(in, "chat_session_id"); id != nil {
		req.SessionID = *id
	}
	return req, err
}
