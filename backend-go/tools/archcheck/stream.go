package main

import (
	"go/ast"
	"strings"
)

// sessionToken is the type a stream family declares in its root package to prove that a call
// runs for one live socket session. A stream family holds no queue job, so it has no queue
// capability; its ports take this token instead.
const sessionToken = "Session"

const sessionNeed = "takes a context but no Session from its stream family's root package: a call that can " +
	"leave the process from a socket session must be handed the session token, so it is scoped to one " +
	"live session and ends with it"

// streamPorts applies the port rule to a stream family. In the family root the token is the
// package's own Session; in a subpackage it is <alias>.Session, where alias imports the root.
// A Session declared anywhere else does not count.
func streamPorts(module string, s source) []string {
	root := streamFamily(s.dir)
	alias := ""
	if s.dir != root {
		alias = importAlias(s, module+"/"+root)
		if alias == "" {
			alias = "\x00" // The root is not imported, so no parameter can name its token.
		}
	}
	return portMethods(s, sessionNeed, func(params *ast.FieldList) bool {
		for _, field := range params.List {
			if mentionsSession(field.Type, alias) {
				return true
			}
		}
		return false
	})
}

// mentionsSession reports whether a type expression names the session token: Session itself
// when alias is "" (inside the family root), or alias.Session.
func mentionsSession(t ast.Expr, alias string) bool {
	found := false
	ast.Inspect(t, func(n ast.Node) bool {
		if field, ok := n.(*ast.Field); ok {
			// A nested parameter's name is not its type.
			found = found || mentionsSession(field.Type, alias)
			return false
		}
		if sel, ok := n.(*ast.SelectorExpr); ok {
			pkg, isIdent := sel.X.(*ast.Ident)
			found = found || isIdent && alias != "" && pkg.Name == alias && sel.Sel.Name == sessionToken
			return false
		}
		if id, ok := n.(*ast.Ident); ok {
			found = found || alias == "" && id.Name == sessionToken
		}
		return !found
	})
	return found
}

// sessionMisuse reports a stream family's session token made or stored outside the family
// root, the one package that knows when a session starts and ends. Elsewhere it is only
// received as a parameter or returned, so it cannot be forged or outlive its session.
// Making one covers a composite literal, a zero value declared with var or const, new, a
// conversion, and a type declared as or aliasing the token.
func sessionMisuse(module string, s source) []string {
	var problems []string
	for _, spec := range s.file.Imports {
		target, ok := strings.CutPrefix(strings.Trim(spec.Path.Value, `"`), module+"/")
		if !ok || roleOf(target) != roleStream || streamFamily(target) != target || target == s.dir {
			continue
		}
		alias := target[strings.LastIndex(target, "/")+1:]
		if spec.Name != nil {
			alias = spec.Name.Name
		}
		if alias == "." {
			problems = append(problems, s.at(spec.Pos(), "import a stream family under its own name, so uses of its Session can be checked"))
			continue
		}
		ast.Inspect(s.file, func(n ast.Node) bool {
			if made := sessionMade(n, alias); made != nil {
				problems = append(problems, s.at(made.Pos(),
					"%s.Session is made only by its stream family: take the one your port is handed", alias))
			}
			if st, ok := n.(*ast.StructType); ok {
				for _, field := range st.Fields.List {
					if mentionsSession(field.Type, alias) {
						problems = append(problems, s.at(field.Pos(),
							"%s.Session must not be stored in a struct: it is valid only while its session lives", alias))
					}
				}
			}
			return true
		})
	}
	return problems
}

// sessionMade returns the node if it makes a session token outside its family root.
func sessionMade(n ast.Node, alias string) ast.Node {
	if lit, ok := n.(*ast.CompositeLit); ok && lit.Type != nil && mentionsSession(lit.Type, alias) {
		return n
	}
	if spec, ok := n.(*ast.ValueSpec); ok && spec.Type != nil && holdsSession(spec.Type, alias) {
		return n
	}
	if spec, ok := n.(*ast.TypeSpec); ok && isSession(spec.Type, alias) {
		return n
	}
	call, ok := n.(*ast.CallExpr)
	if !ok {
		return nil
	}
	if isSession(call.Fun, alias) {
		return n // A conversion.
	}
	if id, isIdent := ast.Unparen(call.Fun).(*ast.Ident); isIdent && id.Name == "new" && len(call.Args) == 1 &&
		holdsSession(call.Args[0], alias) {
		return n
	}
	return nil
}

// isSession reports whether a type expression is exactly alias.Session.
func isSession(t ast.Expr, alias string) bool {
	sel, ok := ast.Unparen(t).(*ast.SelectorExpr)
	if !ok {
		return false
	}
	pkg, isIdent := sel.X.(*ast.Ident)
	return isIdent && pkg.Name == alias && sel.Sel.Name == sessionToken
}

// holdsSession reports whether the zero value of a type contains a session token: the token
// itself or a fixed-size array of it. A pointer, slice, map or channel of it holds none.
func holdsSession(t ast.Expr, alias string) bool {
	if arr, ok := ast.Unparen(t).(*ast.ArrayType); ok && arr.Len != nil {
		return holdsSession(arr.Elt, alias)
	}
	return isSession(t, alias)
}

// importAlias returns the name the file uses for an import path, or "".
func importAlias(s source, path string) string {
	for _, spec := range s.file.Imports {
		if strings.Trim(spec.Path.Value, `"`) != path {
			continue
		}
		if spec.Name != nil {
			return spec.Name.Name
		}
		return path[strings.LastIndex(path, "/")+1:]
	}
	return ""
}
