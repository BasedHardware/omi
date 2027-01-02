package main

import (
	"bytes"
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"maps"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
)

var (
	stubName = regexp.MustCompile(`^(No[A-Z]|([Dd]ark|[Dd]isabled|[Ff]ake|[Nn]oop|[Nn]op|[Ss]tub|[Uu]navailable)([A-Z]|$))`)
	// stubArguments names the constructors that build a stub when this argument is nil.
	stubArguments = map[string]int{"NewProductEvents": 0, "NewSpaces": 0, "Bind": 1}
)

// stubsIn returns "function stub" for every stub a function of a file builds.
func stubsIn(file *ast.File) map[string]bool {
	found := map[string]bool{}
	name := func(e ast.Expr) (full, last string) {
		if x, ok := e.(*ast.Ident); ok {
			return x.Name, x.Name
		}
		if x, ok := e.(*ast.SelectorExpr); ok {
			if pkg, ok := x.X.(*ast.Ident); ok {
				return pkg.Name + "." + x.Sel.Name, x.Sel.Name
			}
		}
		return "", ""
	}
	for _, decl := range file.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if !ok || fn.Body == nil {
			continue
		}
		ast.Inspect(fn.Body, func(n ast.Node) bool {
			if x, ok := n.(*ast.CompositeLit); ok {
				if full, last := name(x.Type); stubName.MatchString(last) {
					found[fn.Name.Name+" "+full] = true
				}
			}
			x, ok := n.(*ast.CallExpr)
			if !ok {
				return true
			}
			full, last := name(x.Fun)
			if last == "new" && len(x.Args) == 1 {
				if arg, typed := name(x.Args[0]); stubName.MatchString(typed) {
					found[fn.Name.Name+" "+arg] = true
				}
			}
			if i, ok := stubArguments[last]; ok && i < len(x.Args) {
				if _, arg := name(x.Args[i]); arg == "nil" {
					found[fn.Name.Name+" "+full+"(nil)"] = true
				}
			}
			return true
		})
	}
	return found
}

// A stub wired without an entry in stubWirings, or an entry whose stub is gone, fails here.
func TestStubWiringsMatchConstructors(t *testing.T) {
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	wired := map[string]bool{}
	for _, path := range files {
		if strings.HasSuffix(path, "_test.go") {
			continue
		}
		file, parseErr := parser.ParseFile(token.NewFileSet(), path, nil, 0)
		if parseErr != nil {
			t.Fatal(parseErr)
		}
		maps.Copy(wired, stubsIn(file))
	}
	listed := map[string]bool{}
	declared := map[string]map[RouteKey]bool{}
	for _, d := range registeredUnits() {
		routes := map[RouteKey]bool{}
		for _, r := range d.Declaration.Routes {
			routes[RouteKey{r.Method, r.Pattern}] = true
		}
		declared[d.Declaration.Name] = routes
	}
	for _, w := range stubWirings() {
		listed[w.constructor+" "+w.stub] = true
		if len(w.routes) == 0 {
			t.Errorf("%s %s names no route", w.unit, w.stub)
		}
		for _, key := range w.routes {
			if !declared[w.unit][key] {
				t.Errorf("unit %s has no route %s %s", w.unit, key.Method, key.Pattern)
			}
		}
	}
	if !maps.Equal(wired, listed) {
		t.Errorf("stubs wired in the source: %q\nlisted in stubWirings: %q", slices.Sorted(maps.Keys(wired)), slices.Sorted(maps.Keys(listed)))
	}
}

func TestStubsInFindsEveryForm(t *testing.T) {
	const source = `package main
func (b *batch) one() { _ = Ports{A: pkg.NoThing{}, B: &stubB{}, C: new(noopC), D: real{}, E: http.NoBody} }
func two() { off := darkProviders{}; _, _ = store.NewProductEvents(nil, m); store.NewProductEvents(send, m); use(off, Nothing{}) }`
	file, err := parser.ParseFile(token.NewFileSet(), "sample.go", source, 0)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"one noopC", "one pkg.NoThing", "one stubB", "two darkProviders", "two store.NewProductEvents(nil)"}
	if got := slices.Sorted(maps.Keys(stubsIn(file))); !slices.Equal(got, want) {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestDumpStubs(t *testing.T) {
	var out bytes.Buffer
	if err := run(t.Context(), []string{"--dump-routes", "--stubs", "--mode=all", "--allowlist=telemetry"}, &out, registeredUnits()); err != nil {
		t.Fatal(err)
	}
	var rows []rowWithStubs
	if err := json.Unmarshal(out.Bytes(), &rows); err != nil {
		t.Fatal(err)
	}
	got := map[string][]string{}
	for _, row := range rows {
		if row.Stubs == nil {
			t.Errorf("%s %s does not report its stubs", row.Method, row.Path)
		}
		if len(row.Stubs) > 0 {
			got[row.Method+" "+row.Path] = row.Stubs
		}
	}
	want := map[string][]string{
		"GET /v1/announcements/pending": {"telemetrystore.NoNotices"},
		"POST /v1/mobile/feedback":      {"telemetrystore.NewProductEvents(nil)"},
	}
	if !maps.EqualFunc(got, want, slices.Equal) {
		t.Fatalf("got %q, want %q", got, want)
	}
	if err := run(t.Context(), []string{"--stubs", "--mode=read-only", "--allowlist=telemetry"}, &out, registeredUnits()); err == nil {
		t.Fatal("--stubs accepted without --dump-routes")
	}
}
