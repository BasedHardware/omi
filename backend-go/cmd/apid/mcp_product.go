package main

import (
	"context"
	"errors"
	"net"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpoauthstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

type mcpReads struct {
	*batch
	conversations *conversationviews.Store
	memories      *memorystore.Store
	index         memorystore.KeywordIndex
	history       *crypt.Codec
	cursors       memorystore.MCPCursors
}

func (b *batch) mcpProduct() (*mcpReads, error) {
	secret := os.Getenv("ENCRYPTION_SECRET")
	p := &mcpReads{batch: b, conversations: conversationviews.New(b.docs, crypt.New(secret)).WithMCPSearchCursor(secret, cursorTTL(os.Getenv("FSR_CONVERSATION_CURSOR_TTL_SECONDS"))), memories: memorystore.New(b.docs)}
	list := b.listConfig()
	p.conversations.WithMCPSearchHistory(list.FreeHistory)
	p.conversations.CardHome = list.Home
	if b.metrics != nil && b.addMCPUnreadable == nil {
		unreadable := prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_apid_mcp_unreadable_cards_total",
			Help: "MCP list and ingest cards returned without text because transcript bounds could not be checked.",
		})
		if err := b.metrics.Register(unreadable); err != nil {
			return nil, err
		}
		b.addMCPUnreadable = unreadable.Add
	}
	p.conversations.CountUnreadableMCP = b.addMCPUnreadable
	ttl, err := strconv.Atoi(strings.TrimSpace(os.Getenv("MEMORY_V3_CURSOR_TTL_SECONDS")))
	if err != nil {
		ttl = 86400
	}
	p.cursors = memorystore.MCPCursors{Key: os.Getenv("MEMORY_V3_CURSOR_SECRET"), TTL: time.Duration(max(ttl, 1)) * time.Second}
	if crypt.Check(secret) == nil {
		codec := crypt.New(secret)
		p.history = &codec
	}
	host, key := os.Getenv("TYPESENSE_HOST"), os.Getenv("TYPESENSE_API_KEY")
	// Older release manifests lack both settings. Keep the seven existing
	// routes serving and fail index requests closed during an image rollout.
	if host == "" && key == "" {
		return p, nil
	}
	if host == "" || key == "" || strings.ContainsAny(host, "/:?#@") {
		return nil, errors.New("hosted MCP requires Typesense host and key")
	}
	if err := crypt.Check(secret); err != nil {
		return nil, err
	}
	if b.mcpIndex == nil {
		client, err := httpx.New("https://"+net.JoinHostPort(host, "443"), 4, 3*time.Second, clock.System{})
		if err != nil {
			return nil, err
		}
		b.mcpIndex = client
	}
	p.index = memorystore.KeywordIndex{Client: b.mcpIndex, Key: key}
	return p, nil
}

func (p *mcpReads) CanReadMemory(ctx context.Context, c apix.Call) (bool, error) {
	state, ok := ctx.Value(mcpScopeKey{}).(*mcpAdmission)
	if !ok || state.identity.UID != c.Tenant() || mcpRateKey(state.identity) != c.Principal().RateKey {
		return false, nil
	}
	check, cancel := context.WithTimeout(ctx, mcpBudget)
	defer cancel()
	var grants map[string]any
	err := p.docs.ReadTenant(check, c, func(tx docstore.TenantReadTx) error {
		_, err := tx.Get([]string{"memory_control", "app_key_memory_grants"}, &grants)
		return err
	})
	if err != nil {
		return false, err
	}
	return mcpoauthstore.AllowsMemoryRead(grants, state.identity), nil
}

func (p *mcpReads) Execute(ctx context.Context, c apix.Call, op mcpoauth.Operation) (mcpoauth.Result, error) {
	if op.Arguments["timezone"] == "profile" {
		var profile struct {
			Zone string `firestore:"time_zone"`
		}
		if _, err := p.docs.ReadTenantRoot(ctx, c, []string{"time_zone"}, &profile); err != nil {
			return mcpoauth.Result{}, err
		}
		if profile.Zone == "" {
			profile.Zone = "UTC"
		}
		op.Arguments["timezone"] = profile.Zone
	}
	q, err := mcpoauth.ParseRead(op)
	if err != nil {
		return mcpoauth.Result{}, err
	}
	q.Now = time.Now()
	switch strings.ToLower(strings.TrimSpace(os.Getenv("MEMORY_UNDECIDED_VISIBLE"))) {
	case "0", "false", "off", "no":
	default:
		q.ReviewArchive = true
	}
	var body map[string]any
	switch op.Name {
	case "get_conversations":
		body, err = p.conversations.MCPList(ctx, c, q)
	case "get_chat_messages":
		body, err = p.chatPage(ctx, c, q)
	case "get_action_items":
		body, err = p.taskPage(ctx, c, q)
	case "get_conversations_by_ids":
		body, err = p.conversations.MCPBatch(ctx, c, q)
	case "search_transcripts":
		body, err = p.conversations.MCPLiteral(ctx, c, q)
	case "search_conversations":
		body, err = p.searchCards(ctx, c, q)
	case "get_conversation_by_id":
		body, err = p.conversations.MCPDetail(ctx, c, q)
	case "get_memories":
		body, err = p.memories.MCPList(ctx, c, q, p.history, p.cursors)
	case "search_memories":
		body, err = p.memories.MCPSearch(ctx, c, q, p.index)
	default:
		body, err = p.otherRead(ctx, c, op.Name, q)
	}
	if err == nil {
		if rows, ok := body["memories"].([]map[string]any); ok {
			localizeMemoryPage(rows, q.Zone)
		}
	}
	return mcpoauth.Result{Body: body}, err
}

// ParseRead validates IANA zones. Localize after filtering and ordering so
// display time cannot change a page boundary or the cursor fingerprint.
func localizeMemoryPage(rows []map[string]any, zone string) {
	loc, err := time.LoadLocation(zone)
	if err != nil {
		return
	}
	for _, row := range rows {
		for _, key := range []string{"source_at", "extracted_at", "created_at", "updated_at"} {
			if stamp, ok := row[key].(time.Time); ok {
				row[key] = stamp.In(loc)
			}
		}
	}
}

func (p *mcpReads) searchCards(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (mcpRow, error) {
	var profile struct {
		Protection string `firestore:"data_protection_level"`
	}
	_, err := p.docs.ReadTenantRoot(ctx, c, []string{"data_protection_level"}, &profile)
	if err != nil {
		return nil, err
	}
	if profile.Protection == "e2ee" {
		return nil, mcpoauth.ReadError(503, "Conversation search is unavailable.")
	}
	ids, err := p.index.ConversationIDs(ctx, c.Tenant(), q)
	if err != nil {
		return nil, err
	}
	return p.conversations.MCPKeywordCards(ctx, c, q, ids)
}

// CanListEvents uses the verified OAuth grant, never clientInfo or an API key's app_id.
func (p *mcpReads) CanListEvents(ctx context.Context, c apix.Call) bool {
	state, ok := ctx.Value(mcpScopeKey{}).(*mcpAdmission)
	if !ok || state.oauth == nil {
		return false
	}
	id, principal := state.identity, c.Principal()
	if principal.Class != apix.AuthMCPOAuth || id.Key == "" || id.UID != c.Tenant() ||
		mcpRateKey(id) != principal.RateKey || !slices.Contains(principal.Scopes, "chat.read") {
		return false
	}
	return id.App == "https://chatgpt.com/oauth/client.json" || slices.Contains(rules.Connectors()["chatgpt"].ClientIDs, id.App)
}
