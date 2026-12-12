package main

import (
	"go/ast"
	"slices"
	"strings"
)

// go list without -test includes transitive imports but excludes command tests.
func commandTesting(dir string, pkg buildPackage) []string {
	if pkg.Name != "main" || !strings.HasPrefix(dir, "cmd/") {
		return nil
	}
	// Shrink only. internal/queue/guard.go imports testing for test constructors (#28180).
	legacy := false
	switch dir {
	case "cmd/batchreplayd", "cmd/batchshadowd", "cmd/jobd", "cmd/workerd":
		legacy = true
	}
	linked := slices.Contains(pkg.Deps, "testing")
	if legacy && !linked {
		return []string{dir + ": remove the obsolete testing exception from archcheck"}
	}
	if linked && !legacy {
		return []string{dir + ": production command depends on testing; move test helpers out of its import graph"}
	}
	return nil
}

func checkFixtureOrder(t *tree) []string {
	var problems []string
	for _, s := range t.sources {
		if !s.test {
			continue
		}
		platform := t.module + "/internal/platform/"
		redis := importAlias(s, platform+"redisx/redistest")
		docs := importAlias(s, platform+"docstore/docstoretest")
		// One existing assertion registered before Redis can skip (#28180).
		const desktop = "internal/adapters/desktopstore/emulator_test.go"
		pending := s.path == desktop
		if redis == "" && docs == "" && !pending {
			continue
		}
		for _, decl := range s.file.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok || fn.Body == nil {
				continue
			}
			for _, call := range lateOpens(fn.Body, redis, docs) {
				if pending && fn.Name.Name == "TestPublicRoutesWithRedisAndFirestoreFences" && receiver(call) == redis {
					pending = false
					continue
				}
				problems = append(problems, s.at(call.Pos(), "%s.Open can skip the test and still run cleanup; open fixtures before registering Cleanup", receiver(call)))
			}
		}
		if pending {
			problems = append(problems, desktop+": remove the obsolete cleanup exception from archcheck")
		}
	}
	return problems
}

func receiver(call *ast.CallExpr) string {
	if sel, ok := call.Fun.(*ast.SelectorExpr); ok {
		if id, ok := sel.X.(*ast.Ident); ok {
			return id.Name
		}
	}
	return ""
}

// Only a standalone Cleanup in an enclosing block precedes the Open.
// A subtest or callback starts its own scope, even when its parameter is also t.
func lateOpens(body *ast.BlockStmt, redis, docs string) []*ast.CallExpr {
	cleanups := map[*ast.BlockStmt][]string{}
	var late []*ast.CallExpr
	ast.PreorderStack(body, nil, func(n ast.Node, parents []ast.Node) bool {
		call, ok := n.(*ast.CallExpr)
		if !ok || len(call.Args) == 0 {
			return true
		}
		sel, selector := call.Fun.(*ast.SelectorExpr)
		name := receiver(call)
		if !selector || name == "" {
			return true
		}
		if sel.Sel.Name == "Cleanup" && len(parents) >= 2 {
			// Releasing an already acquired resource is safe even on Skip.
			if method, isMethod := call.Args[0].(*ast.SelectorExpr); isMethod && method.Sel.Name == "Close" {
				return true
			}
			block, inBlock := parents[len(parents)-2].(*ast.BlockStmt)
			if _, standalone := parents[len(parents)-1].(*ast.ExprStmt); inBlock && standalone {
				cleanups[block] = append(cleanups[block], name)
			}
			return true
		}
		arg, ok := call.Args[0].(*ast.Ident)
		if !ok || sel.Sel.Name != "Open" || (name != redis && name != docs) {
			return true
		}
		for _, parent := range slices.Backward(parents) {
			if _, nested := parent.(*ast.FuncLit); nested {
				return true
			}
			if block, isBlock := parent.(*ast.BlockStmt); isBlock && slices.Contains(cleanups[block], arg.Name) {
				late = append(late, call)
				return true
			}
		}
		return true
	})
	return late
}
