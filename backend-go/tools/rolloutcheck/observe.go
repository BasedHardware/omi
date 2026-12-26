package main

import (
	"go/ast"
	"go/parser"
	"go/token"
	"path/filepath"
	"strconv"
	"strings"
)

type evidence struct {
	json, text, global, configured bool
	routes                         map[string]bool
	metrics                        []string
	constants                      map[string]string
}

func (ev *evidence) literal(e ast.Expr) string {
	if id, ok := e.(*ast.Ident); ok {
		return ev.constants[id.Name]
	}
	if add, ok := e.(*ast.BinaryExpr); ok && add.Op == token.ADD {
		return ev.literal(add.X) + ev.literal(add.Y)
	}

	if lit, ok := e.(*ast.BasicLit); ok {
		s, err := strconv.Unquote(lit.Value)
		if err != nil {
			return ""
		}
		return s
	}
	return ""
}

func (ev *evidence) metric(opts *ast.CompositeLit) {
	sel, ok := opts.Type.(*ast.SelectorExpr)
	if !ok {
		return
	}
	switch sel.Sel.Name {
	case "CounterOpts", "GaugeOpts", "HistogramOpts", "SummaryOpts", "UntypedOpts", "Opts":
	default:
		return
	}
	var name, namespace string
	for _, element := range opts.Elts {
		pair, ok := element.(*ast.KeyValueExpr)
		if !ok {
			continue
		}
		key, ok := pair.Key.(*ast.Ident)
		if !ok {
			continue
		}
		switch key.Name {
		case "Name":
			name = ev.literal(pair.Value)
		case "Namespace":
			namespace = ev.literal(pair.Value)
		}
	}
	if namespace != "" {
		name = namespace + "_" + name
	}
	ev.metrics = append(ev.metrics, name)
}

func (ev *evidence) call(call *ast.CallExpr, command bool) {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return
	}
	receiver, isIdent := sel.X.(*ast.Ident)
	if command && isIdent && receiver.Name == "slog" {
		switch sel.Sel.Name {
		case "NewJSONHandler":
			ev.json = true
		case "NewTextHandler":
			ev.text = true
		case "SetDefault":
			ev.configured = true
		case "Default", "Error", "Warn", "Info", "Debug", "Log":
			ev.global = true
		}
	}
	if len(call.Args) == 0 {
		return
	}
	arg := ev.literal(call.Args[0])
	switch sel.Sel.Name {
	case "Handle", "HandleFunc", "GET", "Get":
		if len(call.Args) >= 2 {
			ev.routes[strings.TrimPrefix(arg, "GET ")] = true
		}
	case "NewDesc":
		ev.metrics = append(ev.metrics, arg)
	}
}

func (ev *evidence) scan(f *ast.File, command bool) {
	ev.constants = map[string]string{}
	for _, decl := range f.Decls {
		if group, ok := decl.(*ast.GenDecl); ok && group.Tok == token.CONST {
			for _, spec := range group.Specs {
				if v, ok := spec.(*ast.ValueSpec); ok && len(v.Values) == len(v.Names) {
					for i, id := range v.Names {
						ev.constants[id.Name] = ev.literal(v.Values[i])
					}
				}
			}
		}
	}
	for n := range ast.Preorder(f) {
		if call, ok := n.(*ast.CallExpr); ok {
			ev.call(call, command)
		}
		if opts, ok := n.(*ast.CompositeLit); ok {
			ev.metric(opts)
		}
	}
}

func (ev *evidence) assess(r *row, p policy) {
	if !ev.json || ev.text || ev.global && !ev.configured {
		r.Logs.warn("text/default slog or missing JSON handler")
	}
	if !p.job {
		if !ev.routes["/livez"] && !ev.routes["/healthz"] {
			r.Probes.warn("missing /livez or liveness /healthz")
		}
		if !ev.routes["/readyz"] {
			r.Probes.warn("missing /readyz")
		}
		if len(ev.metrics) == 0 {
			r.Metrics.warn("no Prometheus definitions found")
		}
	}
	for _, name := range ev.metrics {
		if name == "" {
			r.Metrics.warn("dynamic metric name")
			continue
		}
		if !strings.HasPrefix(name, "omi_") && (p.inherited == "" || !strings.HasPrefix(name, p.inherited)) {
			r.Metrics.fail("missing omi_ prefix: " + name)
		}
	}
}

func observe(r *row, packages []pkg, p policy) {
	ev := evidence{routes: map[string]bool{}}
	for _, dep := range packages {
		if dep.Module == nil || !dep.Module.Main {
			continue
		}
		command := strings.HasSuffix(dep.ImportPath, "/cmd/"+r.Binary)
		for _, name := range dep.GoFiles {
			f, err := parser.ParseFile(token.NewFileSet(), filepath.Join(dep.Dir, name), nil, parser.SkipObjectResolution)
			if err != nil {
				r.Build.fail(err.Error())
				continue
			}
			ev.scan(f, command)
		}
	}
	ev.assess(r, p)
}
