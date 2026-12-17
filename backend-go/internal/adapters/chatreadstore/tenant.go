package chatreadstore

import (
	"context"
	"time"
)

// TenantTx is the read-only subset of TenantReadTx.
type TenantTx[Q, R any] interface {
	Get([]string, any) (bool, error)
	ScanChildren([]string, Q) ([]R, error)
}

// Scan describes a resumable child query.
type Scan[Q, F, O, R any] interface {
	~scanFields[F, O]
	AfterRow(R) (Q, error)
}

// Filter is an equality predicate.
type Filter interface {
	~struct {
		Field, Operator string
		Value           any
	}
}

// Order describes an ordered field.
type Order interface {
	~struct {
		Field      string
		Descending bool
	}
}

// Result is a snapshot with a relative document path.
type Result interface{ ~scanRow }

// Live supplies the owner and request lifetime.
type Live interface {
	Tenant() string
	Err() error
}

// Bind adapts a docstore.TenantReadTx without importing the platform client
// into a family package. Type inference checks the GroupScan and ScanRow
// layouts at compile time. Only direct children of the fenced user are read.
func Bind[C context.Context, L Live, T TenantTx[Q, R], Q Scan[Q, F, O, R], F Filter, O Order, R Result](readTenant func(C, L, func(T) error) error) func(C, L, func(Snapshot) error) error {
	return func(ctx C, live L, visit func(Snapshot) error) error {
		return readTenant(ctx, live, func(tx T) error {

			return visit(snapshot(tx))
		})
	}
}
func snapshot[T TenantTx[Q, R], Q Scan[Q, F, O, R], F Filter, O Order, R Result](tx T) Snapshot {
	var run func(Q, int) (Page, error)
	run = func(q Q, limit int) (Page, error) {
		// Update the page size without discarding the typed Firestore cursor.
		scan := scanFields[F, O](q)
		scan.Limit = limit
		rows, err := tx.ScanChildren(nil, Q(scan))
		if err != nil {
			return Page{}, err
		}
		p := Page{Rows: make([]Row, len(rows))}
		for i, r := range rows {
			p.Rows[i] = scanRow(r).Fields
		}
		if len(rows) == limit {
			p.Next = func(n int) (Page, error) {
				next, err := q.AfterRow(rows[len(rows)-1])
				if err != nil {
					return Page{}, err
				}
				return run(next, n)
			}
		}
		return p, nil
	}
	return Snapshot{Get: tx.Get, Scan: func(req Query) (Page, error) {
		var orders []O
		if req.Newest {
			orders = []O{{Field: "created_at", Descending: true}}
		}
		scan := Q{Collection: req.Collection, FullDocument: true, Filters: []F{{Field: req.Field, Operator: "==", Value: req.Value}}, DocumentIDDescending: req.Newest, Orders: orders}
		return run(scan, req.Limit)
	}}
}

type scanFields[F, O any] = struct {
	Collection           string
	Filters              []F
	Orders               []O
	Fields               []string
	After                []any
	AfterPath            string
	Limit                int
	Offset               int
	DocumentIDDescending bool
	FullDocument         bool
	StartPath            string
}

type scanRow = struct {
	Path       string
	Fields     map[string]any
	UpdateTime time.Time
}
