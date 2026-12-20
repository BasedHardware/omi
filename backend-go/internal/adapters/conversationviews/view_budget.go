package conversationviews

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A folder response has no truncation marker. Refuse the entire response if
// the snapshot cannot be read within the list route's document or time limit.
type viewBudget struct {
	readmodel.Budget
	clk clock.Clock
}

func (s *Store) viewContext(ctx context.Context) (context.Context, context.CancelFunc, *viewBudget) {
	var clk clock.Clock = clock.System{}
	docs, timeout := 25_000, 24*time.Second
	if s.list != nil {
		clk, docs, timeout = s.list.clk, s.list.cfg.MaxDocuments, s.list.cfg.ReadBudget
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	return ctx, cancel, &viewBudget{MaxDocuments: docs, ReadDeadline: clk.Now().Add(timeout), clk: clk}
}

func (b *viewBudget) charge(n int) error {
	if n > b.MaxDocuments-b.Charged || !b.clk.Now().Before(b.ReadDeadline) {
		return readmodel.ErrBudgetExhausted
	}
	b.Charged += n
	return nil
}

// Charge offsets even when the server skips them. Limit the query itself
// so a refill cannot read beyond the remaining document allowance.
func (b *viewBudget) window(tx docstore.TenantReadTx, scan *docstore.GroupScan) ([]docstore.ScanRow, error) {
	if err := b.charge(scan.Offset); err != nil {
		return nil, err
	}
	scan.Limit = min(scan.Limit, b.MaxDocuments-b.Charged)
	if scan.Limit <= 0 {
		return nil, readmodel.ErrBudgetExhausted
	}
	rows, err := tx.ScanChildren(nil, *scan)
	if err != nil {
		return nil, err
	}
	return rows, b.charge(max(1, len(rows)))
}
