package main

import (
	"go/ast"
	"go/token"
	"regexp"
	"strings"
)

var (
	sessionTable   = regexp.MustCompile(`\b(?:from|join)\s+(sessions|session_\w+|owner_usage|candidates)\b(?:\s+(?:as\s+)?(\w+))?`)
	usingTenant    = regexp.MustCompile(`\bjoin\s+queue_tenants\s+(?:(?:as\s+)?\w+\s+)?using\s*\([^)]*\buid\b`)
	tenantJoin     = regexp.MustCompile(`\bjoin\s+queue_tenants\s+(?:as\s+)?(\w+)\s+on\b`)
	uidEquality    = regexp.MustCompile(`\b(\w+)\.uid\s*=\s*(\w+)\.uid\b(\s+collate\s+"default")?`)
	leftJoin       = regexp.MustCompile(`\bfrom\s+\w+\s+(?:as\s+)?(\w+)\s+left\s+(?:outer\s+)?join\s+\w+\s+(?:as\s+)?(\w+)\b.*?\bwhere\s+(.+)`)
	predicateToken = regexp.MustCompile(`'(?:''|[^'])*'|[()]|\b(?:or|order|group|limit|union)\b|\b\w+\.`)
)

func checkSessionSQL(s source) []string {
	switch s.dir {
	case "internal/adapters/sessionstore", "internal/adapters/sessionprivacy", "internal/queue":
	default:
		return nil
	}
	var problems []string
	ast.Inspect(s.file, func(n ast.Node) bool {
		if e, ok := n.(*ast.BinaryExpr); ok {
			if e.Op != token.ADD {
				return true
			}
		} else if e, ok := n.(*ast.BasicLit); ok {
			if e.Kind != token.STRING {
				return false
			}
		} else {
			return true
		}
		sql := strings.ToLower(rawSQL(n))
		if !strings.Contains(sql, "join") {
			return false
		}
		if strings.Contains(sql, "queue_tenants") && blindTenantJoin(sql) {
			problems = append(problems, s.at(n.Pos(), `join queue_tenants.uid by parameter or COLLATE "default" to use the tenant index`))
		}
		if strings.Contains(sql, "left") && crossJoinOR(sql) {
			problems = append(problems, s.at(n.Pos(), "split OR across LEFT JOIN inputs into separate indexed queries"))
		}
		return false
	})
	return problems
}

// Keep the shape of e.g. WHERE (s.<predicate>) OR (c.uid=...). Never
// interpret interpolated Go identifiers as SQL keywords or table names.
func rawSQL(n ast.Node) string {
	if e, ok := n.(*ast.BinaryExpr); ok {
		if e.Op == token.ADD {
			return rawSQL(e.X) + rawSQL(e.Y)
		}
	}
	if e, ok := n.(*ast.BasicLit); ok {
		if strings.HasPrefix(e.Value, "`") {
			return strings.Trim(e.Value, "`")
		}
	}
	return "_"
}

// Session uid columns use "C", queue_tenants uses the database default.
// candidates carries sessions.uid, whereas unnest parameters and queue jobs
// already have the database collation.
func blindTenantJoin(sql string) bool {
	tables := sessionTable.FindAllStringSubmatch(sql, -1)
	if len(tables) == 0 {
		return false
	}
	if usingTenant.MatchString(sql) {
		return true
	}
	aliases := map[string]bool{}
	for _, table := range tables {
		aliases[table[1]] = true
		aliases[table[2]] = true
	}
	for _, tenant := range tenantJoin.FindAllStringSubmatch(sql, -1) {
		for _, eq := range uidEquality.FindAllStringSubmatch(sql, -1) {
			if eq[3] == "" && (tenant[1] == eq[1] && aliases[eq[2]] || tenant[1] == eq[2] && aliases[eq[1]]) {
				return true
			}
		}
	}
	return false
}

func crossJoinOR(sql string) bool {
	m := leftJoin.FindStringSubmatch(strings.Join(strings.Fields(sql), " "))
	if m == nil {
		return false
	}
	// Ignore quoted values and ORs inside a predicate or subquery.
	depth := 0
	var left, right, or bool
	for _, word := range predicateToken.FindAllString(m[3], -1) {
		switch word {
		case "(":
			depth++
		case ")":
			depth--
		case "order", "group", "limit", "union":
			if depth == 0 {
				return left && right && or
			}
		case "or":
			or = or || depth == 0
		default:
			left = left || word == m[1]+"."
			right = right || word == m[2]+"."
		}
	}
	return left && right && or
}
