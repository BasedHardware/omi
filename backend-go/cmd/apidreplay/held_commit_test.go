package apidreplay

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/hex"
	"io"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

var replayCodec = crypt.New("test-encryption-secret-for-e2e-testing-32chars!")

func TestHeldCommit(t *testing.T) {
	replay(t, "testdata/held-commit", func(_ *testing.T, e env) apix.Unit {
		return heldwire.Commit(e.Docs, e.Redis, e.Clock, "dev", replayCodec)
	})
}

func localToken(t *testing.T, v any) string {
	t.Helper()
	token, ok := v.(string)
	if !ok {
		t.Fatal("missing token")
	}
	if b, err := hex.DecodeString(token); err != nil || len(b) != 16 {
		t.Fatalf("expected random version, got %v", v)
	}
	return "<version>"
}

func replayDocuments(t *testing.T, docs any) {
	t.Helper()
	for path, doc := range asObject(docs) {
		if !strings.HasPrefix(path, "users/uid-test-held/conversations/") {
			continue
		}
		fields := asObject(asObject(doc)["fields"])
		version := asObject(fields["home_source_version"])["stringValue"]
		if bound := asObject(fields["home_list_transcript_source_version"]); len(bound) != 0 && bound["stringValue"] != version {
			t.Error("Home transcript not bound to source version")
		}
		for _, key := range []string{"home_display_version", "home_source_version", "home_list_transcript_source_version"} {
			if v := asObject(fields[key]); len(v) != 0 {
				v["stringValue"] = localToken(t, v["stringValue"])
			}
		}
		for _, key := range []string{"home_display", "home_list_transcript", "transcript_segments", "user_corrections"} {
			if v := asObject(fields[key]); len(v) != 0 {
				compressed := key == "transcript_segments" || key == "user_corrections"
				if b, ok := v["bytesValue"].(string); ok {
					raw, err := base64.StdEncoding.DecodeString(b)
					if err != nil {
						t.Fatal(err)
					}
					reader, err := zlib.NewReader(bytes.NewReader(raw))
					if err != nil {
						t.Fatal(err)
					}
					plain, err := io.ReadAll(reader)
					if err != nil || reader.Close() != nil {
						t.Fatal("unreadable compressed transcript")
					}
					v["bytesValue"] = exactJSON(t, plain)
				} else {
					s, ok := v["stringValue"].(string)
					if !ok {
						t.Fatal("missing envelope")
					}
					open := replayCodec.Open
					if compressed {
						open = replayCodec.OpenProtectedJSON
					}
					plain, err := open("uid-test-held", s)
					if err != nil {
						t.Fatalf("decrypt %s: %v", key, err)
					}
					v["stringValue"] = exactJSON(t, []byte(plain))
				}
			}
		}
	}
}
