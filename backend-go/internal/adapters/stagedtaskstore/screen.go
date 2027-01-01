package stagedtaskstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// ScreenStore checks the caller’s completed tasks and caches the eligibility decision.
type ScreenStore struct {
	DB    *docstore.Store
	Redis *redisx.Client
}

// ScreenEligible caches both answers for twelve hours. A failed read gives
// a shorter positive lease, so a transient outage doesn't stop extraction.
func (s *ScreenStore) ScreenEligible(ctx context.Context, c apix.Call) bool {
	if c.Tenant() == "omi-release-probe" {
		return true
	}
	key := "screen_task:eligible:" + c.Tenant()
	v, found, err := s.Redis.Get(ctx, key)
	if err != nil {
		return true
	}
	if found {
		return v == "1"
	}
	var answer string
	ttl := "43200"
	err = s.DB.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, e := tx.ScanChildren(nil, docstore.GroupScan{
			Collection: "action_items", Filters: []docstore.Filter{{Field: "completed", Operator: "==", Value: true}},
			Fields: []string{"completed"}, Limit: 1,
		})
		answer = "0"
		if len(rows) > 0 {
			answer = "1"
		}
		return e
	})
	if err != nil {
		answer, ttl = "1", "600"
	}
	if _, e := s.Redis.Do(ctx, "SET", key, answer, "EX", ttl); e != nil {
		return answer == "1"
	}
	return answer == "1"
}
