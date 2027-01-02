package apidreplay

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const speechTestKey = "test-encryption-secret-for-e2e-testing-32chars!"

// Compare decoded receipts while retaining the required Firestore wire type.
// Deflate encodings and fresh encryption nonces can differ.
func speakerDocuments(t *testing.T, owner string, docs any) {
	t.Helper()
	compareRecurring(t, owner, asObject(docs))
	for path, doc := range asObject(docs) {
		if !strings.Contains(path, "/conversations/") {
			continue
		}
		f := asObject(asObject(doc)["fields"])
		if token, ok := f["home_source_version"]; ok {
			value, valid := asObject(token)["stringValue"].(string)
			if !valid {
				t.Fatal("expected source version string")
			}
			if b, err := hex.DecodeString(value); err != nil || len(b) != 16 || b[6]>>4 != 4 {
				t.Fatal("invalid home source version")
			}
			f["home_source_version"] = "<version>"
		}
		compareCompressed(t, owner, f, "manual_speaker_assignments")
		if asObject(f["transcript_segments"])["mapValue"] == nil {
			compareCompressed(t, owner, f, "transcript_segments")
		}
	}
}

func compareCompressed(t *testing.T, owner string, f map[string]any, key string) {
	t.Helper()
	if asObject(f[key+"_compressed"])["booleanValue"] != true {
		return
	}
	field := asObject(f[key])
	for kind, encoded := range field {
		raw := encoded
		if kind == "bytesValue" {
			value, valid := encoded.(string)
			if !valid {
				t.Fatal("expected receipt bytes")
			}
			decoded, err := base64.StdEncoding.DecodeString(value)
			if err != nil {
				t.Fatal(err)
			}
			raw = decoded
		}
		parsed, err := storedcodec.RevealJSON(crypt.New(speechTestKey), owner, raw, true)
		if err != nil {
			t.Fatal(err)
		}
		field[kind] = parsed
	}
}

// Recurring profiles get fresh nonces on every write. Verify the matching
// authority token and compare authenticated payloads and expiry fields.
func compareRecurring(t *testing.T, owner string, docs map[string]any) {
	t.Helper()
	const key = "speaker_recurring_voices"
	root := "users/" + owner
	user := asObject(asObject(docs[root])["fields"])
	index := asObject(asObject(asObject(user[key])["mapValue"])["fields"])
	for id, entry := range index {
		row := asObject(asObject(docs[root+"/"+key+"/"+id])["fields"])
		if len(row) == 0 {
			continue
		}
		sealed := asObject(row["sealed"])
		blob, ok := sealed["stringValue"].(string)
		digest := sha256.Sum256([]byte(blob))
		if !ok || asObject(entry)["stringValue"] != hex.EncodeToString(digest[:]) {
			t.Fatal("invalid profile token")
		}
		aad, err := json.Marshal([]any{"speaker-recurring-voice", 1, owner, id})
		if err != nil {
			t.Fatal(err)
		}
		raw, err := crypt.New(speechTestKey).OpenAAD(owner, blob, aad)
		if err != nil {
			t.Fatal(err)
		}
		sealed["stringValue"] = string(raw)
		asObject(entry)["stringValue"] = "<verified>"
	}
}

func TestStoredSegmentNumbers(t *testing.T) {
	t.Parallel()
	segment := func(value any) any {
		return []any{map[string]any{"start": value}}
	}
	if sameStored(segment(5.0), segment(int64(5))) || !sameStored(segment(5.0), segment(5.0)) {
		t.Fatal("stored times must retain their numeric type")
	}
}
