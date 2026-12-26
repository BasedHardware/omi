package main

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	authrules "github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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

func (b *batch) Search(ctx context.Context, call apix.Call, query string, limit int) ([]rules.Row, error) {
	if strings.TrimSpace(query) == "" || limit <= 0 {
		return nil, nil
	}
	store := b.itemStore()
	candidates, err := store.SearchCandidates(ctx, call)
	if err != nil {
		return nil, err
	}
	rows := make([]mcpRow, 0, len(candidates))
	for _, row := range candidates {
		rows = append(rows, mcpRow{"id": row.ID, "description": row.Fields.Text("description")})
	}
	hits := overlap(mcpoauth.ReadQuery{Query: query, Limit: limit}, rows, "description")
	ids := make([]string, 0, len(hits))
	for _, hit := range hits {
		ids = append(ids, mcpString(hit, "id"))
	}
	return store.SearchHits(ctx, call, ids)
}

func (darkProviders) DisplayName(context.Context, apix.Call) (string, error) {
	return "", errors.New("directory disabled")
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

func (darkProviders) Check(context.Context, apix.Call, *string, *string) error {
	return actionitems.ErrLinksUnavailable
}
