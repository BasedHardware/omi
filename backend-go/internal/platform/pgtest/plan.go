package pgtest

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Incremental sorts report disk usage separately for each group type.
type sortGroups struct {
	Disk *struct {
		Peak int `json:"Peak Sort Space Used"`
	} `json:"Sort Space Disk"`
}

type planNode struct {
	Full      sortGroups `json:"Full-sort Groups"`
	Presorted sortGroups `json:"Pre-sorted Groups"`
	Type      string     `json:"Node Type"`
	Relation  string     `json:"Relation Name"`
	Index     string     `json:"Index Name"`
	Space     string     `json:"Sort Space Type"`
	Plans     []planNode `json:"Plans"`
}

// CheckPlan executes the production statement in a disposable transaction.
// Callers ANALYZE after loading their fixtures. Check table size, not the
// rows a filter or LIMIT happened to return.
func CheckPlan(t *testing.T, pool *pgxpool.Pool, name, query string, args ...any) {
	t.Helper()
	t.Run(name, func(t *testing.T) {
		ctx := t.Context()
		tx, err := pool.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer func() {
			if err := tx.Rollback(ctx); err != nil {
				t.Error(err)
			}
		}()
		if _, err := tx.Exec(ctx, "SET LOCAL work_mem='1MB'"); err != nil {
			t.Fatal(err)
		}
		var raw []byte
		if err := tx.QueryRow(ctx, "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query, args...).Scan(&raw); err != nil {
			t.Fatal(err)
		}
		var result []struct {
			Plan planNode `json:"Plan"`
		}
		if err := json.Unmarshal(raw, &result); err != nil {
			t.Fatal(err)
		}
		if len(result) != 1 || result[0].Plan.Type == "" || result[0].Plan.Type == "Function Scan" {
			t.Fatalf("expected a visible statement plan: %s", raw)
		}
		result[0].Plan.check(t, tx)
		if t.Failed() {
			t.Log(string(raw))
		}
	})
}

func (p planNode) isSeqScan() bool {
	return strings.Contains(p.Type, "Seq Scan")
}

func (p planNode) check(t *testing.T, tx pgx.Tx) {
	t.Helper()
	t.Log(p.Type, p.Relation, p.Index, p.Space)
	if p.Space == "Disk" || p.Full.Disk != nil || p.Presorted.Disk != nil {
		t.Error("disk sort")
	}
	if p.isSeqScan() {
		var rows int
		if err := tx.QueryRow(t.Context(), "SELECT count(*) FROM "+pgx.Identifier{p.Relation}.Sanitize()).Scan(&rows); err != nil {
			t.Fatal(err)
		}
		// Exceptions must name one poll and relation and justify the scan.
		allowed := map[string]string{
			"TestPrivacyPollPlans/refresh/queue_tenants": "one narrow row per owner, read once every ten minutes",
		}
		if rows > 10000 && allowed[t.Name()+"/"+p.Relation] == "" {
			t.Errorf("%s on %s (%d rows)", p.Type, p.Relation, rows)
		}
	}
	for _, child := range p.Plans {
		child.check(t, tx)
	}
}
