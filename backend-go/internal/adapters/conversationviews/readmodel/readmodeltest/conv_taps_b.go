package readmodeltest

import (
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

// RecorderSecret is the ENCRYPTION_SECRET the recorder ran Python with
// (backend/testing/e2e/conftest.py): every sealed value in the taps and the corpus opens with it.
const RecorderSecret = "test-encryption-secret-for-e2e-testing-32chars!"

// Given is one recorded case's seeded state: its frozen clock and its Firestore documents, by
// full path, decoded with DecodeValue.
type Given struct {
	Clock time.Time
	Docs  map[string]map[string]any
}

// LoadGiven reads the given of a corpus case (backend-go/parity/corpus/conversations-read/<case>.json),
// named as a tap's Case.
func LoadGiven(tb testing.TB, caseID string) Given {
	tb.Helper()
	_, self, _, _ := runtime.Caller(0)
	corpus := filepath.Join(filepath.Dir(self), "..", "..", "..", "..", "..", "parity", "corpus", "conversations-read")
	raw, readErr := fs.ReadFile(os.DirFS(corpus), caseID+".json")
	if readErr != nil {
		tb.Fatalf("given: %v", readErr)
	}
	var file struct {
		Given struct {
			Clock     string                     `json:"clock"`
			Firestore map[string]json.RawMessage `json:"firestore"`
		} `json:"given"`
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		tb.Fatalf("given: %s: %v", caseID, err)
	}
	clock, err := time.Parse(time.RFC3339Nano, file.Given.Clock)
	if err != nil {
		tb.Fatalf("given: %s clock: %v", caseID, err)
	}
	g := Given{Clock: clock.UTC(), Docs: map[string]map[string]any{}}
	for docPath, doc := range file.Given.Firestore {
		decoded, err := DecodeValue(json.RawMessage(`{"mapValue":` + string(doc) + `}`))
		fields, isMap := decoded.(map[string]any)
		if err != nil || !isMap {
			tb.Fatalf("given: %s %s: %v", caseID, docPath, err)
		}
		g.Docs[docPath] = fields
	}
	return g
}

// TenantStore serves one owner's documents as a docstore.TenantReadTx.Get does: path is
// relative to users/{Owner} (nil is the owner document) and dst is a *map[string]any. Gets
// counts the read RPCs, each billed one Firestore read, found or not.
type TenantStore struct {
	Owner string
	Docs  map[string]map[string]any
	Gets  int
}

// Get reads one document; it reports whether the document exists.
func (s *TenantStore) Get(path []string, dst any) (bool, error) {
	s.Gets++
	target, ok := dst.(*map[string]any)
	if !ok {
		return false, fmt.Errorf("tenant store reads into a *map[string]any, not %T", dst)
	}
	full := strings.Join(append([]string{"users", s.Owner}, path...), "/")
	doc, found := s.Docs[full]
	if found {
		*target = copyMap(doc)
	}
	return found, nil
}

func copyMap(m map[string]any) map[string]any {
	out := make(map[string]any, len(m))
	for k, item := range m {
		out[k] = deepCopy(item)
	}
	return out
}

func deepCopy(v any) any {
	switch x := v.(type) {
	case map[string]any:
		return copyMap(x)
	case []any:
		out := make([]any, len(x))
		for i, item := range x {
			out[i] = deepCopy(item)
		}
		return out
	}
	return v
}

// Output is the tap's recorded output by key: return, and mutated and firestore_reads where the
// recorder kept them. It is empty for a tap that raised.
func Output(tb testing.TB, tap Tap) map[string]any {
	tb.Helper()
	if tap.Error != "" {
		return map[string]any{}
	}
	return mapOf(tb, tap, tap.Output)
}
