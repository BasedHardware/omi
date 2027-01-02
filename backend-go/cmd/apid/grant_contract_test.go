package main

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
)

// Keep the reader contract runnable without Postgres. TestReaderGrants separately
// exercises actual privileges. Scan literals, not Go comments or test fixtures.
func TestAPIDGrantContract(t *testing.T) {
	read := func(path string) string {
		b, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	grants := make(map[string]bool)
	sql := regexp.MustCompile(`--[^\n]*`).ReplaceAllString(read("../../deploy/apid/sql/apid-reader-grants.sql"), "")
	for _, stmt := range regexp.MustCompile(`(?is)\bGRANT\s+SELECT\s+ON\s+TABLE\s+([^;]+?)\s+TO\s+:"role"`).FindAllStringSubmatch(sql, -1) {
		for _, name := range regexp.MustCompile(`:"schema"\.([a-z_0-9]+)`).FindAllStringSubmatch(stmt[1], -1) {
			grants[name[1]] = true
		}
	}
	// #29399: upload uses additional tables absent from the reader role.
	// Keep these exceptions confined to the upload sources.
	uploadOnly := map[string]bool{
		"session_privacy_refresh":   true,
		"session_engine_seals":      true,
		"session_external_receipts": true,
		"session_external_parts":    true,
		"session_record_retention":  true,
	}
	for table := range uploadOnly {
		if grants[table] {
			t.Errorf("%s now has a reader grant; remove its upload exception", table)
		}
	}
	check := func(path, query string, upload bool) {
		for _, table := range apidTables(query) {
			if !grants[table] && (!upload || !uploadOnly[table]) {
				t.Errorf("%s references %s without a declared apid grant; check deploy/apid/sql/apid-reader-grants.sql", path, table)
			}
		}
	}
	// Only the adapters wired into receipt and upload routes, excluding worker jobs.
	const adapters = "../../internal/adapters/"
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	files = append(files,
		"../../internal/platform/pg/session_fence.go",
		"../../internal/queue/scope.go",
		adapters+"sessionstore/store.go",
		adapters+"sessionstore/status.go",
	)
	for _, path := range files {
		if !strings.HasSuffix(path, "_test.go") {
			scanAPIDSQL(t, path, false, check)
		}
	}
	for _, path := range []string{
		"sessionprivacy/store.go",
		"sessionprivacy/original.go",
		"sessionprivacy/purge.go",
		"sessionstore/admit.go",
		"sessionstore/original.go",
		"sessionstore/external_upload.go",
		"sessionstore/engine_seal.go",
	} {
		scanAPIDSQL(t, adapters+path, true, check)
	}
	// These SQL functions run with the caller's privileges.
	for _, path := range []string{
		"../../internal/queue/migrations/002_tenant_admission.sql",
		adapters + "sessionprivacy/migrations/007_publication_parked.sql",
	} {
		check(path, read(path), false)
	}
}

func scanAPIDSQL(t *testing.T, path string, upload bool, check func(string, string, bool)) {
	t.Helper()
	f, err := parser.ParseFile(token.NewFileSet(), path, nil, 0)
	if err != nil {
		t.Fatal(err)
	}
	for _, decl := range f.Decls {
		// The privacy store also implements worker-only purge and accounting jobs.
		if strings.Contains(path, "/sessionprivacy/") || strings.HasSuffix(path, "/queue/scope.go") {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok {
				continue
			}
			switch fn.Name.Name {
			case "Tenant", "withTenant", "Ready", "Admit", "DiscardUncommitted":
			default:
				continue
			}
		}
		var parts []string
		ast.Inspect(decl, func(n ast.Node) bool {
			if lit, ok := n.(*ast.BasicLit); ok && lit.Kind == token.STRING {
				query, err := strconv.Unquote(lit.Value)
				if err != nil {
					t.Fatal(err)
				}
				parts = append(parts, query)
			}
			return true
		})
		// SQL constants can concatenate several literals around projection expressions.
		sep := ";"
		if _, ok := decl.(*ast.GenDecl); ok {
			sep = " "
		}
		query := strings.Join(parts, sep)
		if apidStatement.MatchString(query) {
			check(path, query, upload)
		}
	}
}

var (
	apidStatement = regexp.MustCompile(`(?i)\b(select|insert|update|delete)\b`)
	apidRelation  = regexp.MustCompile(`(?i)\b(from|join|insert\s+into|update)\s+((?:\w+\.)?\w+(?:\s*,\s*(?:\w+\.)?\w+)*)`)
	apidCTE       = regexp.MustCompile(`(?i)(?:\bwith|,)\s*(\w+)\s+as\s+(?:materialized\s+)?\(`)
)

func apidTables(query string) []string {
	query = strings.ToLower(query)
	// JOIN LATERAL introduces a subquery. Its own FROM and JOIN clauses
	// still contribute tables to the grant check.
	skip := map[string]bool{"set": true, "lateral": true, "unnest": true, "session_publication_targets": true}
	for _, m := range apidCTE.FindAllStringSubmatch(query, -1) {
		skip[m[1]] = true
	}
	var tables []string
	for _, m := range apidRelation.FindAllStringSubmatch(query, -1) {
		for name := range strings.SplitSeq(m[2], ",") {
			name = strings.TrimSpace(name)
			name = name[strings.LastIndex(name, ".")+1:]
			if !skip[name] {
				tables = append(tables, name)
			}
		}
	}
	return tables
}

func TestAPIDTables(t *testing.T) {
	query := `WITH c AS MATERIALIZED (SELECT 1 FROM session_chunks)
 SELECT 1 FROM c JOIN queue_tenants ON true
 CROSS JOIN LATERAL (SELECT 1 FROM public.sessions LIMIT 1) s
 LEFT JOIN LATERAL (SELECT 1 FROM new_receipt_table LIMIT 1) r ON true
 WHERE EXISTS (
 SELECT FROM session_owner_privacy,session_privacy_refresh,
 new_upload_table,session_publication_targets(clock_timestamp(), 0))`
	want := []string{"session_chunks", "queue_tenants", "sessions", "new_receipt_table", "session_owner_privacy", "session_privacy_refresh", "new_upload_table"}
	if got := apidTables(query); !slices.Equal(got, want) {
		t.Fatalf("tables = %v, want %v", got, want)
	}
}
