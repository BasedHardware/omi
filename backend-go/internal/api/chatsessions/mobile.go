package chatsessions

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// MobileStore resolves mobile history and applies owner-scoped moderation.
type MobileStore interface {
	MobileMessages(context.Context, apix.Call, MessageQuery) ([]Message, error)
	Report(context.Context, apix.Call, string) (ReportResponse, error)
	Deliver(context.Context, apix.Call, DeviceResult) (Status, error)
	Rate(context.Context, apix.Call, Rating) (Status, error)
	Save(context.Context, apix.Call, SaveRequest) (Saved, error)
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

// Mobile keeps mobile routes independently selectable from desktop sync.
func Mobile(store MobileStore, shares ShareStore, journal Journal) apix.Unit {
	return apix.Unit{Name: "chat-data", Reasons: Reasons(), Routes: []apix.Route{
		route(apix.EffectReadWithCache, "GET", "/v2/messages", false, decodeMobile, store.MobileMessages),
		deviceRoute(store),
		validationRoute(journal),
		journalRoute(journal, "/v1/chat/materialize-prompts"), journalRoute(journal, "/v2/chat/materialize-prompts"), journalRoute(journal, "/v1/chat/deferrals"),
		sharedRoute(shares),
		route(apix.EffectMutation, "POST", "/v2/messages/share", true, decodeShare, shares.Share),
		saveRoute(store),
		ratingRoute(store, true), ratingRoute(store, false),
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
