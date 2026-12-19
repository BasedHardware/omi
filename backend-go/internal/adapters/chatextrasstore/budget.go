package chatextrasstore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Monthly combines plan-catalog and funded-compute facts with the owner's daily usage.
// Shared ladder snapshots supply their own meter. Desktop never provisions a plan.
type Monthly struct {
	Store   *Store
	Catalog chatextras.Billing
}

// Snapshot sums root counters only, ignoring the duplicated account and plan breakdowns.
func (m Monthly) Snapshot(ctx context.Context, c apix.Call, surface, platform string) (chatextras.Budget, error) {
	b, err := m.Catalog.Snapshot(ctx, c, surface, platform)
	if err != nil || surface == "screen_frame_judge" || b.Shared || b.Denial != "" || b.Limit == nil || surface == "chat_agent" && b.ValidatedBYOK {
		return b, err
	}
	now := m.Store.Clock.Now().UTC()
	start := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	b.ResetAt = start.AddDate(0, 1, 0).Unix()
	uid := c.Tenant()
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return b, err
	}
	err = m.Store.DB.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		b.Used = 0
		prefix := "users/" + uid + "/llm_usage/"
		docs, e := tx.ScanChildren(user, docstore.GroupScan{Collection: "llm_usage", Limit: 31, FullDocument: true, StartPath: prefix + start.Format(time.DateOnly)})
		if e != nil {
			return e
		}
		for _, doc := range docs {
			if !strings.HasPrefix(doc.Path, prefix+start.Format("2006-01-")) {
				break
			}
			questions, cost := totals(doc.Fields)
			if b.Unit == "cost_usd" {
				b.Used += cost
			} else {
				b.Used += questions
			}
		}
		return nil
	})
	return b, err
}

func number(v any) float64 {
	if n, ok := v.(int64); ok {
		return float64(n)
	}
	return value[float64](v)
}

func hasQuestions(m row, key string) bool {
	_, flat := m[key+".quota_questions"]
	_, nested := value[row](m[key])["quota_questions"]
	return flat || nested
}

func totals(m row) (float64, float64) {
	desktop := value[row](m["desktop_chat"])
	backend := value[row](m["backend_chat"])
	q := number(desktop["quota_questions"]) + number(backend["quota_questions"]) + number(m["desktop_chat.quota_questions"]) + number(m["backend_chat.quota_questions"])
	cost := number(desktop["cost_usd"])
	if !hasQuestions(m, "desktop_chat_realtime") {
		q += number(value[row](m["desktop_chat_realtime"])["call_count"]) + number(m["desktop_chat_realtime.call_count"])
	}
	for k, v := range m {
		if strings.HasPrefix(k, "desktop_chat") && strings.HasSuffix(k, ".cost_usd") {
			cost += number(v)
		}
		if strings.HasPrefix(k, "chat.") && strings.HasSuffix(k, ".call_count") && !hasQuestions(m, "backend_chat") {
			q += number(v)
		}
	}
	return q, cost
}
