package session

import (
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
)

// Workerd writes conversations from session.Metadata, which other parts fill in: apid in Go,
// the backend in Python. A field one of them leaves out decodes to its zero value, so nothing
// fails and the reader quietly takes the wrong branch. These tests read the source of the
// readers and of every writer: a writer sets each field a reader uses, or says here why not.
var metadataWriters = map[string]map[string]string{
	"backend-go/internal/adapters/syncintake": {
		"Geolocation":       "the location header sends the upload to Python",
		"UntrustedCapture":  "an estimated clock sends the upload to Python",
		"JournalGeneration": "only Python's phone journal has one",
		"PhoneRetry":        "stamped by workerd's session HTTP edge",
		"HoldContent":       heldPython, "HoldAcceptedAt": heldPython,
	},
	"backend-go/cmd/batchreplayd": {
		"Geolocation": replay, "ClientPlatform": replay, "Locked": replay, "Language": replay,
		"V3": replay, "JournalGeneration": replay, "PhoneRetry": replay,
		"HoldContent": replay, "HoldAcceptedAt": replay,
	},
	"backend/utils/batch_pipeline/go_session_intake.py": {
		"JournalGeneration": "added by go_backfill for a journal upload",
		"PhoneRetry":        "stamped by workerd's session HTTP edge",
		"HoldContent":       "added by go_backfill for a held upload",
		"HoldAcceptedAt":    "no sender has it yet; without it released words count as ordinary ones",
	},
	"backend/utils/batch_pipeline/go_native_record.py": {
		"Geolocation": liveRow, "ClientPlatform": liveRow, "V3": liveRow,
		"JournalGeneration": "only Python's phone journal has one",
		"PhoneRetry":        "the phone does not hold this audio",
		"HoldContent":       heldPython, "HoldAcceptedAt": heldPython,
	},
}

// storeOnly are the fields that no writer sets, because the session store marks them later.
var storeOnly = []string{"VendorResend"}

const (
	replay  = "replays fixtures and compares text, never shown to a person"
	liveRow = "the listen session already wrote it on the conversation"
	// Held audio takes one road to workerd.
	heldPython = "only go_session_intake.py sends held audio"
)

func TestMetadataWritersSetWhatReadersUse(t *testing.T) {
	root := filepath.Join("..", "..", "..")
	fields := metadataFields(t)
	used := metadataReads(t, filepath.Join(root, "backend-go", "internal", "adapters", "batchconv"), fields)
	for _, known := range []string{"Source", "V3", "ClientPlatform", "Language"} {
		if !slices.Contains(used, known) {
			t.Fatalf("the reader scan no longer finds %s: %v", known, used)
		}
	}
	writers := goWriters(t, root)
	maps.Copy(writers, pythonWriters(t, root, fields))
	for path, set := range writers {
		omits, known := metadataWriters[path]
		if !known {
			t.Errorf("%s is a new writer of session metadata: list it with the fields it omits", path)
			continue
		}
		for _, field := range used {
			switch why := omits[field]; {
			case slices.Contains(storeOnly, field):
			case !set[field] && why == "":
				t.Errorf("%s never sets %s, which workerd reads when it writes the conversation", path, field)
			case set[field] && why != "":
				t.Errorf("%s now sets %s: drop its reason", path, field)
			}
		}
	}
	for path := range metadataWriters {
		if writers[path] == nil {
			t.Errorf("%s no longer writes session metadata, or the scan misses it", path)
		}
	}
}

// metadataFields maps the JSON name of each Metadata field to its Go name.
func metadataFields(t *testing.T) map[string]string {
	t.Helper()
	fields := map[string]string{}
	ast.Inspect(parseGo(t, "session.go"), func(n ast.Node) bool {
		spec, ok := n.(*ast.TypeSpec)
		if !ok || spec.Name.Name != "Metadata" {
			return true
		}
		if body, ok := spec.Type.(*ast.StructType); ok {
			for _, f := range body.Fields.List {
				if tag := jsonName.FindStringSubmatch(f.Tag.Value); tag != nil {
					fields[tag[1]] = f.Names[0].Name
				}
			}
		}
		return false
	})
	return fields
}

var jsonName = regexp.MustCompile(`json:"(\w+)`)

func parseGo(t *testing.T, path string) *ast.File {
	t.Helper()
	file, err := parser.ParseFile(token.NewFileSet(), path, nil, parser.SkipObjectResolution)
	if err != nil {
		t.Fatal(err)
	}
	return file
}

func production(path string) bool {
	return strings.HasSuffix(path, ".go") && !strings.HasSuffix(path, "_test.go")
}

func isMetadata(e ast.Expr) bool {
	s, ok := e.(*ast.SelectorExpr)
	if !ok || s.Sel.Name != "Metadata" {
		return false
	}
	pkg, ok := s.X.(*ast.Ident)
	return ok && pkg.Name == "session"
}

// metadataReads lists the fields read as x.Metadata.F, or as v.F after "var v session.Metadata".
func metadataReads(t *testing.T, dir string, fields map[string]string) []string {
	t.Helper()
	names := map[string]bool{}
	for _, name := range fields {
		names[name] = true
	}
	var used []string
	files, err := filepath.Glob(filepath.Join(dir, "*.go"))
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range files {
		if !production(path) {
			continue
		}
		file, vars := parseGo(t, path), map[string]bool{}
		ast.Inspect(file, func(n ast.Node) bool {
			if v, ok := n.(*ast.ValueSpec); ok && isMetadata(v.Type) {
				for _, name := range v.Names {
					vars[name.Name] = true
				}
			}
			return true
		})
		ast.Inspect(file, func(n ast.Node) bool {
			s, ok := n.(*ast.SelectorExpr)
			if !ok || !names[s.Sel.Name] {
				return true
			}
			row, direct := s.X.(*ast.SelectorExpr)
			v, local := s.X.(*ast.Ident)
			read := direct && row.Sel.Name == "Metadata" || local && vars[v.Name]
			if read && !slices.Contains(used, s.Sel.Name) {
				used = append(used, s.Sel.Name)
			}
			return true
		})
	}
	slices.Sort(used)
	return used
}

// goWriters finds each package that builds a non-empty session.Metadata.
func goWriters(t *testing.T, root string) map[string]map[string]bool {
	t.Helper()
	found := map[string]map[string]bool{}
	for _, top := range []string{"cmd", "internal"} {
		err := filepath.WalkDir(filepath.Join(root, "backend-go", top), func(path string, d fs.DirEntry, err error) error {
			if err != nil || d.IsDir() || !production(path) {
				return err
			}
			ast.Inspect(parseGo(t, path), func(n ast.Node) bool {
				lit, ok := n.(*ast.CompositeLit)
				if !ok || !isMetadata(lit.Type) || len(lit.Elts) == 0 {
					return true
				}
				set := map[string]bool{}
				for _, e := range lit.Elts {
					if kv, ok := e.(*ast.KeyValueExpr); ok {
						if key, ok := kv.Key.(*ast.Ident); ok {
							set[key.Name] = true
						}
					}
				}
				rel, relErr := filepath.Rel(root, filepath.Dir(path))
				if relErr != nil {
					t.Fatal(relErr)
				}
				found[filepath.ToSlash(rel)] = set
				return true
			})
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	return found
}

var (
	// The dict passed with each chunk, and the facts bound to a whole upload.
	pythonChunk = regexp.MustCompile(`(?s)\bupload\.add,.*?\n +\{\n(.*?)\n +\},\n`)
	pythonFact  = regexp.MustCompile(`facts(?: = \{|\[)'(\w+)'`)
	pythonKey   = regexp.MustCompile(`(?m)^\s+'(\w+)':`)
)

// pythonWriters finds each backend module that adds chunks to a workerd upload.
func pythonWriters(t *testing.T, root string, fields map[string]string) map[string]map[string]bool {
	t.Helper()
	found := map[string]map[string]bool{}
	err := filepath.WalkDir(filepath.Join(root, "backend", "utils"), func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() || !strings.HasSuffix(path, ".py") {
			return err
		}
		raw, err := os.ReadFile(path)
		if err != nil || !strings.Contains(string(raw), "upload.add,") {
			return err
		}
		chunk := pythonChunk.FindSubmatch(raw)
		if chunk == nil {
			t.Fatalf("cannot read the metadata %s sends", path)
		}
		set := map[string]bool{}
		for _, m := range append(pythonKey.FindAllSubmatch(chunk[1], -1), pythonFact.FindAllSubmatch(raw, -1)...) {
			field, ok := fields[string(m[1])]
			if !ok {
				t.Errorf("%s sends %q, which session.Metadata does not have", path, m[1])
			}
			set[field] = true
		}
		rel, err := filepath.Rel(root, path)
		found[filepath.ToSlash(rel)] = set
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	return found
}
