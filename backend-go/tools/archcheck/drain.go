package main

import (
	"go/ast"
	"go/token"
)

func checkDrain(s source) []string {
	var problems []string
	for _, d := range s.file.Decls {
		fn, ok := d.(*ast.FuncDecl)
		if !ok || fn.Body == nil {
			continue
		}
		switch {
		case s.dir == "internal/platform/apix" && fn.Name.Name == "ready" && fn.Recv != nil:
			if pos := unguardedReady(fn.Body); pos.IsValid() {
				problems = append(problems, s.at(pos, "reload draining.Load after probes before reporting ready"))
			}
		case s.dir == "internal/platform/apix" && fn.Name.Name == "shutdown":
			if pos := freshShutdown(fn.Body); pos.IsValid() {
				problems = append(problems, s.at(pos, "Shutdown must use grace or a timeout derived from the remaining grace"))
			}
		case s.dir == "cmd/workerd" && fn.Name.Name == "serve":
			if pos := racingClose(fn.Body); pos.IsValid() {
				problems = append(problems, s.at(pos, "wait for HTTP Shutdown before store.Close so handlers keep a live store"))
			}
		}
	}
	return problems
}

func unguardedReady(body *ast.BlockStmt) token.Pos {
	guarded := false
	for _, stmt := range body.List {
		if containsCall(stmt, "ask") {
			guarded = false
		}
		if branch, ok := stmt.(*ast.IfStmt); ok && called(branch.Cond) == "Load" {
			guarded = drainingGuard(branch)
		}
		if expr, ok := stmt.(*ast.ExprStmt); ok && !guarded && called(expr.X) == "WriteHeader" {
			if call, ok := expr.X.(*ast.CallExpr); ok && len(call.Args) == 1 && successStatus(call.Args[0]) {
				return call.Pos()
			}
		}
	}
	return token.NoPos
}

func drainingGuard(branch *ast.IfStmt) bool {
	for n := range ast.Preorder(branch.Cond) {
		if sel, ok := n.(*ast.SelectorExpr); ok && sel.Sel.Name == "draining" && len(branch.Body.List) > 0 {
			_, returns := branch.Body.List[len(branch.Body.List)-1].(*ast.ReturnStmt)
			return returns
		}
	}
	return false
}

func successStatus(e ast.Expr) bool {
	if v, ok := e.(*ast.SelectorExpr); ok {
		return v.Sel.Name == "StatusOK"
	}
	if v, ok := e.(*ast.BasicLit); ok {
		return v.Value == "200"
	}
	return false
}

// The API gets the full grace. The ops server may use a shorter child,
// but starting another timeout from WithoutCancel extends the deadline.
func freshShutdown(body *ast.BlockStmt) token.Pos {
	within := map[string]bool{"grace": true}
	for n := range ast.Preorder(body) {
		if v, ok := n.(*ast.AssignStmt); ok {
			if len(v.Rhs) == 1 && called(v.Rhs[0]) == "WithTimeout" {
				if c, ok := v.Rhs[0].(*ast.CallExpr); ok && len(c.Args) > 0 && within[ident(c.Args[0])] {
					within[ident(v.Lhs[0])] = true
				}
			}
		}
		if v, ok := n.(*ast.CallExpr); ok {
			if called(v) == "Shutdown" && len(v.Args) == 1 && !within[ident(v.Args[0])] {
				return v.Pos()
			}
		}
	}
	return token.NoPos
}

// workerd drains listeners in an errgroup. Waiting for maintenance alone
// does not join those handlers, even if both waits run in one goroutine.
func racingClose(body *ast.BlockStmt) token.Pos {
	group := ""
	for n := range ast.Preorder(body) {
		if c, ok := n.(*ast.CallExpr); ok && called(c) == "Go" && containsCall(c, "Shutdown") {
			group = receiver(c)
		}
	}
	for n := range ast.Preorder(body) {
		g, ok := n.(*ast.GoStmt)
		if !ok {
			continue
		}
		if pos := closeBeforeWait(g.Call, group); pos.IsValid() {
			return pos
		}
	}
	return token.NoPos
}

func closeBeforeWait(goCall *ast.CallExpr, group string) token.Pos {
	for child := range ast.Preorder(goCall) {
		c, ok := child.(*ast.CallExpr)
		if !ok {
			continue
		}
		if group != "" && receiver(c) == group && called(c) == "Wait" {
			return token.NoPos
		}
		if receiver(c) == "store" && called(c) == "Close" {
			return c.Pos()
		}
	}
	return token.NoPos
}

func containsCall(n ast.Node, name string) bool {
	for child := range ast.Preorder(n) {
		if c, ok := child.(*ast.CallExpr); ok && called(c) == name {
			return true
		}
	}
	return false
}
