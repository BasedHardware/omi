package main

import (
	"go/ast"
	"go/constant"
	"go/importer"
	"go/token"
	"go/types"
	"slices"
	"strconv"
)

func (f *finder) skipUnobservable(file *ast.File) {
	if !slices.ContainsFunc(file.Imports, func(spec *ast.ImportSpec) bool {
		path, err := strconv.Unquote(spec.Path.Value)
		if err != nil {
			return false
		}
		switch path {
		case "log", "log/slog", "math", "strconv":
			return true
		}
		return false
	}) {
		return
	}
	a := observation{
		info: types.Info{
			Uses: make(map[*ast.Ident]types.Object),
			Defs: make(map[*ast.Ident]types.Object),
		},
		local: make(map[*types.Func]*ast.BlockStmt),
	}
	// Partial type information is enough for stdlib calls and same-file helpers.
	// An unresolved call remains eligible for mutation.
	cfg := types.Config{Importer: importer.Default(), Error: func(error) {}}
	if pkg, err := cfg.Check("mutation.local/"+file.Name.Name, f.fset, []*ast.File{file}, &a.info); err != nil && pkg == nil {
		return
	}
	for _, decl := range file.Decls {
		if decl, ok := decl.(*ast.FuncDecl); ok && decl.Body != nil {
			if fn, ok := a.info.Defs[decl.Name].(*types.Func); ok {
				a.local[fn] = decl.Body
			}
		}
	}
	ast.Inspect(file, func(n ast.Node) bool {
		if stmt, ok := n.(*ast.ExprStmt); ok {
			if call, ok := ast.Unparen(stmt.X).(*ast.CallExpr); ok && a.logOnly(call) {
				f.skip[stmt] = true
				return false
			}
		}
		if call, ok := n.(*ast.CallExpr); ok {
			if a.logOnly(call) {
				f.skip[call] = true
				return false
			}
			a.skipEquivalentMath(call, f.skip)
			a.skipEquivalentParseFloat(call, f.skip)
		}
		return true
	})
}

type observation struct {
	info  types.Info
	local map[*types.Func]*ast.BlockStmt
}

func (a observation) callee(call *ast.CallExpr) *types.Func {
	fun := ast.Unparen(call.Fun)
	if sel, ok := fun.(*ast.SelectorExpr); ok {
		fun = sel.Sel
	}
	if id, ok := fun.(*ast.Ident); ok {
		if fn, ok := a.info.Uses[id].(*types.Func); ok {
			return fn
		}
	}
	return nil
}

func (a observation) logOnly(call *ast.CallExpr) bool {
	fn := a.callee(call)
	if loggerMethod(fn) {
		return a.logInputs(call)
	}
	// A one-statement wrapper, such as the map cache's dropped method.
	body := a.local[fn]
	if body == nil || len(body.List) != 1 || !a.logInputs(call) {
		return false
	}
	stmt, ok := body.List[0].(*ast.ExprStmt)
	if !ok {
		return false
	}
	nested, ok := ast.Unparen(stmt.X).(*ast.CallExpr)
	return ok && loggerMethod(a.callee(nested)) && a.logInputs(nested)
}

func loggerMethod(fn *types.Func) bool {
	if fn == nil || fn.Pkg() == nil {
		return false
	}
	switch fn.Pkg().Path() {
	case "log/slog":
		switch fn.Name() {
		case "Debug", "DebugContext", "Info", "InfoContext", "Warn", "WarnContext",
			"Error", "ErrorContext", "Log", "LogAttrs":
			return true
		}
	case "log":
		switch fn.Name() {
		case "Print", "Printf", "Println":
			return true
		}
	}
	return false
}

func (a observation) logInputs(call *ast.CallExpr) bool {
	// Evaluating a receiver or argument can itself call a port. Leave such calls
	// and their enclosing statements in the mutation pool.
	return a.logValue(call.Fun, true) && !slices.ContainsFunc(call.Args, func(arg ast.Expr) bool {
		return !a.logValue(arg, true)
	})
}

func (a observation) logValue(expr ast.Expr, allowLocal bool) bool {
	expr = ast.Unparen(expr)
	if _, ok := expr.(*ast.Ident); ok {
		return true
	}
	if _, ok := expr.(*ast.BasicLit); ok {
		return true
	}
	if value, ok := expr.(*ast.SelectorExpr); ok {
		return a.logValue(value.X, allowLocal)
	}
	if value, ok := expr.(*ast.UnaryExpr); ok {
		return value.Op != token.ARROW && a.logValue(value.X, allowLocal)
	}
	if value, ok := expr.(*ast.BinaryExpr); ok {
		if value.Op == token.QUO || value.Op == token.REM || value.Op == token.SHL || value.Op == token.SHR {
			return false
		}
		return a.logValue(value.X, allowLocal) && a.logValue(value.Y, allowLocal)
	}
	call, ok := expr.(*ast.CallExpr)
	if !ok || !a.logValue(call.Fun, allowLocal) || slices.ContainsFunc(call.Args, func(arg ast.Expr) bool {
		return !a.logValue(arg, allowLocal)
	}) {
		return false
	}
	fn := a.callee(call)
	return fn != nil && fn.Name() != "Operation" && (diagnosticValue(fn) || allowLocal && a.diagnosticBody(a.local[fn]))
}

func diagnosticValue(fn *types.Func) bool {
	if fn == nil || fn.Pkg() == nil {
		return false
	}
	switch fn.Pkg().Path() {
	case "fmt":
		return fn.Name() == "Sprintf"
	case "errors":
		return fn.Name() == "Is"
	case "log/slog":
		switch fn.Name() {
		case "Any", "Bool", "Duration", "Float64", "Group", "GroupAttrs",
			"Int", "Int64", "String", "Time", "Uint64", "Default", "With", "WithGroup":
			return true
		}
	}
	return false
}

// A local diagnostic helper may select a returned value, but cannot execute a
// port call or write state. Its own branches and returns remain mutation sites.
func (a observation) diagnosticBody(body *ast.BlockStmt) bool {
	if body == nil {
		return false
	}
	for _, stmt := range body.List {
		if node, ok := stmt.(*ast.ReturnStmt); ok {
			if slices.ContainsFunc(node.Results, func(result ast.Expr) bool { return !a.logValue(result, false) }) {
				return false
			}
			continue
		}
		node, ok := stmt.(*ast.IfStmt)
		if !ok || node.Init != nil || node.Else != nil || !a.logValue(node.Cond, false) || !a.diagnosticBody(node.Body) {
			return false
		}
	}
	return true
}

func (a observation) skipEquivalentMath(call *ast.CallExpr, skip map[ast.Node]bool) {
	fn := a.callee(call)
	if fn == nil || fn.Pkg() == nil || fn.Pkg().Path() != "math" || len(call.Args) == 0 {
		return
	}
	switch fn.Name() {
	case "Inf":
		if lit := equivalentSignLiteral(call.Args[0], false); lit != nil {
			skip[lit] = true
		}
	case "IsInf", "IsNaN":
		// Both versions of an integer literal convert to finite floats.
		if lit, ok := ast.Unparen(call.Args[0]).(*ast.BasicLit); ok && lit.Kind == token.INT {
			skip[lit] = true
		}
		if fn.Name() == "IsInf" && len(call.Args) == 2 {
			if lit := equivalentSignLiteral(call.Args[1], true); lit != nil {
				skip[lit] = true
			}
		}
	}
}

func (a observation) skipEquivalentParseFloat(call *ast.CallExpr, skip map[ast.Node]bool) {
	fn := a.callee(call)
	if fn == nil || fn.Pkg() == nil || fn.Pkg().Path() != "strconv" || fn.Name() != "ParseFloat" || len(call.Args) != 2 {
		return
	}
	lit, ok := ast.Unparen(call.Args[1]).(*ast.BasicLit)
	if !ok || lit.Kind != token.INT {
		return
	}
	replacement, ok := changed(lit)
	if !ok {
		return
	}
	before, beforeErr := strconv.ParseInt(lit.Value, 0, 64)
	after, afterErr := strconv.ParseInt(replacement, 0, 64)
	// ParseFloat selects float32 only for bit size 32. Crossing that boundary
	// can change rounding or errors. Other bit sizes take the same float64 path.
	if beforeErr == nil && afterErr == nil && before != 32 && after != 32 {
		skip[lit] = true
	}
}

func equivalentSignLiteral(expr ast.Expr, distinguishZero bool) *ast.BasicLit {
	arg := ast.Unparen(expr)
	sign := 1
	if unary, ok := arg.(*ast.UnaryExpr); ok && (unary.Op == token.SUB || unary.Op == token.ADD) {
		if unary.Op == token.SUB {
			sign = -1
		}
		arg = ast.Unparen(unary.X)
	}
	lit, ok := arg.(*ast.BasicLit)
	if !ok || lit.Kind != token.INT {
		return nil
	}
	replacement, ok := changed(lit)
	if !ok {
		return nil
	}
	before := sign * constant.Sign(constant.MakeFromLiteral(lit.Value, token.INT, 0))
	after := sign * constant.Sign(constant.MakeFromLiteral(replacement, token.INT, 0))
	if before == after || !distinguishZero && before >= 0 && after >= 0 {
		return lit
	}
	return nil
}
