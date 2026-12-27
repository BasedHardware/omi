package main

import (
	"context"
	"net/url"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

type statementMeter struct {
	admin  *pgx.Conn
	db     string
	before int64
}

// openMeter snapshots product database statements from the separate admin
// database after migrations, so measurement queries do not count themselves.
func openMeter(ctx context.Context, adminURL, caseURL string) (*statementMeter, error) {
	u, err := url.Parse(caseURL)
	if err != nil {
		return nil, err
	}
	admin, err := pgx.Connect(ctx, adminURL)
	if err != nil {
		return nil, err
	}
	m := &statementMeter{admin: admin, db: strings.TrimPrefix(u.Path, "/")}
	var installed bool
	err = admin.QueryRow(ctx, "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='pg_stat_statements')").Scan(&installed)
	if err != nil || !installed {
		m.close(ctx)
		return nil, err
	}
	n, err := m.count(ctx)
	if err != nil {
		m.close(ctx)
		return nil, err
	}
	m.before = n
	return m, nil
}

func (m *statementMeter) close(ctx context.Context) {
	if m == nil {
		return
	}
	cleanup, cancel := pg.Cleanup(ctx, time.Second)
	defer cancel()
	if err := m.admin.Close(cleanup); err != nil {
		return
	}
}

func (m *statementMeter) count(ctx context.Context) (int64, error) {
	var n int64
	err := m.admin.QueryRow(ctx, `SELECT COALESCE(sum(calls),0)::bigint FROM pg_stat_statements
		WHERE dbid=(SELECT oid FROM pg_database WHERE datname=$1)
		AND toplevel AND query NOT LIKE '/* replay-observe */%'`, m.db).Scan(&n)
	n -= m.before
	return n, err
}
