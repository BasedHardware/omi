package appsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// FirstPersona reads the first persona by capability, independent of category.
func (s *Store) FirstPersona(ctx context.Context, c apix.Call) (map[string]any, error) {
	uid, err := tenant(c)
	if err != nil {
		return nil, err
	}
	fields := append(appscatalog.ListFields(), "email", "memory_prompt", "chat_prompt", "persona_prompt", "twitter", "reviews", "user_review", "money_made", "usage_count", "payment_product_id", "payment_price_id", "payment_link_id")
	rows, err := s.docs.ScanGlobal(ctx, docstore.GroupScan{Collection: appsCollection, Fields: fields, Limit: 1, Filters: []docstore.Filter{
		{Field: "uid", Operator: "==", Value: uid},
		{Field: "capabilities", Operator: "array-contains", Value: "persona"},
	}})
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	blocked, err := s.Deleting(ctx, c, []string{uid})
	if err != nil || blocked[uid] {
		return nil, err
	}
	return rows[0].Fields, nil
}

// SourcePersonas returns category matches before capability matches.
func (s *Store) SourcePersonas(ctx context.Context, c apix.Call) ([]map[string]any, error) {
	uid, err := tenant(c)
	if err != nil {
		return nil, err
	}
	fields := []string{"uid", "id", "name", "category", "capabilities", "private", "private_sources", "private_sources_answered_at", "persona_rebuild", "connected_accounts", "persona_prompt", "description", "safe_description", "retired_descriptions", "updated_at", "avatar", "email"}
	var result []map[string]any
	for _, f := range []docstore.Filter{
		{Field: "category", Operator: "==", Value: "personality-emulation"},
		{Field: "capabilities", Operator: "array-contains", Value: "persona"},
	} {
		rows, err := s.scanFields(ctx, []docstore.Filter{{Field: "uid", Operator: "==", Value: uid}, f}, fields)
		if err != nil {
			return nil, err
		}
		result = append(result, rows...)
	}
	return result, nil
}
