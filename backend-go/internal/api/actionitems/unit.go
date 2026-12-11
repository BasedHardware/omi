// Package actionitems is the HTTP unit for a user's action items: 18 live routes of
// backend/routers/action_items.py. It decodes, decides with the pure rules in its rules
// package, and reaches Firestore, Redis and the queue only through the ports in ports.go.
// The behaviour it reproduces, where it departs and why are in
// docs/ports/action-items/DESIGN.md.
package actionitems

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Config is the unit's typed configuration, parsed once by the binary.
type Config struct {
	Clock clock.Clock
	// ShareBaseURL is the origin share links are minted under (OMI_SHARE_BASE_URL), with
	// no trailing slash.
	ShareBaseURL string
	// ListBudget is how long a list read may keep starting pages (OMI_LIST_READ_BUDGET_SECONDS).
	ListBudget time.Duration
	// ListMaxDocuments is the document allowance of a list read (OMI_LIST_READ_MAX_DOCUMENTS).
	ListMaxDocuments int
	// RefuseStaleClient refuses the list to the stale hot-loop client build
	// (ACTION_ITEMS_LIST_STALE_CLIENT_REFUSE).
	RefuseStaleClient bool
}

// Defaults of the Python code, used when the environment names no value.
const (
	DefaultShareBaseURL     = "https://h.omi.me"
	DefaultListBudget       = 24 * time.Second
	DefaultListMaxDocuments = 25000
)

// ShareBaseURL normalizes a configured share origin as backend/utils/share_links.py does:
// blank means the default, a value with no scheme gets https, a trailing slash is dropped.
func ShareBaseURL(raw string) (string, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		raw = DefaultShareBaseURL
	}
	if !strings.Contains(raw, "://") {
		raw = "https://" + raw
	}
	raw = strings.TrimRight(raw, "/")
	if _, host, _ := strings.Cut(raw, "://"); host == "" || strings.ContainsAny(raw, " \t\r\n") {
		return "", errors.New("action items: the share base URL has no host")
	}
	return raw, nil
}

// unit holds what the handlers share. It is immutable after Unit returns.
type unit struct {
	p   Ports
	cfg Config
}

// ReadOnly binds item, conversation and shared-link lookups without opening
// the page cache, client throttle or writer.
func ReadOnly(reader Reader, conversations Conversations, shares Shares, search Search, c clock.Clock) (apix.Unit, error) {
	if reader == nil || conversations == nil || shares == nil || search == nil || c == nil {
		return apix.Unit{}, errors.New("action items: missing read port or clock")
	}
	u := unit{p: Ports{Reader: reader, Conversations: conversations, Shares: shares, Search: search},
		cfg: Config{Clock: c, ListBudget: DefaultListBudget, ListMaxDocuments: DefaultListMaxDocuments}}
	return apix.Unit{Name: "action-items", Routes: u.routes(), Reasons: Reasons()}.PureReads(), nil
}

// Unit returns the action-items unit. It does no I/O.
func Unit(p Ports, cfg Config) (apix.Unit, error) {
	if p.Reader == nil || p.Conversations == nil || p.Writer == nil || p.Cache == nil || p.Shares == nil ||
		p.Search == nil || p.Directory == nil || p.Throttle == nil || p.Links == nil {
		return apix.Unit{}, errors.New("action items: every port is required")
	}
	if cfg.Clock == nil || cfg.ShareBaseURL == "" || cfg.ListBudget <= 0 || cfg.ListMaxDocuments <= 0 {
		return apix.Unit{}, errors.New("action items: a clock, a share base URL and a positive list budget are required")
	}
	u := unit{p: p, cfg: cfg}
	return apix.Unit{Name: "action-items", Routes: u.routes(), Reasons: Reasons()}, nil
}

// Body bounds. Python sets none of its own; these are sized to the largest body each
// contract allows (400 creates of 4,096 characters, 10,000 ids of 128 characters).
const (
	bodyItem  = 1 << 20
	bodyBatch = 8 << 20
)

func user(effect apix.Effect, maxBody int64, headers ...string) apix.Policy {
	return apix.Policy{Effect: effect,
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems,
		Headers: headers,
	}
}

func (u unit) routes() []apix.Route {
	listPolicy := user(apix.EffectReadWithCache, apix.BodyNone, "User-Agent", "If-None-Match")
	// backend/utils/rate_limit_config.py:196; the limiter fails open as Python's does.
	listPolicy.RateLimit = apix.RateLimit{
		Name: "action_items:list", Subject: apix.SubjectUID, Max: 12, Window: time.Minute, Outage: apix.OutageAllow,
	}
	countPolicy := user(apix.EffectPureRead, apix.BodyNone)
	countPolicy.DataDomain = apix.DomainConversations // backend/route_policy_manifest.yaml
	public := apix.Policy{Effect: apix.EffectPureRead,
		Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceSharedPublic,
		DataDomain: apix.DomainActionItems,
	}
	output := func(o apix.Output) apix.Output { return o }
	conversation := pathValue("conversation_id")
	item := pathValue("action_item_id")
	return []apix.Route{
		{Method: "PATCH", Pattern: "/v1/action-items/batch", Policy: user(apix.EffectMutation, bodyBatch),
			Handle: apix.Typed(body(rules.ParseReorder), u.reorder, receipt)},
		{Method: "GET", Pattern: "/v1/action-items/pending-sync", Policy: user(apix.EffectPureRead, apix.BodyNone),
			Handle: apix.Typed(noInput, u.pendingSync, json200)},
		{Method: "PATCH", Pattern: "/v1/action-items/sync-batch", Policy: user(apix.EffectMutation, bodyBatch),
			Handle: apix.Typed(body(rules.ParseSync), u.syncBatch, receipt)},
		{Method: "POST", Pattern: "/v1/action-items", Policy: user(apix.EffectMutation, bodyItem, headerIdempotencyKey),
			Handle: apix.Typed(decodeCreate, u.create, json200)},
		{Method: "GET", Pattern: "/v1/action-items", Policy: listPolicy,
			Handle: apix.Typed(decodeList, u.list, output)},
		{Method: "GET", Pattern: "/v1/action-items/search", Policy: user(apix.EffectPureRead, apix.BodyNone),
			Handle: apix.Typed(decodeSearch, u.search, json200)},
		{Method: "GET", Pattern: "/v1/action-items/ids", Policy: user(apix.EffectPureRead, apix.BodyNone),
			Handle: apix.Typed(decodeIDs, u.ids, output)},
		{Method: "GET", Pattern: "/v1/action-items/{action_item_id}", Policy: user(apix.EffectPureRead, apix.BodyNone),
			Handle: apix.Typed(item, u.get, output)},
		{Method: "PATCH", Pattern: "/v1/action-items/{action_item_id}", Policy: user(apix.EffectMutation, bodyItem),
			Handle: apix.Typed(decodeUpdate, u.update, json200)},
		{Method: "PATCH", Pattern: "/v1/action-items/{action_item_id}/completed", Policy: user(apix.EffectMutation, apix.BodyNone),
			Handle: apix.Typed(decodeToggle, u.toggle, json200)},
		{Method: "DELETE", Pattern: "/v1/action-items/{action_item_id}", Policy: user(apix.EffectMutation, apix.BodyNone),
			Handle: apix.Typed(item, u.remove, noContent)},
		{Method: "POST", Pattern: "/v1/action-items/batch-delete", Policy: user(apix.EffectMutation, bodyBatch),
			Handle: apix.Typed(body(rules.ParseDeleteIDs), u.removeMany, json200)},
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/action-items", Policy: user(apix.EffectPureRead, apix.BodyNone),
			Handle: apix.Typed(conversation, u.conversationItems, json200)},
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/action-items/count", Policy: countPolicy,
			Handle: apix.Typed(conversation, u.conversationCount, json200)},
		{Method: "POST", Pattern: "/v1/action-items/batch", Policy: user(apix.EffectMutation, bodyBatch),
			Handle: apix.Typed(decodeCreateBatch, u.createBatch, json200)},
		{Method: "POST", Pattern: "/v1/action-items/share", Policy: user(apix.EffectMutation, bodyItem),
			Handle: apix.Typed(body(rules.ParseShare), u.share, json200)},
		{Method: "GET", Pattern: "/v1/action-items/shared/{token}", Policy: public,
			Handle: apix.Typed(pathValue("token"), u.shared, json200)},
		{Method: "POST", Pattern: "/v1/action-items/accept", Policy: user(apix.EffectMutation, bodyItem),
			Handle: apix.Typed(body(rules.ParseAccept), u.accept, json200)},
	}
}

func noContent(struct{}) apix.Output {
	return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}
}

// known turns a port's refusal into the response the unit gives for it. Anything else,
// including an *apix.Error a decision returned, passes through unchanged.
func known(err error) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, ErrContention):
		return errContention()
	case errors.Is(err, ErrSourceUnavailable):
		return errSourceUnavailable()
	case errors.Is(err, ErrLinksUnavailable):
		return errLinksUnavailable()
	}
	if conflict, ok := errors.AsType[*LinkConflictError](err); ok {
		return errLinkConflict(conflict.Message)
	}
	return err
}

// checkLinks validates a task's goal and workstream; a task with neither has nothing to check.
func (u unit) checkLinks(ctx context.Context, call apix.Call, goalID, workstreamID *string) error {
	if goalID == nil && workstreamID == nil {
		return nil
	}
	return known(u.p.Links.Check(ctx, call, goalID, workstreamID))
}

// budget is the read allowance of one list request that starts now.
func (u unit) budget(now time.Time) Budget {
	return Budget{Deadline: now.Add(u.cfg.ListBudget), MaxDocuments: u.cfg.ListMaxDocuments}
}
