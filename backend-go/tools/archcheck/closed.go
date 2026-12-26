package main

import (
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"slices"
)

// Listers are deliberately plain slices of constants. Compare constant
// objects, including unexported ones and declarations in other package files.
func closedLists(file *ast.File, pkg *types.Package, info *types.Info) []string {
	var problems []string
	for _, decl := range file.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if !ok || fn.Recv != nil || fn.Name.Name != "States" && fn.Name.Name != "Terminals" {
			continue
		}
		name := fn.Name.Name[:len(fn.Name.Name)-1]
		set := pkg.Scope().Lookup(name)
		var want, got []string
		for _, id := range pkg.Scope().Names() {
			c, ok := pkg.Scope().Lookup(id).(*types.Const)
			if ok && set != nil && types.Identical(c.Type(), set.Type()) {
				want = append(want, id)
			}
		}
		lit := returnedSlice(fn)
		if lit != nil {
			for _, item := range lit.Elts {
				id, ok := item.(*ast.Ident)
				if !ok || info.Uses[id] != pkg.Scope().Lookup(id.Name) {
					got = append(got, "<expression>")
				} else {
					got = append(got, id.Name)
				}
			}
		}
		slices.Sort(got)
		if lit == nil || !slices.Equal(got, want) {
			problems = append(problems, fmt.Sprintf("%s must list every %s constant once: got %v, want %v", fn.Name, name, got, want))
		}
	}
	return problems
}

func returnedSlice(fn *ast.FuncDecl) *ast.CompositeLit {
	if fn.Body == nil || len(fn.Body.List) != 1 {
		return nil
	}
	ret, ok := fn.Body.List[0].(*ast.ReturnStmt)
	if !ok || len(ret.Results) != 1 {
		return nil
	}
	lit, ok := ret.Results[0].(*ast.CompositeLit)
	if !ok {
		return nil
	}
	return lit
}

// reasonLister is the function every API package that declares response reasons must have.
// The shell refuses to mount a unit that emits a reason its Unit.Reasons does not list, and a
// unit fills Unit.Reasons from this function, so a constant left out of it would be refused
// at start-up at best and counted as unknown at worst.
const reasonLister = "Reasons"

// reasonLists checks an API package: if it declares constants of type apix.Reason it must
// declare func Reasons() []apix.Reason, and that function must return one slice literal
// naming every such constant exactly once. Like States and Terminals, the list is compared
// as constant objects, so unexported constants and other files of the package count.
func reasonLists(files []*ast.File, fset *token.FileSet, pkg *types.Package, info *types.Info, apixPath string) []string {
	var want []string
	for _, id := range pkg.Scope().Names() {
		if c, ok := pkg.Scope().Lookup(id).(*types.Const); ok && isReason(c.Type(), apixPath) {
			want = append(want, id)
		}
	}
	var lister *ast.FuncDecl
	for _, file := range files {
		for _, decl := range file.Decls {
			if fn, ok := decl.(*ast.FuncDecl); ok && fn.Recv == nil && fn.Name.Name == reasonLister {
				lister = fn
			}
		}
	}
	if lister == nil {
		if len(want) == 0 {
			return nil
		}
		return []string{fmt.Sprintf("%s: declares apix.Reason constants %v but no func %s() []apix.Reason: "+
			"the shell mounts only the reasons that function lists", pkg.Path(), want, reasonLister)}
	}
	at := fset.Position(lister.Pos())
	sig, ok := pkg.Scope().Lookup(reasonLister).Type().(*types.Signature)
	if !ok || sig.Params().Len() != 0 || sig.Results().Len() != 1 || !isReasonSlice(sig.Results().At(0).Type(), apixPath) {
		return []string{fmt.Sprintf("%s: %s must be func %s() []apix.Reason", at, reasonLister, reasonLister)}
	}
	var got []string
	lit := returnedSlice(lister)
	if lit != nil {
		for _, item := range lit.Elts {
			id, isIdent := item.(*ast.Ident)
			if !isIdent || info.Uses[id] != pkg.Scope().Lookup(id.Name) {
				got = append(got, "<expression>")
			} else {
				got = append(got, id.Name)
			}
		}
	}
	slices.Sort(got)
	if lit == nil || !slices.Equal(got, want) {
		return []string{fmt.Sprintf("%s: %s must return one slice literal naming every apix.Reason constant of the package once: got %v, want %v",
			at, reasonLister, got, want)}
	}
	return nil
}

func isReason(t types.Type, apixPath string) bool {
	named, ok := types.Unalias(t).(*types.Named)
	return ok && named.Obj().Pkg() != nil && named.Obj().Pkg().Path() == apixPath && named.Obj().Name() == "Reason"
}

func isReasonSlice(t types.Type, apixPath string) bool {
	slice, ok := types.Unalias(t).(*types.Slice)
	return ok && isReason(slice.Elem(), apixPath)
}
