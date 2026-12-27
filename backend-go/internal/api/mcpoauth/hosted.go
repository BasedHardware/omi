package mcpoauth

import (
	"context"
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// HostedProduct has no credential-management or write capabilities. Memory
// grants are checked against the verified identity, never a user-supplied ID.
type HostedProduct interface {
	Product
	CanReadMemory(context.Context, apix.Call) (bool, error)
	apix.Limiter
}

// nativeRead is shared by discovery, request routing and the read-only
// execution boundary. A new registry entry stays on Python by default.
// get_daily_summaries stays there too: Python leaves out what came from a deleted or hidden
// conversation (database/recap_sources.py), and recapPage does not know that rule yet.
func nativeRead(name string) bool {
	switch name {
	case "get_conversations", "get_conversation_by_id", "get_memories", "search_memories",
		"get_user_profile", "get_people", "get_goals", "get_deleted_conversations", "get_screen_activity",
		"search_action_items", "get_x_posts", "search_x_posts",
		"get_chat_messages", "get_action_items", "search_transcripts", "search_conversations", "get_conversations_by_ids":
		return true
	}
	return false
}

func (r *routes) hostedRPC(product HostedProduct, issuer string, fallback bool) {
	reg, err := loadRegistry(registryGen)
	if err != nil {
		reg = registry{}
	}
	// In routed mode discovery must retain scope-visible Python tools. Only
	// the incumbent executes those calls, with its own admission and grants.
	if !fallback {
		reg.Tools = slices.DeleteFunc(reg.Tools, func(t ToolSpec) bool { return !nativeRead(t.Name) })
		reg.Instructions = "Use only the read tools listed for this credential. Follow next_cursor with the same filters. Search results describe their coverage. A partial scan does not establish absence."
	}
	p := Ports{Issuer: issuer, registry: reg, Product: product, hosted: product}
	for _, path := range []string{"/v1/mcp", "/v1/mcp/sse"} {
		r.add("POST", path, mcp(), apix.SurfaceMCP, apix.DomainAuth, read, p.rpc(path))
	}
}

// The shell already spent the first UID slot. Spend the rest, notifications
// included, before any message executes.
func (p Ports) admitBatch(ctx context.Context, c apix.Call, n int) error {
	if p.hosted == nil {
		return nil
	}
	limit := mcpLimit("POST", "/v1/mcp")
	for i := 1; i < n; i++ {
		count, err := p.hosted.Take(ctx, limit, c.Tenant())
		if err != nil {
			if limit.Outage == apix.OutageAllow && ctx.Err() == nil {
				continue
			}
			return problem(503, "Rate limiter unavailable")
		}
		if count.Current > count.Max {
			e := problem(429, "Rate limit exceeded")
			e.Header = map[string]string{"Retry-After": strconv.FormatInt(max(1, count.TTLSeconds), 10)}
			return e
		}
	}
	return nil
}

func (p Ports) memoryAccess(ctx context.Context, c apix.Call, write bool) (bool, error) {
	if p.hosted != nil {
		if write {
			return false, nil
		}
		return p.hosted.CanReadMemory(ctx, c)
	}
	principal := c.Principal()
	return p.Store(ctx, c, c.Tenant()).MemoryAccess(principal.RateKey, principal.Class == apix.AuthMCPOAuth, write)
}
