package main

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

const module = "github.com/BasedHardware/omi/backend-go/"

func TestShadowDependenciesHaveNoWriterOrPaidClient(t *testing.T) {
	t.Parallel()
	allowed := map[string]bool{
		"cmd/batchshadowd":                  true,
		"internal/adapters/pythonbatch":     true,
		"internal/adapters/shadowsink":      true,
		"internal/batchunit":                true,
		"internal/batchunit/shadow":         true,
		"internal/batchunit/shadow/rules":   true,
		"internal/platform/clock":           true,
		"internal/platform/docstore":        true,
		"internal/platform/pg":              true,
		"internal/queue":                    true,
		"internal/queue/internal/testguard": true,
		"internal/queue/rules":              true,
	}
	dirs := shadowPackageDirs(t)
	for pkg, dir := range dirs {
		suffix, ours := strings.CutPrefix(pkg, module)
		if !ours {
			continue
		}
		if !allowed[suffix] {
			t.Errorf("unexpected shadow dependency: %s", pkg)
			continue
		}
		if suffix == "internal/platform/docstore" {
			// The shared package contains serving writers. Inspect the Reader and
			// enforce its API, and forbid use of writers from the shadow packages.
			inspectShadowSource(t, filepath.Join(dir, "reader.go"), true)
			verifyReaderMethods(t, dir)
		} else {
			scanShadowPackage(t, dir)
		}
	}
}

func shadowPackageDirs(t *testing.T) map[string]string {
	t.Helper()
	cmd := exec.CommandContext(t.Context(), "go", "list", "-deps", "-f", "{{.ImportPath}}\t{{.Dir}}", ".")
	output, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("go list -deps: %v\n%s", err, output)
	}
	dirs := make(map[string]string)
	for line := range strings.Lines(string(output)) {
		pkg, dir, ok := strings.Cut(strings.TrimSuffix(line, "\n"), "\t")
		if !ok {
			t.Fatalf("unexpected go list output: %q", line)
		}
		dirs[pkg] = dir
	}
	return dirs
}

func scanShadowPackage(t *testing.T, dir string) {
	t.Helper()
	files, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	for _, file := range files {
		if !file.IsDir() && strings.HasSuffix(file.Name(), ".go") && !strings.HasSuffix(file.Name(), "_test.go") {
			inspectShadowSource(t, filepath.Join(dir, file.Name()), false)
		}
	}
}

func inspectShadowSource(t *testing.T, path string, reader bool) {
	t.Helper()
	set := token.NewFileSet()
	file, err := parser.ParseFile(set, path, nil, 0)
	if err != nil {
		t.Fatal(err)
	}
	imports := shadowImports(t, file, reader)
	ast.Inspect(file, func(node ast.Node) bool {
		selector, ok := node.(*ast.SelectorExpr)
		if !ok {
			return true
		}
		pkg := ""
		if alias, ok := selector.X.(*ast.Ident); ok {
			pkg = imports[alias.Name]
		}
		if shadowForbiddenSelector(pkg, selector.Sel.Name, reader) || forbiddenPackageSelector(pkg, selector.Sel.Name) {
			t.Errorf("%s: shadow cannot use %s", set.Position(selector.Pos()), selector.Sel.Name)
		}
		return true
	})
}

// The package also contains the writer's implementation. Keep the method set of the
// actual reader closed even if an exported method is added in a different source file.
func verifyReaderMethods(t *testing.T, dir string) {
	t.Helper()
	files, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	for _, entry := range files {
		if entry.IsDir() || !strings.HasSuffix(entry.Name(), ".go") || strings.HasSuffix(entry.Name(), "_test.go") {
			continue
		}
		path := filepath.Join(dir, entry.Name())
		file, err := parser.ParseFile(token.NewFileSet(), path, nil, 0)
		if err != nil {
			t.Fatal(err)
		}
		for _, decl := range file.Decls {
			method, ok := decl.(*ast.FuncDecl)
			if !ok || !method.Name.IsExported() || method.Recv == nil || !readerReceiver(method.Recv.List[0].Type) {
				continue
			}
			switch method.Name.Name {
			case "Close", "Lookup", "ScanChildren", "ReadDeletionMarker":
			default:
				t.Errorf("docstore.Reader exposes unexpected method %s", method.Name.Name)
			}
		}
	}
}

func readerReceiver(expr ast.Expr) bool {
	if pointer, ok := expr.(*ast.StarExpr); ok {
		expr = pointer.X
	}
	ident, ok := expr.(*ast.Ident)
	return ok && ident.Name == "Reader"
}

func shadowImports(t *testing.T, file *ast.File, reader bool) map[string]string {
	t.Helper()
	imports := make(map[string]string)
	for _, imp := range file.Imports {
		path, err := strconv.Unquote(imp.Path.Value)
		if err != nil || !shadowImportAllowed(path, reader) {
			t.Errorf("unsafe shadow import %s", imp.Path.Value)
		}
		name := filepath.Base(path)
		if imp.Name != nil {
			name = imp.Name.Name
			if name == "." {
				t.Error("dot imports obscure shadow I/O")
			}
		}
		imports[name] = path
	}
	return imports
}

func shadowImportAllowed(path string, reader bool) bool {
	if strings.HasPrefix(path, module) {
		return true // the transitive module allowlist is checked separately.
	}
	switch path {
	case "bufio", "bytes", "cmp", "context", "crypto/sha256", "embed", "encoding/hex", "encoding/json",
		"errors", "fmt", "io", "log/slog", "maps", "math", "net", "net/http", "net/url", "os", "os/signal",
		"path/filepath", "regexp", "runtime/debug", "slices", "sort", "strconv", "strings", "sync", "sync/atomic", "syscall",
		"testing", "time", "unicode", "unicode/utf8":
		return true
	case "github.com/jackc/pgx/v5", "github.com/jackc/pgx/v5/pgxpool", "github.com/jackc/pgx/v5/pgconn",
		"github.com/prometheus/client_golang/prometheus", "github.com/prometheus/client_golang/prometheus/promhttp",
		"google.golang.org/grpc/codes", "google.golang.org/grpc/status":
		return true
	case "cloud.google.com/go/firestore", "google.golang.org/api/iterator",
		"google.golang.org/api/option", "google.golang.org/grpc", "google.golang.org/grpc/credentials/insecure":
		return reader
	default:
		return false
	}
}

func forbiddenPackageSelector(path, name string) bool {
	switch path {
	case "net/http":
		return !strings.HasPrefix(name, "Status") && !strings.HasPrefix(name, "Method") &&
			name != "Server" && name != "Handler" && name != "ServeMux" && name != "NewServeMux" &&
			name != "ResponseWriter" && name != "Request" && name != "Error" && name != "ErrServerClosed"
	case module + "internal/platform/docstore":
		switch name {
		case "Open", "Store", "Tx", "UpdateMaintenance", "Merge":
			return true
		}
	case "net":
		return name != "ListenConfig" && name != "ParseIP" && name != "SplitHostPort"
	case "syscall":
		return name != "SIGTERM"
	case "os":
		switch name {
		case "Args", "Environ", "LookupEnv", "Open", "Interrupt", "Stderr", "Stdout", "Exit":
			return false
		default:
			return true
		}
	}
	return false
}

func shadowForbiddenSelector(pkg, name string, reader bool) bool {
	switch name {
	case "Fenced":
		return pkg != module+"internal/queue"
	case "FencedLimited", "UpdateMaintenance", "Merge", "RoundTrip",
		"RunTransaction", "BulkWriter", "WriteBatch", "BatchWrite", "CommitWrites":
		return true
	case "Create", "Set", "Update", "Delete", "Batch", "Add":
		return reader
	default:
		return false
	}
}
