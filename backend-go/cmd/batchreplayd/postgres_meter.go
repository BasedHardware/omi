package main

import (
	"context"
	"net/url"
	"strings"

	"github.com/jackc/pgx/v5"
)

type statementMeter struct {
	admin  *pgx.Conn
	db     string
	before int64
}

// openMeter snapshots product database statements from the separate admin
// database after migrations, so measurement queries do not count themselves.
func openMeter(ctx context.Context, adminURL, caseURL string) (*statementMeter, error) {
	admin, err := pgx.Connect(ctx, adminURL)
	if err != nil {
		return nil, err
	}
	u, err := url.Parse(caseURL)
	if err != nil {
		return nil, err
	}
	m := &statementMeter{admin: admin, db: strings.TrimPrefix(u.Path, "/")}
	var installed bool
	err = admin.QueryRow(ctx, "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='pg_stat_statements')").Scan(&installed)
	if err != nil || !installed {
		m.close()
		return nil, err
	}
	n, err := m.count(ctx)
	if err != nil {
		m.close()
		return nil, err
	}
	m.before = *n
	return m, nil
}

func (m *statementMeter) close() {
	if m == nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 1e9)
	defer cancel()
	if err := m.admin.Close(ctx); err != nil {
		return
	}
}

func (m *statementMeter) count(ctx context.Context) (*int64, error) {
	if m == nil {
		return nil, nil
	}
	var n int64
	err := m.admin.QueryRow(ctx, `SELECT COALESCE(sum(calls),0)::bigint FROM pg_stat_statements
		WHERE dbid=(SELECT oid FROM pg_database WHERE datname=$1)
		AND toplevel AND query NOT LIKE '/* replay-observe */%'`, m.db).Scan(&n)
	n -= m.before
	return &n, err
}
