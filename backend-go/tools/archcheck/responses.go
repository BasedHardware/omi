package main

import (
	"go/ast"
	"go/token"
)

// A close failure cannot undo a completed call. Retrying it can duplicate paid work.
// Match the read result in the same block, not arbitrary deferred resource cleanup.
func checkResponses(s source) []string {
	var problems []string
	for n := range ast.Preorder(s.file) {
		block, ok := n.(*ast.BlockStmt)
		if !ok {
			continue
		}
		for i, stmt := range block.List {
			branch, ok := stmt.(*ast.IfStmt)
			if !ok || i == 0 {
				continue
			}
			read, ok := block.List[i-1].(*ast.AssignStmt)
			if !ok || len(read.Lhs) == 0 {
				continue
			}
			result := ident(read.Lhs[len(read.Lhs)-1])
			if clobbersResponse(branch, result) {
				problems = append(problems, s.at(branch.Pos(), "Body.Close must not turn a successful %s into a retry; join only onto an existing error", result))
			}
		}
	}
	return problems
}

func ident(e ast.Expr) string {
	if id, ok := e.(*ast.Ident); ok {
		return id.Name
	}
	return ""
}

func called(e ast.Expr) string {
	call, ok := e.(*ast.CallExpr)
	if !ok {
		return ""
	}
	if sel, ok := call.Fun.(*ast.SelectorExpr); ok {
		return sel.Sel.Name
	}
	return ident(call.Fun)
}

func clobbersResponse(branch *ast.IfStmt, result string) bool {
	init, ok := branch.Init.(*ast.AssignStmt)
	if !ok || len(init.Rhs) != 1 || result == "" || !requiresNil(branch.Cond, result) {
		return false
	}
	call, ok := init.Rhs[0].(*ast.CallExpr)
	if !ok {
		return false
	}
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok || sel.Sel.Name != "Close" {
		return false
	}
	body, ok := sel.X.(*ast.SelectorExpr)
	return ok && body.Sel.Name == "Body" && replacesResult(branch.Body, result)
}

func replacesResult(body *ast.BlockStmt, result string) bool {
	for _, stmt := range body.List {
		if a, ok := stmt.(*ast.AssignStmt); ok {
			if len(a.Lhs) == 1 && ident(a.Lhs[0]) == result && ident(a.Rhs[0]) != "nil" {
				return true
			}
		}
		if a, ok := stmt.(*ast.ReturnStmt); ok {
			if len(a.Results) > 0 {
				last := ident(a.Results[len(a.Results)-1])
				return last != "nil" && last != result
			}
		}
	}
	return false
}

func requiresNil(cond ast.Expr, result string) bool {
	b, ok := ast.Unparen(cond).(*ast.BinaryExpr)
	if !ok {
		return false
	}
	if b.Op == token.LAND {
		return requiresNil(b.X, result) || requiresNil(b.Y, result)
	}
	return b.Op == token.EQL && (ident(b.X) == result && ident(b.Y) == "nil" || ident(b.Y) == result && ident(b.X) == "nil")
}

// Only the document visibility predicates own this check. For example,
// homemode.Resolve chooses a mode and never reads a conversation.
func checkVisibility(s source) []string {
	const views = "internal/adapters/conversationviews"
	var problems []string
	for _, decl := range s.file.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if !ok || fn.Body == nil {
			continue
		}
		name := fn.Name.Name
		switch {
		case s.dir == views+"/readmodel/rowvisible" && (name == "Visible" || name == "ScoutHidden"),
			s.dir == views+"/readmodel/pagefill" && name == "Scout",
			s.dir == views+"/readmodel/detailread" && name == "Resolve",
			s.dir == views && name == "visibleCandidate",
			s.dir == "internal/playback" && (name == "Active" || name == "Resolve"),
			s.dir == "internal/adapters/playbackworker" && name == "readRow":
			viaActive := s.dir == "internal/playback" && name == "Resolve" && containsCall(fn.Body, "Active")
			if !viaActive && !containsCall(fn.Body, "Quarantined") {
				problems = append(problems, s.at(fn.Pos(), "%s must check Quarantined before exposing pre-pairing data", name))
			}
		}
	}
	return problems
}
