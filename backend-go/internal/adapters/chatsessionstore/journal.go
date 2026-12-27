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
	var generation int64
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		generation, err = controlGeneration(tx)
		return err
	})
	if err != nil {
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

func controlGeneration(tx docstore.TenantReadTx) (int64, error) {
	var row map[string]any
	if _, err := tx.Get([]string{"task_intelligence_control", "state"}, &row); err != nil {
		return 0, err
	}
	for k := range row {
		switch k {
		case "account_generation", "chat_first_ui_enabled":
		case "workflow_mode":
			switch row[k] {
			case "off", "shadow", "write", "read":
			default:
				return 0, nil
			}
		default:
			return 0, nil
		}
	}
	if row["account_generation"] == true {
		return 1, nil
	}
	n, _ := laxInt(row["account_generation"])
	return max(0, n), nil
}
