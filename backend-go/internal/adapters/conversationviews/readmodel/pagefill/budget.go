package pagefill

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// exhausted is ListReadBudgetExhausted. It is readmodel.ErrBudgetExhausted to errors.Is.
type exhausted struct{ reason string }

func (e exhausted) Error() string { return "list read budget exhausted: " + e.reason }

func (exhausted) Unwrap() error { return readmodel.ErrBudgetExhausted }

func isExhausted(err error) bool { return errors.Is(err, readmodel.ErrBudgetExhausted) }

// raised is how the page fill sees an error from a read it called (visible, prepare): budget
// exhaustion ends the page as Python's ListReadBudgetExhausted does, and at or past the read
// deadline the route serves the prefix whatever the read raised. Every other error propagates.
func (f *filler) raised(err error) error {
	switch {
	case isExhausted(err) && f.b.Charged > f.b.MaxDocuments:
		return f.exhaust("documents")
	case isExhausted(err) || !f.clk.Now().Before(f.b.ReadDeadline):
		return f.exhaust("deadline")
	}
	return err
}

// shown is the visibility predicate with its errors seen as the page fill sees them.
func (f *filler) shown(fields map[string]any) (bool, error) {
	ok, err := f.visible(fields)
	if err != nil {
		return false, f.raised(err)
	}
	return ok, nil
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

// window streams one query to each, which reports whether the page stops at that row; it
// returns the rows read. Like Python's streamed query the read stops at that row, so no row
// past it is read. Python charges each streamed row as it is pulled and stops at the first
// charge past the allowance, so the window asks for at most that row: one past what remains,
// or one row once the budget is spent. guarded is false only for the archive scan's later
// windows, which Python reads as one stream with one deadline check before it.
func (f *filler) window(q readmodel.Query, guarded bool, each func(*readmodel.Stored) (bool, error)) (int, error) {
	if guarded {
		if err := f.guard(); err != nil {
			return 0, err
		}
	}
	stop := 1
	if f.reason == "" {
		stop = max(1, f.b.MaxDocuments-f.b.Charged+1)
	}
	q.Limit = min(q.Limit, stop)
	fetched := 0
	err := f.src.Window(q, func(s readmodel.Stored) (bool, error) {
		fetched++
		return each(&s)
	})
	return fetched, err
}
