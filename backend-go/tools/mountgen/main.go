// Command mountgen writes the one list of units a binary mounts, from the mount files present.
//
// It exists because a hand-edited registration list is a line every unit's author edits: in
// one week five pairs of pull requests collided on such literals. Here a unit registers by
// adding one file it alone owns, mount_<unit>.go, holding one function
//
//	func mount<Unit>(b *builder) (apix.Unit, error)
//
// and this tool writes units_gen.go, the sorted list of those functions. Nobody edits the
// list, and only the integration lane commits it. Run it from the module root:
//
//	go run ./tools/mountgen ./cmd/apid          rewrite units_gen.go
//	go run ./tools/mountgen -check ./cmd/apid   exit 1 if units_gen.go is stale (the test)
package main

import (
	"bytes"
	"errors"
	"flag"
	"fmt"
	"go/ast"
	"go/format"
	"go/parser"
	"go/token"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

const (
	// generated is the file this tool owns in the binary's directory.
	generated = "units_gen.go"
	// shell is the import path suffix of the package that declares Unit.
	shell = "/internal/platform/apix"
)

var mountName = regexp.MustCompile(`^mount[A-Z][A-Za-z0-9]*$`)

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr))
}

func run(args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("mountgen", flag.ContinueOnError)
	flags.SetOutput(stderr)
	check := flags.Bool("check", false, "write nothing; exit 1 if "+generated+" is stale")
	if err := flags.Parse(args); err != nil {
		return 2
	}
	if flags.NArg() != 1 {
		return say(stderr, 2, "usage: mountgen [-check] <binary directory>")
	}
	dir := flags.Arg(0)
	want, err := generate(dir)
	if err != nil {
		return say(stderr, 1, "mountgen: "+err.Error())
	}
	path := filepath.Join(dir, generated)
	have, err := os.ReadFile(path)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return say(stderr, 1, "mountgen: "+err.Error())
	}
	if bytes.Equal(have, want) {
		return 0
	}
	if *check {
		return say(stderr, 1, fmt.Sprintf("mountgen: %s is stale: it does not list exactly the mount_*.go files present. "+
			"Only the integration lane regenerates it (go run ./tools/mountgen %s); a unit lane never commits it", path, dir))
	}
	if err := replace(path, want); err != nil {
		return say(stderr, 1, "mountgen: "+err.Error())
	}
	return say(stdout, 0, "mountgen: wrote "+path)
}

// say writes one line and returns code. A line that cannot be written turns success into
// failure: a caller that could not be told the outcome must not read one from the status.
func say(w io.Writer, code int, line string) int {
	if _, err := io.WriteString(w, line+"\n"); err != nil && code == 0 {
		return 1
	}
	return code
}

// unit is one mount file's contribution to the list.
type unit struct {
	// name is the file's suffix: mount_<name>.go.
	name string
	// fn is the function the file declares: mount<Name>.
	fn string
}

// generate returns the contents units_gen.go must have for the mount files in dir.
func generate(dir string) ([]byte, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	fset := token.NewFileSet()
	pkg := ""
	var units []unit
	for _, entry := range entries {
		name := entry.Name()
		if entry.IsDir() || !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") || name == generated {
			continue
		}
		file, err := parser.ParseFile(fset, filepath.Join(dir, name), nil, parser.SkipObjectResolution)
		if err != nil {
			return nil, err
		}
		if pkg == "" {
			pkg = file.Name.Name
		}
		suffix, isMount := strings.CutPrefix(strings.TrimSuffix(name, ".go"), "mount_")
		if !isMount {
			if stray := mountFuncs(file); len(stray) != 0 {
				return nil, fmt.Errorf("%s: declares %s outside a mount file: a unit's mount function lives in its own mount_<unit>.go",
					name, stray[0].Name.Name)
			}
			continue
		}
		fn, err := mountFunc(name, suffix, file)
		if err != nil {
			return nil, err
		}
		units = append(units, unit{name: suffix, fn: fn})
	}
	if pkg == "" {
		return nil, fmt.Errorf("%s: no Go package", dir)
	}
	sort.Slice(units, func(i, j int) bool { return units[i].name < units[j].name })
	return render(pkg, units)
}

// mountFuncs lists the top-level functions whose name has the mount function's form.
func mountFuncs(file *ast.File) []*ast.FuncDecl {
	var found []*ast.FuncDecl
	for _, decl := range file.Decls {
		if fn, ok := decl.(*ast.FuncDecl); ok && fn.Recv == nil && mountName.MatchString(fn.Name.Name) {
			found = append(found, fn)
		}
	}
	return found
}

// mountFunc returns the one mount function a mount file declares, or says what is wrong with
// the file. The function's name is the file's suffix, so each can be found from the other.
func mountFunc(name, suffix string, file *ast.File) (string, error) {
	const form = "func mount<Unit>(b *builder) (apix.Unit, error)"
	found := mountFuncs(file)
	if len(found) != 1 {
		return "", fmt.Errorf("%s: declares %d mount functions, want exactly one %s", name, len(found), form)
	}
	fn := found[0]
	if got := strings.ToLower(strings.TrimPrefix(fn.Name.Name, "mount")); got != suffix || suffix == "" {
		return "", fmt.Errorf("%s: declares %s, which belongs in mount_%s.go: a mount function is named for its file", name, fn.Name.Name, got)
	}
	if !mountSignature(fn.Type, shellAlias(file)) {
		return "", fmt.Errorf("%s: %s must be %s", name, fn.Name.Name, form)
	}
	return fn.Name.Name, nil
}

// shellAlias returns the name the file uses for the shell package, or "".
func shellAlias(file *ast.File) string {
	for _, spec := range file.Imports {
		path, err := strconv.Unquote(spec.Path.Value)
		if err != nil || !strings.HasSuffix(path, shell) {
			continue
		}
		if spec.Name != nil {
			return spec.Name.Name
		}
		return "apix"
	}
	return ""
}

func mountSignature(fn *ast.FuncType, alias string) bool {
	if fn.TypeParams != nil || fn.Params.NumFields() != 1 || fn.Results.NumFields() != 2 || len(fn.Results.List) != 2 {
		return false
	}
	star, ok := fn.Params.List[0].Type.(*ast.StarExpr)
	if !ok {
		return false
	}
	if id, isIdent := star.X.(*ast.Ident); !isIdent || id.Name != "builder" {
		return false
	}
	sel, ok := fn.Results.List[0].Type.(*ast.SelectorExpr)
	if !ok || sel.Sel.Name != "Unit" {
		return false
	}
	if pkg, isIdent := sel.X.(*ast.Ident); !isIdent || alias == "" || pkg.Name != alias {
		return false
	}
	id, ok := fn.Results.List[1].Type.(*ast.Ident)
	return ok && id.Name == "error"
}

func render(pkg string, units []unit) ([]byte, error) {
	var b bytes.Buffer
	fmt.Fprintf(&b, "// Code generated by tools/mountgen from the mount_*.go files in this directory. DO NOT EDIT.\n")
	fmt.Fprintf(&b, "// A unit is added by adding its mount file. Only the integration lane commits this file.\n\n")
	fmt.Fprintf(&b, "package %s\n\n", pkg)
	fmt.Fprintf(&b, "// mounts lists every unit's mount function, sorted by mount file name.\n")
	fmt.Fprintf(&b, "func mounts() []mount {\n\treturn []mount{\n")
	for _, u := range units {
		fmt.Fprintf(&b, "\t\t{name: %q, build: %s},\n", u.name, u.fn)
	}
	fmt.Fprintf(&b, "\t}\n}\n")
	return format.Source(b.Bytes())
}

// replace writes the file through a temporary file in the same directory and a rename, so a
// reader sees the old list or the new one, never part of one.
func replace(path string, data []byte) (err error) {
	tmp, err := os.CreateTemp(filepath.Dir(path), "."+generated+".*")
	if err != nil {
		return err
	}
	defer func() {
		if err != nil {
			err = errors.Join(err, os.Remove(tmp.Name()))
		}
	}()
	if _, err = tmp.Write(data); err != nil {
		return errors.Join(err, tmp.Close())
	}
	if err = tmp.Chmod(0o644); err != nil {
		return errors.Join(err, tmp.Close())
	}
	if err = tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), path)
}
