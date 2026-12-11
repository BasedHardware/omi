package main

import (
	"go/ast"
	"go/parser"
	"go/token"
	"slices"
	"sort"
	"strconv"
	"strings"
)

// The closed list of operators; parity/mutations.json describes each one.
const (
	opNegate    = "negate-condition"
	opSwap      = "swap-comparison"
	opConstant  = "change-constant"
	opDelete    = "delete-port-call"
	opDuplicate = "duplicate-port-call"
)

// operators is the round-robin order mutants are drawn in: the two that can be must-kill
// first, so a small budget still covers them.
func operators() []string { return []string{opDelete, opDuplicate, opNegate, opSwap, opConstant} }

// The two must-kill classes. A mutant in one of them that survives fails the run whatever
// the overall kill rate is.
const (
	classFencedWrite = "deleted-fenced-write"
	classPaidCall    = "duplicated-paid-call"
)

// docstorePath is the package whose Tx carries a unit's fenced writes.
const docstorePath = "/internal/platform/docstore"

// txWrites are the methods of docstore.Tx that write.
var txWrites = map[string]bool{
	"Create": true, "Set": true, "Merge": true, "Update": true, "UpdateAtVersion": true, "Delete": true,
	"IncrementCounters": true,
}

// site is one place a file can be mutated: replace source bytes [start, end) with text.
type site struct {
	Operator string
	Line     int
	// Class is a must-kill class, or "".
	Class string
	// Detail is the original text, shortened, for the report.
	Detail     string
	start, end int
	text       string
}

// findSites lists every mutation site of one Go source file, in source order.
func findSites(name string, src []byte) ([]site, error) {
	fset := token.NewFileSet()
	file, err := parser.ParseFile(fset, name, src, parser.SkipObjectResolution)
	if err != nil {
		return nil, err
	}
	f := &finder{fset: fset, src: src, packages: map[string]bool{}, tx: map[string]bool{}, skip: map[ast.Node]bool{}}
	f.scan(file)
	ast.Inspect(file, f.visit)
	sort.SliceStable(f.sites, func(i, j int) bool { return f.sites[i].start < f.sites[j].start })
	return f.sites, nil
}

type finder struct {
	fset *token.FileSet
	src  []byte
	// packages are the names the file's imports are used under.
	packages map[string]bool
	// tx are the names of parameters of type *docstore.Tx anywhere in the file.
	tx    map[string]bool
	skip  map[ast.Node]bool
	sites []site
}

// scan collects what visit needs to know before it starts: import names, transaction
// parameters, and the literals that are never mutated (imports, struct tags, wording).
func (f *finder) scan(file *ast.File) {
	docstore := ""
	for _, spec := range file.Imports {
		f.skip[spec.Path] = true
		path, err := strconv.Unquote(spec.Path.Value)
		if err != nil {
			continue
		}
		name := path[strings.LastIndex(path, "/")+1:]
		if spec.Name != nil {
			name = spec.Name.Name
		}
		f.packages[name] = true
		if strings.HasSuffix(path, docstorePath) {
			docstore = name
		}
	}
	ast.Inspect(file, func(n ast.Node) bool {
		if field, ok := n.(*ast.Field); ok {
			if field.Tag != nil {
				f.skip[field.Tag] = true
			}
			if docstore != "" && isTx(field.Type, docstore) {
				for _, name := range field.Names {
					f.tx[name.Name] = true
				}
			}
		}
		if call, ok := n.(*ast.CallExpr); ok && wording(call) {
			for _, arg := range call.Args {
				f.skip[arg] = true
			}
		}
		return true
	})
}

// isTx reports the type *docstore.Tx, with docstore under the name this file imports it by.
func isTx(t ast.Expr, docstore string) bool {
	star, ok := t.(*ast.StarExpr)
	if !ok {
		return false
	}
	sel, ok := star.X.(*ast.SelectorExpr)
	return ok && sel.Sel.Name == "Tx" && identName(sel.X) == docstore
}

func identName(e ast.Expr) string {
	if id, ok := e.(*ast.Ident); ok {
		return id.Name
	}
	return ""
}

// wording reports a call whose string arguments are messages for a person, not behaviour:
// an error constructor, a panic, a log line. Changing one changes nothing a case observes.
func wording(call *ast.CallExpr) bool {
	if identName(call.Fun) == "panic" {
		return true
	}
	fn, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return false
	}
	pkg, name := identName(fn.X), fn.Sel.Name
	if pkg == "errors" && name == "New" || pkg == "fmt" && name == "Errorf" {
		return true
	}
	return name == "Debug" || name == "Info" || name == "Warn" || name == "Error" || name == "Log"
}

func (f *finder) offset(p token.Pos) int { return f.fset.Position(p).Offset }

func (f *finder) text(n ast.Node) string { return string(f.src[f.offset(n.Pos()):f.offset(n.End())]) }

func (f *finder) add(operator string, n ast.Node, start, end token.Pos, text, class string) {
	detail := strings.Join(strings.Fields(f.text(n)), " ")
	if len(detail) > 80 {
		detail = detail[:80] + "…"
	}
	f.sites = append(f.sites, site{
		Operator: operator, Line: f.fset.Position(n.Pos()).Line, Class: class, Detail: detail,
		start: f.offset(start), end: f.offset(end), text: text,
	})
}

func (f *finder) visit(n ast.Node) bool {
	if n == nil || f.skip[n] {
		return false
	}
	if stmt, ok := n.(*ast.IfStmt); ok {
		f.add(opNegate, stmt.Cond, stmt.Cond.Pos(), stmt.Cond.End(), "!("+f.text(stmt.Cond)+")", "")
		if call := guarded(stmt); call != nil && f.method(call) {
			f.statement(stmt, call, "")
		}
	}
	if binary, ok := n.(*ast.BinaryExpr); ok && identName(binary.X) != "nil" && identName(binary.Y) != "nil" {
		if to := swapped(binary.Op); to != "" {
			f.add(opSwap, binary, binary.OpPos, binary.OpPos+token.Pos(len(binary.Op.String())), to, "")
		}
	}
	if lit, ok := n.(*ast.BasicLit); ok {
		if text, differs := changed(lit); differs {
			f.add(opConstant, lit, lit.Pos(), lit.End(), text, "")
		}
	}
	if stmt, ok := n.(*ast.ExprStmt); ok {
		if call, isCall := stmt.X.(*ast.CallExpr); isCall && f.method(call) {
			f.statement(stmt, call, "")
		}
	}
	if stmt, ok := n.(*ast.ReturnStmt); ok && len(stmt.Results) == 1 {
		if call, isCall := stmt.Results[0].(*ast.CallExpr); isCall && f.method(call) {
			f.statement(stmt, call, f.deleteReturn(call))
		}
	}
	return true
}

// Keep write arguments used so removing the call yields a compiling mutant.
func (f *finder) deleteReturn(call *ast.CallExpr) string {
	var replacement strings.Builder
	if sel, ok := call.Fun.(*ast.SelectorExpr); ok && txWrites[sel.Sel.Name] && f.tx[identName(sel.X)] {
		for _, arg := range call.Args {
			if identName(arg) != "nil" {
				replacement.WriteString("_ = " + f.text(arg) + "\n")
			}
		}
	}
	replacement.WriteString("return nil")
	return replacement.String()
}

// swapped returns the comparison a mutant puts in place of op, or "" when op is not one.
func swapped(op token.Token) string {
	pairs := []struct {
		from token.Token
		to   string
	}{{token.EQL, "!="}, {token.NEQ, "=="}, {token.LSS, "<="}, {token.LEQ, "<"}, {token.GTR, ">="}, {token.GEQ, ">"}}
	for _, pair := range pairs {
		if pair.from == op {
			return pair.to
		}
	}
	return ""
}

// changed returns a different literal of the same kind.
func changed(lit *ast.BasicLit) (string, bool) {
	if lit.Kind == token.INT {
		if n, err := strconv.ParseInt(lit.Value, 0, 64); err == nil {
			return strconv.FormatInt(n+1, 10), true
		}
	}
	if lit.Kind == token.STRING {
		if text, err := strconv.Unquote(lit.Value); err == nil {
			if text == "" {
				return `"mutated"`, true
			}
			return `""`, true
		}
	}
	return "", false
}

// guarded returns the call of `if err := call(); cond { ... }` (or `if _, err := ...`) with
// no else branch.
func guarded(stmt *ast.IfStmt) *ast.CallExpr {
	assign, ok := stmt.Init.(*ast.AssignStmt)
	if !ok || stmt.Else != nil || len(assign.Rhs) != 1 {
		return nil
	}
	call, ok := assign.Rhs[0].(*ast.CallExpr)
	if !ok {
		return nil
	}
	return call
}

// method reports a port call: x.M(...) on a value (not an imported package) that either is
// a store transaction or is handed the request's context. That is how a unit leaves the
// process: a port, an adapter or a transaction. A call with neither (a response header, a
// route registration, a local helper) is glue, and deleting or repeating it says nothing
// about the unit's effects.
func (f *finder) method(call *ast.CallExpr) bool {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return false
	}
	name := identName(receiverRoot(sel.X))
	if name == "" || f.packages[name] {
		return false
	}
	if f.tx[name] {
		return true
	}
	return slices.ContainsFunc(call.Args, carriesContext)
}

// carriesContext reports an argument that is the caller's context: an identifier named ctx,
// or a call of a Context() method (r.Context()).
func carriesContext(arg ast.Expr) bool {
	if identName(arg) == "ctx" {
		return true
	}
	call, ok := arg.(*ast.CallExpr)
	if !ok {
		return false
	}
	sel, ok := call.Fun.(*ast.SelectorExpr)
	return ok && sel.Sel.Name == "Context" && len(call.Args) == 0
}

// receiverRoot follows a.b().c[i] down to a.
func receiverRoot(e ast.Expr) ast.Expr {
	for {
		if x, ok := e.(*ast.SelectorExpr); ok {
			e = x.X
		} else if x, ok := e.(*ast.CallExpr); ok {
			e = x.Fun
		} else if x, ok := e.(*ast.IndexExpr); ok {
			e = x.X
		} else if x, ok := e.(*ast.ParenExpr); ok {
			e = x.X
		} else {
			return e
		}
	}
}

// statement adds the delete and duplicate mutants of one statement that calls a method.
// deleted is what replaces a deleted statement: "" for most, `return nil` for a return.
func (f *finder) statement(stmt ast.Stmt, call *ast.CallExpr, deleted string) {
	deleteClass, duplicateClass := "", ""
	ast.Inspect(stmt, func(n ast.Node) bool {
		inner, ok := n.(*ast.CallExpr)
		if !ok {
			return true
		}
		if sel, ok := inner.Fun.(*ast.SelectorExpr); ok {
			if txWrites[sel.Sel.Name] && f.tx[identName(sel.X)] {
				deleteClass = classFencedWrite
			}
			if sel.Sel.Name == "Operation" {
				duplicateClass = classPaidCall
			}
		}
		return true
	})
	original := f.text(stmt)
	f.add(opDelete, stmt, stmt.Pos(), stmt.End(), deleted, deleteClass)
	again := original + "\n" + original
	if _, isReturn := stmt.(*ast.ReturnStmt); isReturn {
		again = "if err := " + f.text(call) + "; err != nil {\nreturn err\n}\n" + original
	}
	f.add(opDuplicate, stmt, stmt.Pos(), stmt.End(), again, duplicateClass)
}

// apply returns the source with one site mutated.
func apply(src []byte, s site) []byte {
	out := make([]byte, 0, len(src)+len(s.text))
	out = append(out, src[:s.start]...)
	out = append(out, s.text...)
	return append(out, src[s.end:]...)
}
