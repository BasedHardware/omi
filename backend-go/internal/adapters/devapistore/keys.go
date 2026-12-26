package devapistore

import (
	"cmp"
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	mcpscopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store reads Developer API metadata and content.
type Store struct {
	docs        *docstore.Store
	now         clock.Clock
	recapBudget int
}

// New uses Python's list budget default unless the caller supplies a positive override.
func New(docs *docstore.Store, now clock.Clock, recapBudget int) *Store {
	if recapBudget <= 0 {
		recapBudget = 25_000
	}
	return &Store{docs: docs, now: now, recapBudget: recapBudget}
}

// ConnectorDefaults follows the generated MCP read-only preset.
func (*Store) ConnectorDefaults() []string { return mcpscopes.ReadOnlyScopes() }

// CallingKey reads metadata for the authenticated credential alone.
func (s *Store) CallingKey(ctx context.Context, call apix.Call) (developer.Document, error) {
	id := developer.KeyID(call.Principal())
	if _, err := docstore.Doc(devCollection, id); err != nil {
		return nil, unauthenticated("Invalid API Key")
	}
	rows, err := s.metadata(ctx, call, false, id, "")
	if err != nil {
		return nil, err
	}
	if len(rows) != 1 {
		return nil, unauthenticated("Invalid API Key")
	}
	result := metadataRow(rows[0], false, s.now.Now())
	scopes := call.Principal().Scopes
	if scopes == nil {
		scopes = rules.ReadOnly()
	}
	result["scopes"] = scopes
	return result, nil
}

// ListKeys returns only public metadata for keys owned by the authenticated user.
func (s *Store) ListKeys(ctx context.Context, call apix.Call, mcp bool) ([]developer.Document, error) {
	var afterID string
	result := []developer.Document{}
	for {
		if err := call.Err(); err != nil {
			return nil, err
		}
		rows, err := s.metadata(ctx, call, mcp, "", afterID)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			result = append(result, metadataRow(row, mcp, s.now.Now()))
		}
		if len(rows) < 500 {
			break
		}
		afterID = rowID(rows[len(rows)-1].Path)
	}
	slices.SortFunc(result, func(a, b developer.Document) int {
		createdA, knownA := a["created_at"].(time.Time)
		createdB, knownB := b["created_at"].(time.Time)
		if knownA && knownB {
			if order := createdB.Compare(createdA); order != 0 {
				return order
			}
		}
		return cmp.Compare(textField(a, "id"), textField(b, "id"))
	})
	return result, nil
}

func keyMetadata(id string, fields developer.Document, mcp bool, now time.Time) developer.Document {
	family, legacyName := prefix, "Legacy Developer API key"
	if mcp {
		family, legacyName = "omi_mcp_", "Legacy MCP API key"
	}
	name := strings.TrimSpace(textField(fields, "name"))
	if name == "" || containsSecret(name) {
		name = legacyName
	}
	display := textField(fields, "key_prefix")
	short, ok := strings.CutPrefix(display, family)
	first, last, split := strings.Cut(short, "...")
	if !ok || !split || !lowerHex(first, 4) || !lowerHex(last, 4) {
		display = family + "legacy"
	}
	created := time.Unix(0, 0).UTC()
	if stamp := timestamp(fields["created_at"]); stamp != nil {
		created = *stamp
	}
	result := developer.Document{
		"id": id, "name": name, "key_prefix": display, "created_at": created, "last_used_at": timestamp(fields["last_used_at"]),
	}
	if mcp {
		result["app_id"] = mcpApp(fields)
		result["scopes"] = mcpScopes(fields)
		result["voice_inbox"] = voiceInboxSummary(fields, now)
	} else {
		result["scopes"], _ = rules.Scopes(fields["scopes"])
	}
	return result
}

// listeningWindow is LISTENING_WINDOW in backend/database/lead_agent.py.
const listeningWindow = 90 * time.Second

// voiceInboxSummary mirrors Python's voice_inbox_summary: nil when the agent never set up its
// inbox, and never the webhook URL or secret.
func voiceInboxSummary(fields developer.Document, now time.Time) any {
	config, ok := fields["voice_inbox"].(map[string]any)
	if !ok || len(config) == 0 {
		return nil
	}
	var mode any
	stored := textField(config, "mode")
	if stored == "webhook" || stored == "long_poll" {
		mode = stored
	}
	var seen *time.Time
	if at, ok := config["last_seen_at"].(time.Time); ok {
		at = at.UTC()
		seen = &at
	}
	webhook := stored == "webhook" && textField(config, "webhook_url") != ""
	return developer.Document{
		"mode":         mode,
		"ready":        webhook || (stored == "long_poll" && seen != nil),
		"listening":    webhook || (seen != nil && now.Sub(*seen) <= listeningWindow),
		"last_seen_at": seen,
	}
}

func mcpApp(fields developer.Document) string {
	app := textField(fields, "app_id")
	if app == "" || len(app) > 128 || !alphanumeric(rune(app[0])) || containsSecret(app) ||
		strings.IndexFunc(app, func(r rune) bool { return !alphanumeric(r) && r != '_' && r != '-' }) >= 0 {
		return "mcp-api"
	}
	return app
}

func alphanumeric(r rune) bool {
	return (r >= '0' && r <= '9') || (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z')
}

func mcpScopes(doc developer.Document) []string {
	var created time.Time
	if ts, ok := doc["created_at"].(time.Time); ok {
		created = ts
	}
	return mcpscopes.EffectiveKeyScopes(doc["scopes"], doc["explicit_scopes"] == true, created)
}

func textField(fields developer.Document, key string) string {
	if text, ok := fields[key].(string); ok {
		return text
	}
	return ""
}

func timestamp(value any) *time.Time {
	switch value := value.(type) {
	case time.Time:
		stamp := value.UTC()
		return &stamp
	case string:
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05", time.DateOnly} {
			if stamp, err := time.Parse(layout, strings.TrimSpace(value)); err == nil {
				stamp = stamp.UTC()
				return &stamp
			}
		}
	}
	return nil
}

func (s *Store) metadata(ctx context.Context, call apix.Call, mcp bool, id, afterID string) ([]docstore.CredentialRow, error) {
	var rows []docstore.CredentialRow
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		rows, err = tx.CredentialMetadata(mcp, id, afterID)
		return err
	})
	return rows, err
}

func metadataRow(row docstore.CredentialRow, mcp bool, now time.Time) developer.Document {
	item := keyMetadata(rowID(row.Path), row.Fields, mcp, now)
	if timestamp(row.Fields["created_at"]) == nil {
		item["created_at"] = row.Created
	}
	return item
}
