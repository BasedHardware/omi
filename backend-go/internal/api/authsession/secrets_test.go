package authsession

import (
	"go/ast"
	"go/parser"
	"go/token"
	"testing"
)

// TestSecretComparisonsUseConstantTime reads flow.go and checks the two functions that
// compare a caller's value with a stored one. A timing difference is not observable by a
// behaviour test, so this holds the property in the source: each comparison in them is
// subtle.ConstantTimeCompare(...) against the literal 1, and nothing else.
func TestSecretComparisonsUseConstantTime(t *testing.T) {
	t.Parallel()
	file, err := parser.ParseFile(token.NewFileSet(), "flow.go", nil, 0)
	if err != nil {
		t.Fatal(err)
	}
	checked := map[string]int{"Redeem": 0, "verifierMatches": 0}
	for _, decl := range file.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if !ok {
			continue
		}
		if _, watched := checked[fn.Name.Name]; !watched {
			continue
		}
		ast.Inspect(fn.Body, func(n ast.Node) bool {
			cmp, ok := n.(*ast.BinaryExpr)
			if !ok || (cmp.Op != token.EQL && cmp.Op != token.NEQ) {
				return true
			}
			if isNil(cmp.X) || isNil(cmp.Y) {
				return true // refusal != nil
			}
			if !constantTimeCall(cmp.X) || !isOne(cmp.Y) {
				t.Errorf("%s compares with %s outside subtle.ConstantTimeCompare(...) %s 1", fn.Name.Name, cmp.Op, cmp.Op)
				return true
			}
			checked[fn.Name.Name]++
			return true
		})
	}
	if checked["Redeem"] != 1 || checked["verifierMatches"] != 1 {
		t.Fatalf("constant-time comparisons found: %v, want one in each", checked)
	}
}

func isNil(e ast.Expr) bool {
	id, ok := e.(*ast.Ident)
	return ok && id.Name == "nil"
}

func isOne(e ast.Expr) bool {
	lit, ok := e.(*ast.BasicLit)
	return ok && lit.Kind == token.INT && lit.Value == "1"
}

func constantTimeCall(e ast.Expr) bool {
	call, ok := e.(*ast.CallExpr)
	if !ok {
		return false
	}
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return false
	}
	pkg, ok := sel.X.(*ast.Ident)
	return ok && pkg.Name == "subtle" && sel.Sel.Name == "ConstantTimeCompare"
}
