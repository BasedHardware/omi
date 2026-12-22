package docstore

import (
	"context"
	"strings"
)

// LookupMCPCredential is the pre-admission index. Only bearer digests and the
// grant named by an access token are readable here, never tenant product data.
func (s *Store) LookupMCPCredential(ctx context.Context, collection, field, value string) ([]map[string]any, error) {
	switch {
	case collection == "mcp_api_keys" && field == "hashed_key" && len(value) == 64:
		rows, err := s.scanRootPage(ctx, GroupScan{Collection: collection, Limit: 2,
			Filters: []Filter{{Field: "hashed_key", Operator: "==", Value: value}},
			Fields:  []string{"user_id", "app_id", "hashed_key", "explicit_scopes", "created_at", "scopes", "revoked_at", "status"}})
		if err != nil || len(rows) != 1 {
			return nil, err
		}
		d := rows[0].Fields
		d["id"] = strings.TrimPrefix(rows[0].Path, collection+"/")
		return []map[string]any{d}, nil
	case field == "__name__" && (collection == "mcp_oauth_access_tokens" && len(value) == 64 || collection == "mcp_oauth_grants"):
		ref, err := Doc(collection, value)
		if err != nil {
			return nil, err
		}
		var d map[string]any
		found, err := s.readDocument(ctx, ref, &d)
		if !found || err != nil {
			return nil, err
		}
		return []map[string]any{d}, nil
	default:
		return nil, ErrPath
	}
}
