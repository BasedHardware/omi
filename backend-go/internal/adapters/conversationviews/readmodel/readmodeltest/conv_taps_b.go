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

// Refusals is the closed list of recorded transcripts Python serves where Go's required answer
// is unprovable (readmodel.ErrUnprovable): Go cannot prove the bytes, so it refuses, counted,
// and never guesses. Key: tap case/conversation id; value: why Go cannot prove it.
// storedcodec's TestRecordedTaps holds it to Go's own decode: a listed tap that comes out equal,
// an unlisted tap that comes out unprovable and an entry no tap reaches each fail. rowprep feeds
// the listed rows an unprovable transcript and requires ErrUnprovable.
func Refusals() map[string]string {
	return map[string]string{
		"conversations-read-detail-poll-unprovable-utf16/u-utf16": reasonUTF16,
		"conversations-read-detail-open-unprovable-utf16/u-utf16": reasonUTF16,
		"conversations-read-scripts-unprovable/u-utf16":           reasonUTF16,
	}
}

const reasonUTF16 = "a UTF-16 multipart part: Python's json.loads(bytes) detects and transcodes it; Go does not transcode"
