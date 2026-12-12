package devapistore

import (
	"cmp"
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const mcpCollection = "mcp_api_keys"

// Store reads Developer API metadata and content.
type Store struct {
	docs        *docstore.Store
	recapBudget int
}

// New uses Python's list budget default unless the caller supplies a positive override.
func New(docs *docstore.Store, recapBudget int) *Store {
	if recapBudget <= 0 {
		recapBudget = 25_000
	}
	return &Store{docs: docs, recapBudget: recapBudget}
}

// CallingKey reads metadata for the authenticated credential alone.
func (s *Store) CallingKey(ctx context.Context, call apix.Call) (developer.Document, error) {
	id := developer.KeyID(call.Principal())
	ref, err := docstore.Doc(devCollection, id)
	if err != nil {
		return nil, unauthenticated("Invalid API Key")
	}
	if liveErr := call.Err(); liveErr != nil {
		return nil, liveErr
	}
	var fields developer.Document
	found, err := s.docs.ReadGlobal(ctx, ref, &fields)
	if err != nil {
		return nil, err
	}
	if !found || fields["user_id"] != call.Tenant() {
		return nil, unauthenticated("Invalid API Key")
	}
	result := keyMetadata(id, fields, false)
	scopes := call.Principal().Scopes
	if scopes == nil {
		scopes = rules.ReadOnly()
	}
	result["scopes"] = scopes
	return result, nil
}

// ListKeys returns only public metadata for keys owned by the authenticated user.
func (s *Store) ListKeys(ctx context.Context, call apix.Call, mcp bool) ([]developer.Document, error) {
	collection := devCollection
	if mcp {
		collection = mcpCollection
	}
	scan := docstore.GroupScan{
		Collection: collection, Limit: 500,
		Filters: []docstore.Filter{{Field: "user_id", Operator: "==", Value: call.Tenant()}},
		Fields:  []string{"name", "key_prefix", "created_at", "last_used_at", "scopes", "app_id", "explicit_scopes"},
	}
	result := []developer.Document{}
	for {
		if err := call.Err(); err != nil {
			return nil, err
		}
		rows, err := s.docs.ScanGlobal(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			result = append(result, keyMetadata(rowID(row.Path), row.Fields, mcp))
		}
		if len(rows) < scan.Limit {
			break
		}
		scan.AfterPath = rows[len(rows)-1].Path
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

func keyMetadata(id string, fields developer.Document, mcp bool) developer.Document {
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
	} else {
		result["scopes"], _ = rules.Scopes(fields["scopes"])
	}
	return result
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

func mcpScopes(fields developer.Document) []string {
	compat := []string{"action_items.read", "action_items.write", "chat.read", "conversations.read",
		"goals.read", "memories.read", "memories.write", "people.read", "people.rename", "screen_activity.read"}
	allowed := append(slices.Clone(compat), "people.cleanup")
	explicit := fields["explicit_scopes"] == true
	selected := make(map[string]bool, len(allowed))
	if !explicit {
		for _, scope := range compat {
			selected[scope] = true
		}
	}
	if raw, ok := fields["scopes"].([]any); ok {
		for _, item := range raw {
			if scope, ok := item.(string); ok && slices.Contains(allowed, scope) {
				selected[scope] = true
			}
		}
	}
	result := []string{}
	for scope := range selected {
		result = append(result, scope)
	}
	slices.Sort(result)
	return result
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
