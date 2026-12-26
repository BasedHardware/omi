package main

import (
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"slices"
)

// capabilityPaths names the packages whose capability types the escape rules follow: the
// queue's Guarded, Admitting and Scope, and the HTTP shell's Call. Both prove that a call is
// running inside something that ends (a guard, a tenant scope, one request), so neither may
// outlive it.
type capabilityPaths struct{ queue, apix string }

func (p capabilityPaths) names(named *types.Named) bool {
	pkg := named.Obj().Pkg()
	if pkg == nil {
		return false
	}
	switch pkg.Path() {
	case p.queue:
		return slices.Contains(capabilities, named.Obj().Name())
	case p.apix:
		return named.Obj().Name() == callToken
	}
	return false
}

func typedCapability(t types.Type, paths capabilityPaths) bool {
	seen := make(map[types.Type]bool)
	for t != nil {
		t = types.Unalias(t)
		if named, ok := t.(*types.Named); ok && paths.names(named) {
			return true
		}
		ptr, ok := t.Underlying().(*types.Pointer)
		if !ok || seen[t] { // A named pointer type can refer back to itself.
			return false
		}
		seen[t] = true
		t = ptr.Elem()
	}
	return false
}

// A literal can use capabilities declared inside it. A reference to an outer
// variable is a capture. Only immediate calls and queue.Scope.Subject's
// synchronous callback have a lifetime we can establish from the call site.
func capabilityEscapes(file *ast.File, fset *token.FileSet, info *types.Info, paths capabilityPaths) []string {
	var problems []string
	report := func(n ast.Node) {
		problems = append(problems, fmt.Sprintf("%s: capability may outlive its guard", fset.Position(n.Pos())))
	}
	ast.PreorderStack(file, nil, func(n ast.Node, stack []ast.Node) bool {
		if node, ok := n.(*ast.GoStmt); ok {
			if asyncCapability(node.Call, info, paths) {
				report(node)
			}
		}
		if sel, ok := n.(*ast.SelectorExpr); ok && boundCapabilityMethod(sel, info, paths) {
			call, _ := enclosingCall(stack)
			if call == nil || ast.Unparen(call.Fun) != sel {
				report(sel)
			}
		}
		if node, ok := n.(*ast.FuncLit); ok {
			if synchronousLiteral(node, stack, info, paths) {
				return true
			}
			for child := range ast.Preorder(node.Body) {
				id, ok := child.(*ast.Ident)
				if !ok {
					continue
				}
				v, ok := info.Uses[id].(*types.Var)
				if ok && !v.IsField() && (v.Pos() < node.Pos() || v.Pos() > node.End()) && typedCapability(v.Type(), paths) {
					report(node)
					break
				}
			}
		}
		return true
	})
	return problems
}

// Arguments to a go call are evaluated synchronously. Passing g.Tenant()
// passes a string; passing g or its bound method hands the goroutine the guard.
func asyncCapability(call *ast.CallExpr, info *types.Info, paths capabilityPaths) bool {
	for _, arg := range call.Args {
		if transfersCapability(arg, info, paths) {
			return true
		}
	}
	sel, ok := ast.Unparen(call.Fun).(*ast.SelectorExpr)
	return ok && boundCapabilityMethod(sel, info, paths)
}

func transfersCapability(expr ast.Expr, info *types.Info, paths capabilityPaths) bool {
	if typedCapability(info.TypeOf(expr), paths) {
		return true
	}
	expr = ast.Unparen(expr)
	if conversion, ok := expr.(*ast.CallExpr); ok && info.Types[conversion.Fun].IsType() && len(conversion.Args) == 1 {
		return transfersCapability(conversion.Args[0], info, paths)
	}
	return false
}

// A bound method keeps the receiver even after assignment erases its type from
// the call site. Check at the selection, before a function value can travel.
func boundCapabilityMethod(sel *ast.SelectorExpr, info *types.Info, paths capabilityPaths) bool {
	_, method := info.Uses[sel.Sel].(*types.Func)
	return method && !info.Types[sel.X].IsType() && typedCapability(info.TypeOf(sel.X), paths)
}

// enclosingCall ignores parentheses and reports whether go starts the call.
func enclosingCall(stack []ast.Node) (*ast.CallExpr, bool) {
	i := len(stack) - 1
	for i >= 0 {
		if _, parens := stack[i].(*ast.ParenExpr); !parens {
			break
		}
		i--
	}
	if i < 1 {
		return nil, false
	}
	call, ok := stack[i].(*ast.CallExpr)
	if !ok {
		return nil, false
	}
	_, async := stack[i-1].(*ast.GoStmt)
	return call, async
}

func synchronousLiteral(lit *ast.FuncLit, stack []ast.Node, info *types.Info, paths capabilityPaths) bool {
	call, async := enclosingCall(stack)
	if call == nil || async {
		return false
	}
	if ast.Unparen(call.Fun) == lit {
		return true
	}
	sel, ok := ast.Unparen(call.Fun).(*ast.SelectorExpr)
	if !ok {
		return false
	}
	method, ok := info.Uses[sel.Sel].(*types.Func)
	return ok && method.FullName() == "(*"+paths.queue+".Scope).Subject"
}
