package main

import (
	"context"
	"errors"
	"log/slog"
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	authrules "github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The loopback proof has no outbound identity, telephony or indexing credentials.
type darkProviders struct{}

func (darkProviders) Exchange(context.Context, apix.Call, authrules.Provider, string) (authsession.Credentials, error) {
	return authsession.Credentials{}, authsession.ErrNotConfigured
}

func (darkProviders) SignIn(context.Context, apix.Call, authsession.Credentials) (authsession.Account, error) {
	return authsession.Account{}, authsession.ErrNotConfigured
}

func (darkProviders) SetDisplayName(context.Context, apix.Call, string, string) error {
	return authsession.ErrNotConfigured
}

func (darkProviders) Mint(context.Context, apix.Call, string) (string, error) {
	return "", authsession.ErrNotConfigured
}

func (darkProviders) StartValidation(context.Context, apix.Call, string) (phonecalls.Validation, error) {
	return phonecalls.Validation{}, errors.New("telephony disabled")
}

func (darkProviders) CallerID(context.Context, apix.Call, string) (phonecalls.CallerID, bool, error) {
	return phonecalls.CallerID{}, false, errors.New("telephony disabled")
}

func (darkProviders) DeleteCallerID(context.Context, apix.Call, string) error {
	return errors.New("telephony disabled")
}

func (darkProviders) AccessToken(string, time.Time) (string, error) {
	return "", errors.New("telephony disabled")
}

func (darkProviders) ValidSignature(map[string]string, string) bool { return false }

func (darkProviders) Refresh(context.Context, apix.Call, string) {
	slog.Warn("workstream indexing disabled")
}

// The dark deployment has no vector or Firebase directory credentials.
// Use the same bounded lexical ranking and profile fallback as Python.
type taskSearch struct{ store *actionitemstore.Store }

func (p taskSearch) Search(ctx context.Context, call apix.Call, query string, limit int) ([]string, error) {
	if strings.TrimSpace(query) == "" {
		return []string{}, nil
	}
	candidates, err := p.store.SearchCandidates(ctx, call)
	if err != nil {
		return nil, err
	}
	rows := make([]mcpRow, 0, len(candidates))
	for _, row := range candidates {
		rows = append(rows, mcpRow{"id": row.ID, "description": row.Fields["description"]})
	}
	ranked := overlap(mcpoauth.ReadQuery{Query: query, Limit: limit}, rows, "description")
	ids := make([]string, 0, len(ranked))
	for _, row := range ranked {
		ids = append(ids, mcpString(row, "id"))
	}
	return ids, nil
}

// Only a complete identity bullet on the first line may supply a name.
const taskNameWord = `[A-Z\x{3400}-\x{9fff}\x{3040}-\x{30ff}\x{ac00}-\x{d7a3}][\pL\pN_'-]+`

var taskIdentity = regexp.MustCompile(`^- (` + taskNameWord + `)(?: ` + taskNameWord + `){0,2}(?: [（(][\pL\pN_ '\-]+[）)])?(?: is .+)?$`)

func taskFirstName(user map[string]any) string {
	if full, ok := user["name"].(string); ok && full != "" {
		name, _, _ := strings.Cut(full, " ")
		return name
	}
	profile, ok := user["ai_user_profile"].(map[string]any)
	if !ok {
		return ""
	}
	text, ok := profile["profile_text"].(string)
	if !ok {
		return ""
	}
	line, _, _ := strings.Cut(text, "\n")
	if match := taskIdentity.FindStringSubmatch(strings.TrimSpace(line)); match != nil {
		return match[1]
	}
	return ""
}

type taskDirectory struct{ b *batch }

func (p taskDirectory) DisplayName(ctx context.Context, call apix.Call) (string, error) {
	var user map[string]any
	err := p.b.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		_, err := tx.Get(nil, &user)
		return err
	})
	if err != nil {
		return "", err
	}
	name := taskFirstName(user)
	if name == "" {
		return "Someone", nil
	}
	if err := p.b.redis.SetEX(ctx, "users:"+call.Tenant()+":name", name, time.Hour); err != nil {
		slog.Warn("task share name cache unavailable")
	}
	return name, nil
}

// HotClient applies the additional list ceiling to stale clients.
func (b *batch) HotClient(ctx context.Context, call apix.Call) (bool, int, int) {
	const maxRequests = 4
	count, err := b.Take(ctx, apix.RateLimit{Name: "action_items:list_hot_client", Max: maxRequests, Window: time.Minute, Subject: apix.SubjectUID, Outage: apix.OutageAllow}, call.Tenant())
	if err != nil {
		return true, 0, maxRequests
	}
	return count.Current <= maxRequests, int(count.TTLSeconds), maxRequests
}
