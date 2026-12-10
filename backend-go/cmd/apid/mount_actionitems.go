package main

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// mountActionitems mounts the action-items unit: the 19 routes of
// backend/routers/action_items.py over internal/adapters/actionitemstore.
//
// Four of its ports have no adapter yet and are filled with the stand-ins below; each names
// the request that replaces it (docs/ports/action-items/requests).
func mountActionitems(b *builder) (apix.Unit, error) {
	raw := actionItemsEnv{}
	raw.cacheTTL, _ = b.Env("ACTION_ITEMS_LIST_CACHE_TTL_SECONDS")
	raw.sourceLinks, _ = b.Env("ACTION_ITEM_SOURCE_LINKS_ENABLED")
	raw.refuseStale, _ = b.Env("ACTION_ITEMS_LIST_STALE_CLIENT_REFUSE")
	raw.listBudget, _ = b.Env("OMI_LIST_READ_BUDGET_SECONDS")
	raw.httpGetTimeout, _ = b.Env("HTTP_GET_TIMEOUT")
	raw.listMaxDocuments, _ = b.Env("OMI_LIST_READ_MAX_DOCUMENTS")
	raw.shareBaseURL, _ = b.Env("OMI_SHARE_BASE_URL")
	store, unit, err := actionItemsConfig(raw)
	if err != nil {
		return apix.Unit{}, err
	}
	// b.Docs is nil when apid only prints. When it serves, every write of this unit records
	// an action_item_effects job, so the queue must be open and declare that kind
	// (docs/ports/action-items/requests/effects-job-family.md).
	var tenants actionitemstore.Tenants
	switch {
	case b.Queue != nil:
		tenants = b.Queue
	case b.Docs != nil:
		return apix.Unit{}, errors.New("action-items needs the queue: its writes record an action_item_effects job")
	}
	unit.Clock = b.Clock
	adapter := actionitemstore.New(b.Docs, b.Redis, tenants, b.Clock, store)
	return actionitems.Unit(actionitems.Ports{
		Reader: adapter, Conversations: adapter, Writer: adapter, Cache: adapter, Shares: adapter,
		Search: noTaskIndex{}, Directory: unnamedDirectory{}, Throttle: noHotClientCeiling{}, Links: noLinkValidation{},
	}, unit)
}

// actionItemsEnv is the unit's configuration as read, before validation.
type actionItemsEnv struct {
	cacheTTL, sourceLinks, refuseStale, listBudget, httpGetTimeout, listMaxDocuments, shareBaseURL string
}

// actionItemsConfig validates the unit's configuration. An unset key takes the default of
// the Python code. A value that does not parse is refused here; Python falls back to the
// default with a warning, which hides a typo until the knob is needed.
func actionItemsConfig(raw actionItemsEnv) (actionitemstore.Config, actionitems.Config, error) {
	ttl, ttlErr := secondsOr(raw.cacheTTL, 30*time.Second)
	budget, budgetErr := listBudget(raw.listBudget, raw.httpGetTimeout)
	maxDocuments := actionitems.DefaultListMaxDocuments
	var documentsErr error
	if text := strings.TrimSpace(raw.listMaxDocuments); text != "" {
		// A value of zero or less means the default, as in backend/utils/other/list_budget.py.
		var n int
		if n, documentsErr = strconv.Atoi(text); documentsErr == nil && n > 0 {
			maxDocuments = n
		}
	}
	share, shareErr := actionitems.ShareBaseURL(raw.shareBaseURL)
	if err := errors.Join(
		named("ACTION_ITEMS_LIST_CACHE_TTL_SECONDS", ttlErr), named("OMI_LIST_READ_BUDGET_SECONDS or HTTP_GET_TIMEOUT", budgetErr),
		named("OMI_LIST_READ_MAX_DOCUMENTS", documentsErr), named("OMI_SHARE_BASE_URL", shareErr),
	); err != nil {
		return actionitemstore.Config{}, actionitems.Config{}, err
	}
	store := actionitemstore.Config{
		// A kill switch: on unless set to a false word (backend/config/refactor_modes.py:160-167).
		SourceLinks: !oneOf(raw.sourceLinks, "0", "false", "off", "no"),
		CacheTTL:    ttl, RedisTimeout: 100 * time.Millisecond,
	}
	unit := actionitems.Config{
		ShareBaseURL: share, ListBudget: budget, ListMaxDocuments: maxDocuments,
		// Off unless set to a true word: a typo must not refuse a working client.
		RefuseStaleClient: oneOf(raw.refuseStale, "1", "true", "yes", "on"),
	}
	return store, unit, nil
}

func named(key string, err error) error {
	if err == nil {
		return nil
	}
	return fmt.Errorf("%s: %w", key, err)
}

func oneOf(raw string, words ...string) bool {
	raw = strings.ToLower(strings.TrimSpace(raw))
	for _, word := range words {
		if raw == word {
			return true
		}
	}
	return false
}

// secondsOr parses a whole number of seconds; blank means fallback and zero or less means zero.
func secondsOr(raw string, fallback time.Duration) (time.Duration, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return fallback, nil
	}
	n, err := strconv.Atoi(raw)
	if err != nil {
		return 0, errors.New("not a whole number of seconds")
	}
	return time.Duration(max(0, n)) * time.Second, nil
}

// listBudget resolves the list read budget as backend/utils/other/list_budget.py:110-123
// does: the explicit budget wins; otherwise the GET timeout less six seconds of
// serialization headroom, between one second and the 24-second default.
func listBudget(explicit, httpGetTimeout string) (time.Duration, error) {
	seconds := func(raw string) (float64, bool, error) {
		raw = strings.TrimSpace(raw)
		if raw == "" {
			return 0, false, nil
		}
		f, err := strconv.ParseFloat(raw, 64)
		if err != nil || f < 0 || f > 3600 {
			return 0, false, errors.New("not a number of seconds between 0 and 3600")
		}
		return f, true, nil
	}
	budget := actionitems.DefaultListBudget
	if f, set, err := seconds(explicit); err != nil {
		return 0, err
	} else if set {
		budget = time.Duration(f * float64(time.Second))
	} else if f, set, err := seconds(httpGetTimeout); err != nil {
		return 0, err
	} else if set {
		budget = min(actionitems.DefaultListBudget, max(time.Second, time.Duration((f-6)*float64(time.Second))))
	}
	if budget <= 0 {
		return 0, errors.New("the list read budget must be positive")
	}
	return budget, nil
}

// noTaskIndex stands in for the vector index: search finds nothing, which is what Python
// answers when the index cannot (request task-search-index).
type noTaskIndex struct{}

func (noTaskIndex) Search(context.Context, apix.Call, string, int) ([]string, error) {
	return nil, nil
}

// unnamedDirectory stands in for the Firebase Auth name lookup: every sharer is "Someone",
// Python's own fallback for a user with no name (request display-name-directory).
type unnamedDirectory struct{}

func (unnamedDirectory) DisplayName(context.Context, apix.Call) (string, error) {
	return "Someone", nil
}

// noHotClientCeiling stands in for the second list ceiling of the stale Windows build: it
// always allows, which is what Python does when Redis cannot answer. The first ceiling,
// action_items:list, is the route's own policy and is enforced by the shell
// (request hot-client-ceiling).
type noHotClientCeiling struct{}

func (noHotClientCeiling) HotClient(context.Context, apix.Call) (allowed bool, retryAfter, limit int) {
	return true, 0, 0
}

// noLinkValidation stands in for goal and workstream validation: a task that names either
// is refused with 503 rather than written unchecked (request links-in-transaction).
type noLinkValidation struct{}

func (noLinkValidation) Check(context.Context, apix.Call, *string, *string) error {
	return actionitems.ErrLinksUnavailable
}
