package main

import (
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// unfencedRead suffixes every docstore read with no deletion fence of its own. Their
// contract: every route whose unit reaches one declares apix.GateEnforced.
const unfencedRead = "Unfenced"

// Discovery is mechanical: adapter packages that call the read, the batch constructors that
// reference them (transitively through other batch methods), and the registry entries that
// name those constructors. Every route of such a unit must carry the shell's deletion gate.
func TestUnfencedReadsSitBehindTheDeletionGate(t *testing.T) {
	adapters := unfencedAdapters(t)
	if !adapters[modulePath(t)+"/internal/adapters/taskintegrationsstore"] {
		t.Fatalf("discovery missed a known caller: %v", adapters)
	}
	ctors := constructorsUsing(t, adapters)
	reg := registeredUnits()
	entries := registryEntries(t)
	if len(entries) != len(reg) {
		t.Fatalf("registeredUnits literal has %d entries, registry %d: keep it one literal", len(entries), len(reg))
	}
	for i, names := range entries {
		for _, name := range names {
			if ctors[name] {
				for _, problem := range ungated(reg[i]) {
					t.Errorf("(*batch).%s reaches an unfenced read: %s", name, problem)
				}
			}
		}
	}
}

func TestUngatedFlagsARouteWithoutTheDeletionGate(t *testing.T) {
	gated := apix.Policy{Deletion: apix.GateEnforced}
	open := apix.Policy{Deletion: apix.GateNone}
	d := UnitDescriptor{Declaration: apix.Unit{Name: "u", Routes: []apix.Route{
		{Method: "GET", Pattern: "/a", Policy: gated}, {Method: "GET", Pattern: "/b", Policy: open}}}}
	if got := ungated(d); len(got) != 1 || !strings.Contains(got[0], "GET /b") {
		t.Fatalf("got %v", got)
	}
}

func ungated(d UnitDescriptor) []string {
	var problems []string
	for _, unit := range []*UnitDescriptor{&d, d.Reads} {
		if unit == nil {
			continue
		}
		for _, r := range unit.Declaration.Routes {
			if r.Policy.Deletion != apix.GateEnforced {
				problems = append(problems, unit.Declaration.Name+" "+r.Method+" "+r.Pattern+" does not declare apix.GateEnforced")
			}
		}
	}
	return problems
}

func modulePath(t *testing.T) string {
	t.Helper()
	b, err := os.ReadFile("../../go.mod")
	if err != nil {
		t.Fatal(err)
	}
	first, _, _ := strings.Cut(string(b), "\n")
	return strings.TrimSpace(strings.TrimPrefix(first, "module"))
}

func parseDir(t *testing.T, dir string) []*ast.File {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dir, "*.go"))
	if err != nil {
		t.Fatal(err)
	}
	var files []*ast.File
	for _, name := range matches {
		if strings.HasSuffix(name, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(token.NewFileSet(), name, nil, parser.SkipObjectResolution)
		if err != nil {
			t.Fatal(err)
		}
		files = append(files, f)
	}
	return files
}

func unfencedAdapters(t *testing.T) map[string]bool {
	t.Helper()
	module, found := modulePath(t), map[string]bool{}
	root := "../../internal/adapters"
	err := filepath.WalkDir(root, func(dir string, e fs.DirEntry, err error) error {
		if err != nil || !e.IsDir() {
			return err
		}
		for _, f := range parseDir(t, dir) {
			ast.Inspect(f, func(n ast.Node) bool {
				if s, ok := n.(*ast.SelectorExpr); ok && strings.HasSuffix(s.Sel.Name, unfencedRead) {
					rel, relErr := filepath.Rel("../..", dir)
					if relErr != nil {
						t.Fatal(relErr)
					}
					found[module+"/"+filepath.ToSlash(rel)] = true
				}
				return true
			})
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return found
}

// constructorsUsing names the batch methods that reference an adapter package, directly or
// through another batch method.
func constructorsUsing(t *testing.T, adapters map[string]bool) map[string]bool {
	t.Helper()
	uses, calls := map[string]bool{}, map[string][]string{}
	for _, f := range parseDir(t, ".") {
		local := map[string]bool{}
		for _, spec := range f.Imports {
			p, err := strconv.Unquote(spec.Path.Value)
			if err != nil {
				t.Fatal(err)
			}
			name := path.Base(p)
			if spec.Name != nil {
				name = spec.Name.Name
			}
			if adapters[p] {
				local[name] = true
			}
		}
		for _, decl := range f.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok || fn.Recv == nil || fn.Body == nil || !isBatch(fn.Recv.List[0].Type) {
				continue
			}
			recv := ""
			if names := fn.Recv.List[0].Names; len(names) > 0 {
				recv = names[0].Name
			}
			ast.Inspect(fn.Body, func(n ast.Node) bool {
				if s, ok := n.(*ast.SelectorExpr); ok {
					if id, ok := s.X.(*ast.Ident); ok {
						if local[id.Name] {
							uses[fn.Name.Name] = true
						}
						if recv != "" && id.Name == recv {
							calls[fn.Name.Name] = append(calls[fn.Name.Name], s.Sel.Name)
						}
					}
				}
				return true
			})
		}
	}
	for changed := true; changed; {
		changed = false
		for name, callees := range calls {
			for _, callee := range callees {
				if uses[callee] && !uses[name] {
					uses[name], changed = true, true
				}
			}
		}
	}
	return uses
}

func isBatch(e ast.Expr) bool {
	if star, ok := e.(*ast.StarExpr); ok {
		e = star.X
	}
	id, ok := e.(*ast.Ident)
	return ok && id.Name == "batch"
}

// registryEntries lists, per element of registeredUnits' returned literal, the batch
// method expressions ((*batch).name) it names.
func registryEntries(t *testing.T) [][]string {
	t.Helper()
	for _, f := range parseDir(t, ".") {
		for _, decl := range f.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok || fn.Name.Name != "registeredUnits" || fn.Recv != nil {
				continue
			}
			for _, stmt := range fn.Body.List {
				ret, ok := stmt.(*ast.ReturnStmt)
				if !ok || len(ret.Results) != 1 {
					continue
				}
				lit, ok := ret.Results[0].(*ast.CompositeLit)
				if !ok {
					t.Fatal("registeredUnits must return one composite literal")
				}
				entries := make([][]string, len(lit.Elts))
				for i, elt := range lit.Elts {
					ast.Inspect(elt, func(n ast.Node) bool {
						if s, ok := n.(*ast.SelectorExpr); ok {
							if p, ok := s.X.(*ast.ParenExpr); ok && isBatch(p.X) {
								entries[i] = append(entries[i], s.Sel.Name)
							}
						}
						return true
					})
				}
				return entries
			}
		}
	}
	t.Fatal("registeredUnits not found")
	return nil
}
