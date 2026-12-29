package conversationviews

import (
	"errors"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
)

const (
	refusedName  = "omi_apid_conversation_read_refused_total"
	deferredName = "omi_apid_conversation_read_deferred_total"
)

// counterName is the counter a route's reason goes to; a reason routeReasons does not list
// fails the test.
func counterName(t *testing.T, route, reason string) string {
	t.Helper()
	if !slices.Contains(routeReasons()[route], reason) {
		t.Fatalf("reason %q is not in routeReasons[%q]", reason, route)
	}
	if deferredReason(route, reason) {
		return deferredName
	}
	return refusedName
}

// series is every route/reason value of the three refusal counters, keyed name/route/reason.
func series(t *testing.T, reg *prometheus.Registry) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, family := range families {
		switch family.GetName() {
		case refusedName, deferredName:
		default:
			continue
		}
		for _, m := range family.GetMetric() {
			out[family.GetName()+"/"+label(m, "route")+"/"+label(m, "reason")] = m.GetCounter().GetValue()
		}
	}
	return out
}

func label(m *dto.Metric, name string) string {
	for _, pair := range m.GetLabel() {
		if pair.GetName() == name {
			return pair.GetValue()
		}
	}
	return ""
}

// A fresh process exports every route/reason series at zero, each in its own counter only,
// so a gate reading refused_total tells zero from not exported.
func TestReadMetricsExportEverySeries(t *testing.T) {
	t.Parallel()
	reg := prometheus.NewRegistry()
	if _, err := NewReadMetrics(reg); err != nil {
		t.Fatal(err)
	}
	got := series(t, reg)
	want := 0
	for route, reasons := range routeReasons() {
		for _, reason := range reasons {
			want++
			key := counterName(t, route, reason) + "/" + route + "/" + reason
			if value, ok := got[key]; !ok || value != 0 {
				t.Errorf("%s: exported %v, value %v", key, ok, value)
			}
		}
	}
	if len(got) != want {
		t.Errorf("%d series exported, want %d: %v", len(got), want, got)
	}
	for _, name := range []string{refusedName, deferredName} {
		found := false
		for key := range got {
			found = found || strings.HasPrefix(key, name+"/")
		}
		if !found {
			t.Errorf("%s not exported", name)
		}
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() != "omi_apid_conversation_detail_fallback_total" {
			continue
		}
		for _, m := range family.GetMetric() {
			if m.GetCounter().GetValue() != 0 || !slices.Contains(forwardedReasons(), label(m, "reason")) {
				t.Errorf("handoff series %v", m)
			}
		}
		if n := len(family.GetMetric()); n != len(forwardedReasons()) {
			t.Errorf("%d handoff series exported", n)
		}
		return
	}
	t.Error("no handoff series exported")
}

// Each reason increments exactly one series of exactly one counter: only the shapes a route
// rule excludes reach deferred_total; every other reason holds the stage through refused_total.
func TestReadMetricsOneCounterPerReason(t *testing.T) {
	t.Parallel()
	for route, reasons := range routeReasons() {
		for _, reason := range reasons {
			reg := prometheus.NewRegistry()
			m, err := NewReadMetrics(reg)
			if err != nil {
				t.Fatal(err)
			}
			m.refused(route, refusal{reason, conversations.ErrRefused})
			key := counterName(t, route, reason) + "/" + route + "/" + reason
			for k, value := range series(t, reg) {
				if want := map[bool]float64{true: 1, false: 0}[k == key]; value != want {
					t.Errorf("%s %s: %s = %v, want %v", route, reason, k, value, want)
				}
			}
		}
	}
}

// Every refusal the package builds (refuse, raise, refusal{...}) names a reason routeReasons
// lists, so its series is exported at zero; a deferred reason is only ever ErrUnsupported.
func TestRefusalSitesListed(t *testing.T) {
	t.Parallel()
	fset := token.NewFileSet()
	entries, err := os.ReadDir(".")
	if err != nil {
		t.Fatal(err)
	}
	consts := map[string]string{"conversations.ReasonQueryInvalid": conversations.ReasonQueryInvalid, "conversations.ReasonDateOffset": conversations.ReasonDateOffset}
	var files []*ast.File
	for _, e := range entries {
		if !strings.HasSuffix(e.Name(), ".go") || strings.HasSuffix(e.Name(), "_test.go") {
			continue
		}
		f, err := parser.ParseFile(fset, e.Name(), nil, 0)
		if err != nil {
			t.Fatal(err)
		}
		files = append(files, f)
		for _, decl := range f.Decls {
			if gen, ok := decl.(*ast.GenDecl); ok && gen.Tok == token.CONST {
				for _, spec := range gen.Specs {
					v, ok := spec.(*ast.ValueSpec)
					for i := 0; ok && i < len(v.Names) && i < len(v.Values); i++ {
						if lit, isLit := v.Values[i].(*ast.BasicLit); isLit && lit.Kind == token.STRING {
							value, err := strconv.Unquote(lit.Value)
							if err != nil {
								t.Fatal(err)
							}
							consts[v.Names[i].Name] = value
						}
					}
				}
			}
		}
	}
	listed := func(reason string, kind error) bool {
		found := false
		for route, reasons := range routeReasons() {
			found = found || slices.Contains(reasons, reason)
			if deferredReason(route, reason) && !errors.Is(kind, conversations.ErrUnsupported) {
				return false
			}
		}
		return found
	}
	sites := 0
	check := func(pos token.Pos, reasonExpr ast.Expr, kind error) {
		sites++
		name := exprName(reasonExpr)
		if name == "reason" { // refuse, raise and ListRefusal's reasons, checked below
			return
		}
		reason, ok := consts[name]
		if !ok {
			t.Errorf("%s: refusal reason %s is not a string constant", fset.Position(pos), name)
			return
		}
		if !listed(reason, kind) {
			t.Errorf("%s: %s (%s) not listed in routeReasons as %v", fset.Position(pos), name, reason, kind)
		}
	}
	kinds := map[string]error{
		"conversations.TranscriptUnavailableError": conversations.TranscriptUnavailableError{},
		"conversations.ErrPendingAudio":            conversations.ErrPendingAudio,
		"conversations.ErrUnsupported":             conversations.ErrUnsupported,
		"conversations.ErrRefused":                 conversations.ErrRefused,
		"conversations.ErrPythonRaises":            conversations.ErrPythonRaises,
	}
	for _, f := range files {
		ast.Inspect(f, func(n ast.Node) bool {
			if call, ok := n.(*ast.CallExpr); ok {
				if id, isIdent := call.Fun.(*ast.Ident); isIdent && len(call.Args) == 1 && id.Name == "refuse" {
					check(call.Pos(), call.Args[0], conversations.ErrRefused)
				} else if isIdent && len(call.Args) == 1 && id.Name == "raise" {
					check(call.Pos(), call.Args[0], conversations.ErrPythonRaises)
				}
			}
			if lit, ok := n.(*ast.CompositeLit); ok {
				if id, isIdent := lit.Type.(*ast.Ident); isIdent && id.Name == "refusal" && len(lit.Elts) == 2 {
					kind, known := kinds[exprName(lit.Elts[1])]
					if !known {
						t.Errorf("%s: refusal with kind %s", fset.Position(lit.Pos()), exprName(lit.Elts[1]))
						return true
					}
					check(lit.Pos(), lit.Elts[0], kind)
				}
			}
			return true
		})
	}
	for _, reason := range []string{conversations.ReasonQueryInvalid, conversations.ReasonDateOffset, conversations.ReasonCursorPartial, conversations.ReasonCompactRows} {
		if !listed(reason, conversations.ErrUnsupported) {
			t.Errorf("ListRefusal's %s not listed in routeReasons", reason)
		}
	}
	if sites < 20 {
		t.Errorf("found %d refusal sites; the scan is not seeing the package", sites)
	}
}

func exprName(e ast.Expr) string {
	if lit, ok := e.(*ast.CompositeLit); ok {
		return exprName(lit.Type)
	}
	if id, ok := e.(*ast.Ident); ok {
		return id.Name
	}
	if sel, ok := e.(*ast.SelectorExpr); ok {
		return exprName(sel.X) + "." + sel.Sel.Name
	}
	return ""
}
