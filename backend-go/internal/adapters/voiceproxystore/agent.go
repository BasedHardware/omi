package voiceproxystore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// AgentInbox projects the owner's messages routed to one verified key.
type AgentInbox struct {
	Docs  *docstore.Store
	Clock clock.Clock
	Codec crypt.Codec
}

func agentMissing() *apix.Error {
	return &apix.Error{Status: 404, Reason: voiceproxy.VoiceStoreUnavailable, Detail: "API key not found"}
}

func ownedKey(tx *docstore.Tx, uid, key string) (docstore.Ref, map[string]any, error) {
	ref, err := docstore.Doc("mcp_api_keys", key)
	if err != nil {
		return ref, nil, err
	}
	var row map[string]any
	if _, err = tx.Get(ref, &row); err != nil {
		return ref, nil, err
	}
	if row["user_id"] != uid {
		return ref, nil, agentMissing()
	}
	return ref, row, nil
}

func (s AgentInbox) seen(ctx context.Context, c apix.Call, key string, adopt bool) error {
	uid := c.Tenant()
	return s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		ref, row, err := ownedKey(tx, uid, key)
		if err != nil {
			return err
		}
		updates := map[string]any{"voice_inbox.last_seen_at": s.Clock.Now().UTC()}
		if cfg, ok := row["voice_inbox"].(map[string]any); adopt && (!ok || cfg["mode"] == nil || cfg["mode"] == "") {
			updates["voice_inbox.mode"] = "long_poll"
		}
		return tx.Update(ref, updates)
	})
}

// Ack preserves the original delivery timestamp.
func (s AgentInbox) Ack(ctx context.Context, c apix.Call, key, id string) (bool, error) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "messages", id)
	if err != nil {
		return false, err
	}
	found := false
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		if _, _, readErr := ownedKey(tx, uid, key); readErr != nil {
			return readErr
		}
		var row map[string]any
		if _, readErr := tx.Get(ref, &row); readErr != nil {
			return readErr
		}
		found = row["routed_to_agent_key_id"] == key
		if !found || row["delivery_status"] == "delivered" {
			return nil
		}
		return tx.Update(ref, map[string]any{"delivery_status": "delivered", "delivered_at": s.Clock.Now().UTC()})
	})
	if err != nil || !found {
		return false, err
	}
	return true, s.seen(ctx, c, key, false)
}

func leadStatus(tx docstore.TenantReadTx, key string) (map[string]any, error) {
	out := map[string]any{"is_lead_agent": false, "active_lead_agent_name": nil}
	var profile map[string]any
	if _, err := tx.Get(nil, &profile); err != nil {
		return nil, err
	}
	lead, ok := profile["lead_agent_key_id"].(string)
	if !ok || lead == "" {
		return out, nil
	}
	rows, err := tx.CredentialMetadata(true, lead, "")
	if err != nil || len(rows) == 0 {
		return out, err
	}
	name, ok := rows[0].Fields["name"].(string)
	if !ok {
		name = ""
	}
	if unsupportedAgent(name) {
		return out, nil
	}
	if lead == key {
		out["is_lead_agent"] = true
		return out, nil
	}
	name = strings.TrimSpace(strings.TrimSuffix(strings.TrimSpace(name), " (Omi app)"))
	if name == "" {
		name = "Agent"
	}
	out["active_lead_agent_name"] = name
	return out, nil
}

func inboxTime(v any) (string, bool) {
	switch x := v.(type) {
	case time.Time:
		return x.UTC().Format(time.RFC3339Nano), true
	case string:
		at, err := time.Parse(time.RFC3339Nano, x)
		return at.UTC().Format(time.RFC3339Nano), err == nil
	}
	return "", false
}

func (s AgentInbox) item(uid string, row map[string]any) (map[string]any, error) {
	id, hasID := row["id"].(string)
	body, hasText := row["text"].(string)
	status, hasStatus := row["delivery_status"].(string)
	created, valid := inboxTime(row["created_at"])
	source, exists := row["source"]
	if !hasID || !hasText || !hasStatus || !valid || (exists && source != "pendant") {
		return nil, voiceFailure(nil)
	}
	if row["data_protection_level"] == "enhanced" {
		if plain, err := s.Codec.Open(uid, body); err == nil {
			body = string(plain)
		}
	}
	out := map[string]any{"id": id, "text": body, "created_at": created, "source": "pendant", "delivery_status": status, "delivered_at": nil}
	if row["delivered_at"] != nil {
		delivered, ok := inboxTime(row["delivered_at"])
		if !ok {
			return nil, voiceFailure(nil)
		}
		out["delivered_at"] = delivered
	}
	return out, nil
}

func routed(tx docstore.TenantReadTx, key, status string, limit int, since time.Time) ([]map[string]any, error) {
	scan := docstore.GroupScan{Collection: "messages", DocumentIDDescending: true, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, Limit: 100, FullDocument: true}
	if !since.IsZero() {
		scan.Filters = []docstore.Filter{{Field: "created_at", Operator: ">", Value: since}}
	}
	rows, err := tx.ScanChildren(nil, scan)
	if err != nil {
		return nil, err
	}
	result := make([]map[string]any, 0, limit)
	for _, row := range rows {
		if row.Fields["routed_to_agent_key_id"] != key || (status != "all" && row.Fields["delivery_status"] != status) {
			continue
		}
		result = append(result, row.Fields)
		if len(result) == limit {
			break
		}
	}
	return result, nil
}

// List commits last seen before reading and validating the message page.
func (s AgentInbox) List(ctx context.Context, c apix.Call, key, status string, limit int) (map[string]any, error) {
	uid := c.Tenant()
	if err := s.seen(ctx, c, key, false); err != nil {
		return nil, err
	}
	var out map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, err := routed(tx, key, status, limit, time.Time{})
		if err != nil {
			return err
		}
		items := make([]map[string]any, 0, len(rows))
		for _, row := range rows {
			item, decodeErr := s.item(uid, row)
			if decodeErr != nil {
				return decodeErr
			}
			items = append(items, item)
		}
		out, err = leadStatus(tx, key)
		if err == nil {
			out["items"] = items
		}
		return err
	})
	return out, err
}

// Config counts pending prompts without updating last seen.
func (s AgentInbox) Config(ctx context.Context, c apix.Call, key string) (map[string]any, error) {
	var out map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, err := tx.CredentialMetadata(true, key, "")
		if err != nil {
			return err
		}
		if len(rows) == 0 {
			return agentMissing()
		}
		out, err = leadStatus(tx, key)
		if err != nil {
			return err
		}
		messages, err := routed(tx, key, "pending", 100, time.Time{})
		if err != nil {
			return err
		}
		cfg, ok := rows[0].Fields["voice_inbox"].(map[string]any)
		if !ok {
			cfg = nil
		}
		out["pending_count"] = len(messages)
		return s.status(out, cfg)
	})
	return out, err
}

func (s AgentInbox) status(out, cfg map[string]any) error {
	mode := cfg["mode"]
	if mode != "webhook" && mode != "long_poll" {
		mode = nil
	}
	seen, stamped := cfg["last_seen_at"].(time.Time)
	out["mode"], out["last_seen_at"] = mode, nil
	if stamped {
		out["last_seen_at"] = seen
	}
	for _, field := range []string{"webhook_url", "last_delivery_error"} {
		if _, valid := cfg[field].(string); !valid && cfg[field] != nil {
			return voiceFailure(nil)
		}
		out[field] = cfg[field]
	}
	webhook := mode == "webhook" && cfg["webhook_url"] != nil && cfg["webhook_url"] != ""
	out["ready"] = webhook || mode == "long_poll" && stamped
	out["listening"] = webhook || stamped && s.Clock.Now().Sub(seen) <= 90*time.Second
	return nil
}

// Pending adopts long polling on first use and returns pending IDs oldest first.
func (s AgentInbox) Pending(ctx context.Context, c apix.Call, key string, after int64) (time.Time, time.Time, []string, error) {
	start := s.Clock.Now().UTC()
	var latest time.Time
	if err := s.seen(ctx, c, key, true); err != nil {
		return start, latest, nil, err
	}
	since := time.UnixMilli(min(after, start.UnixMilli())).UTC()
	var ids []string
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, err := routed(tx, key, "pending", 100, since)
		if err != nil {
			return err
		}
		ids = make([]string, 0, len(rows))
		for i, row := range rows {
			id, ok := row["id"].(string)
			if !ok {
				return voiceFailure(nil)
			}
			if i == 0 {
				latest, ok = row["created_at"].(time.Time)
				if !ok {
					return voiceFailure(nil)
				}
			}
			ids = append(ids, id)
		}
		slices.Reverse(ids)
		return nil
	})
	return start, latest, ids, err
}
