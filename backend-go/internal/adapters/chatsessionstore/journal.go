package chatsessionstore

import (
	"context"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Acknowledge verifies the owner and generation without opening the retired intent store.
func (s *Store) Acknowledge(ctx context.Context, c apix.Call, r chatsessions.Acknowledgment) (map[string]any, error) {
	missing := &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Not found"}
	if r.Owner != c.Tenant() {
		return nil, missing
	}
	generation, available := s.Generation(ctx, c)
	if !available {
		return nil, missing
	}
	if generation != r.Generation {
		return nil, &apix.Error{Status: 409, Reason: apix.ReasonInvalidRequest, Detail: "account generation mismatch"}
	}
	if r.Continuity != "" {
		id := uuid.NewSHA1(uuid.NameSpaceURL, []byte("chat-deferral:"+r.Owner+":"+r.Continuity))
		return map[string]any{"deferral_id": id.String(), "state": "released", "due_at": chatsessions.Timestamp{Time: s.now()}}, nil
	}
	out := map[string]any{"intents": []any{}}
	if !r.Legacy {
		out["receipt_outcomes"] = []any{}
		out["rejection_outcomes"] = []any{}
	}
	return out, nil
}

// Generation reads the control record or its legacy default.
func (s *Store) Generation(ctx context.Context, c apix.Call) (int64, bool) {
	var row map[string]any
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		_, readErr := tx.Get([]string{"task_intelligence_control", "state"}, &row)
		return readErr
	})
	if err != nil {
		return 0, false
	}
	for k := range row {
		switch k {
		case "account_generation", "chat_first_ui_enabled":
		case "workflow_mode":
			switch row[k] {
			case "off", "shadow", "write", "read":
			default:
				return 0, true
			}
		default:
			return 0, true
		}
	}
	if row["account_generation"] == true {
		return 1, true
	}
	n, _ := laxInt(row["account_generation"])
	return max(0, n), true
}
