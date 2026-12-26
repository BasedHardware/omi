package main

import (
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"slices"
	"strings"
)

// apiDir holds the HTTP units: internal/api/<unit>.
const apiDir = "api"

// apixPackage is the one HTTP shell every unit mounts on. It is the only platform package,
// besides clock and crypt, that an API unit may import.
const apixPackage = "internal/platform/apix"

// apiUnit returns an API package's unit root, internal/api/<unit>.
func apiUnit(dir string) string {
	parts := strings.Split(dir, "/")
	if len(parts) < 3 || parts[0] != "internal" || parts[1] != apiDir {
		return ""
	}
	return strings.Join(parts[:3], "/")
}

// apiJobApart is why an API unit and a job or stream family never import each other.
const apiJobApart = "an API unit and a job or stream family do not import each other: a request never does " +
	"work that outlives it, so a request that must start durable work calls a port and the adapter enqueues"

// apiExternal is the family rule for imports from outside the module, applied to an API unit.
// The banned standard library is the family's; net covers net/http, so a handler never sees
// an http.Request or an http.ResponseWriter.
func apiExternal(test, stdlib bool, imported string) string {
	if test {
		return ""
	}
	if !stdlib {
		return "an API unit reaches the outside world through a port the binary fills in, never a client library"
	}
	for _, banned := range familyBanned {
		if imported == banned || strings.HasPrefix(imported, banned+"/") {
			return "an API unit does no I/O itself and never sees net/http: the shell in apix decodes, the " +
				"unit decides, an adapter acts; declare a port"
		}
	}
	return ""
}

// apiImport is familyImport for an API unit, whose subtree is internal/api/<unit>. It may
// import the shell, clock and crypt. It may not import the queue: a request holds no job, and
// work that must outlive the request is admitted by an adapter behind a port.
func apiImport(dir, target string, to role) string {
	unit := apiUnit(dir)
	switch {
	case target == unit || strings.HasPrefix(target, unit+"/"):
		return ""
	case target == apixPackage:
		return ""
	case slices.Contains(familyPlatform, target):
		return ""
	case to == roleAPI:
		return "API units do not import each other: one unit, one directory; a unit that needs another's " +
			"documents declares its own port and the binary passes the adapter in"
	case to == roleQueue:
		return "an API unit holds no queue job; a request that must start durable work calls a port and the adapter enqueues"
	case to == roleFamily, to == roleStream:
		return apiJobApart
	case to == rolePlatform:
		return "an API unit uses only apix, clock and crypt from platform; anything that does I/O comes through a port"
	default:
		return "an API unit declares the ports it needs and the binary passes the adapter in"
	}
}

// callToken is the shell's capability of one authenticated request, apix.Call. Only apix
// mints it, after authentication and admission, and apix/apitest mints it for tests.
const callToken = "Call"

const apiNeed = "takes a context but no apix.Call: a call that can leave the process from a request must be " +
	"handed the request's capability, so it is scoped to one authenticated request and ends with it"

// apiPorts applies the port rule to an API unit: a port that takes a context takes an
// apix.Call as a parameter of its own. A Call inside a callback's signature does not count,
// because nothing then hands this port the request it runs for.
func apiPorts(module string, s source) []string {
	alias := importAlias(s, module+"/"+apixPackage)
	return portMethods(s, apiNeed, func(params *ast.FieldList) bool {
		for _, field := range params.List {
			if isCall(field.Type, alias) {
				return true
			}
		}
		return false
	})
}

// isCall reports whether a type expression is exactly alias.Call.
func isCall(t ast.Expr, alias string) bool {
	sel, ok := ast.Unparen(t).(*ast.SelectorExpr)
	if !ok || alias == "" {
		return false
	}
	pkg, isIdent := sel.X.(*ast.Ident)
	return isIdent && pkg.Name == alias && sel.Sel.Name == callToken
}

// holdsCall reports whether a value of the type contains a Call: the token itself or any
// pointer, slice, array, map, channel or generic instantiation of it. A function or interface
// type that takes a Call holds none, so its signature is not searched.
func holdsCall(t ast.Expr, alias string) bool {
	found := false
	ast.Inspect(t, func(n ast.Node) bool {
		if _, isFunc := n.(*ast.FuncType); isFunc {
			return false
		}
		if _, isInterface := n.(*ast.InterfaceType); isInterface {
			return false
		}
		if sel, isSelector := n.(*ast.SelectorExpr); isSelector {
			found = found || isCall(sel, alias)
			return false
		}
		return !found
	})
	return found
}

// callMisuse reports, outside the shell and outside tests, a Call kept in a struct or minted
// with a test constructor. A kept Call outlives the request it proves, so a write made with
// it later would pass a fence check for a request that has ended. The typed escape rules
// (escape.go) cover goroutines and closures.
func callMisuse(module string, s source) []string {
	if s.dir == apixPackage || strings.HasPrefix(s.dir, apixPackage+"/") {
		return nil
	}
	var problems []string
	kit := module + "/" + apixPackage + "/apitest"
	for _, spec := range s.file.Imports {
		if strings.Trim(spec.Path.Value, `"`) == kit && roleOf(s.dir) != roleRoot {
			problems = append(problems, s.at(spec.Pos(),
				"apitest mints an apix.Call for tests: outside a test, only a binary that is itself a test kit may import it"))
		}
	}
	alias := importAlias(s, module+"/"+apixPackage)
	if alias == "" || alias == "_" {
		return problems
	}
	if alias == "." {
		return append(problems, s.at(s.file.Pos(), "import apix under its own name, so uses of its Call can be checked"))
	}
	ast.Inspect(s.file, func(n ast.Node) bool {
		if st, ok := n.(*ast.StructType); ok {
			for _, field := range st.Fields.List {
				if holdsCall(field.Type, alias) {
					problems = append(problems, s.at(field.Pos(),
						"%s.Call must not be stored in a struct: it is valid only until its request ends", alias))
				}
			}
		}
		if sel, ok := n.(*ast.SelectorExpr); ok {
			pkg, isIdent := sel.X.(*ast.Ident)
			if isIdent && pkg.Name == alias && strings.HasSuffix(sel.Sel.Name, "ForTest") {
				problems = append(problems, s.at(sel.Pos(),
					"%s.%s is for tests: production code gets a Call only from the shell", alias, sel.Sel.Name))
			}
		}
		return true
	})
	return problems
}

// The shell implements registration and its test kit wires a server for tests.
func ownsHTTP(dir string) bool {
	return apiUnit(dir) != "" || roleOf(dir) == roleRoot || dir == apixPackage || dir == apixPackage+"/apitest"
}

// httpOwnership follows compiler identities, including aliases declared in
// another package, inferred variables and bound registration methods.
func httpOwnership(file *ast.File, fset *token.FileSet, info *types.Info, apix string) []string {
	var problems []string
	seen := map[int]bool{}
	ast.Inspect(file, func(n ast.Node) bool {
		id, ok := n.(*ast.Ident)
		if !ok {
			return true
		}
		name := httpDeclaration(id, info, apix)
		pos := fset.Position(id.Pos())
		if name != "" && !seen[pos.Line] {
			seen[pos.Line] = true
			problems = append(problems, fmt.Sprintf("%s: %s belongs in internal/api/<unit>, only cmd/ wires HTTP units", pos, name))
		}
		return true
	})
	return problems
}

func httpDeclaration(id *ast.Ident, info *types.Info, apix string) string {
	obj := info.Uses[id]
	if fn, ok := obj.(*types.Func); ok && fn.Pkg() != nil {
		switch fn.Pkg().Path() {
		case apix:
			if fn.Name() == "Mount" || fn.Name() == "MountReadOnly" {
				return "apix." + fn.Name()
			}
		case "net/http":
			if fn.Name() == "Handle" || fn.Name() == "HandleFunc" {
				return "http." + fn.Name()
			}
		}
	}
	if _, ok := obj.(*types.TypeName); !ok {
		obj = info.Defs[id]
		if _, ok := obj.(*types.Var); !ok {
			return ""
		}
	}
	return httpType(obj.Type(), apix)
}

func httpType(t types.Type, apix string) string {
	for {
		switch typ := types.Unalias(t).(type) {
		case *types.Pointer:
			t = typ.Elem()
		case *types.Slice:
			t = typ.Elem()
		case *types.Array:
			t = typ.Elem()
		case *types.Named:
			obj := typ.Obj()
			if obj.Pkg() != nil && obj.Pkg().Path() == apix && (obj.Name() == "Unit" || obj.Name() == "Route") {
				return "apix." + obj.Name()
			}
			return ""
		case *types.Map:
			t = typ.Elem()
		case *types.Alias, *types.Basic, *types.Chan, *types.Interface, *types.Signature, *types.Struct, *types.Tuple, *types.TypeParam, *types.Union:
			return ""
		}
	}
}
