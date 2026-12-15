package readmodeltest

import (
	"fmt"
	"strings"
	"testing"
)

// RecorderSecret is the ENCRYPTION_SECRET the recorder ran Python with
// (backend/testing/e2e/conftest.py): every sealed value in the taps and the corpus opens with it.
const RecorderSecret = "test-encryption-secret-for-e2e-testing-32chars!"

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
