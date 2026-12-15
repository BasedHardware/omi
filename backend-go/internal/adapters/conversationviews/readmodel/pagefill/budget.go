package pagefill

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// exhausted is ListReadBudgetExhausted.
type exhausted struct{ reason string }

func (e exhausted) Error() string { return "list read budget exhausted: " + e.reason }

func isExhausted(err error) bool {
	var e exhausted
	return errors.As(err, &e)
}

func (f *filler) exhaust(reason string) error {
	if f.reason == "" {
		f.reason = reason
	}
	return exhausted{f.reason}
}

// check is ListReadBudget.check.
func (f *filler) check() error {
	if f.reason != "" {
		return exhausted{f.reason}
	}
	if f.b.Charged > f.b.MaxDocuments {
		return f.exhaust("documents")
	}
	if !f.clk.Now().Before(f.b.ReadDeadline) {
		return f.exhaust("deadline")
	}
	return nil
}

// charge is ListReadBudget.charge.
func (f *filler) charge(n int) error {
	f.b.Charged += n
	return f.check()
}

// guard is ListReadBudget.rpc_timeout for a non-strict budget: no read starts within minRPC
// of the deadline. Like Python it does not look at an earlier exhaustion.
func (f *filler) guard() error {
	if f.b.ReadDeadline.Sub(f.clk.Now()) <= minRPC {
		f.reason = "deadline"
		return exhausted{"deadline"}
	}
	return nil
}

// window reads one query. Python charges each streamed row as it is pulled and stops at the
// first charge past the allowance, so the window asks for at most that row: one past what
// remains, or one row once the budget is spent. guarded is false only for the archive scan's
// later windows, which Python reads as one stream with one deadline check before it.
func (f *filler) window(q readmodel.Query, guarded bool) ([]readmodel.Stored, error) {
	if guarded {
		if err := f.guard(); err != nil {
			return nil, err
		}
	}
	stop := 1
	if f.reason == "" {
		stop = max(1, f.b.MaxDocuments-f.b.Charged+1)
	}
	q.Limit = min(q.Limit, stop)
	return f.src.Window(q)
}
