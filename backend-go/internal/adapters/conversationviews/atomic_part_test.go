package conversationviews

import (
	"bytes"
	"compress/zlib"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hkdf"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Leave the synthetic text uncompressed inside zlib so its encoded size is predictable.
func sealTestPart(t *testing.T, raw string) []byte {
	t.Helper()
	return sealRowPart(t, "row", raw)
}

func sealRowPart(t *testing.T, id, raw string) []byte {
	t.Helper()
	var buf bytes.Buffer
	w, err := zlib.NewWriterLevel(&buf, zlib.NoCompression)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = io.WriteString(w, raw); err != nil {
		t.Fatal(err)
	}
	if err = w.Close(); err != nil {
		t.Fatal(err)
	}
	key, err := hkdf.Key(sha256.New, []byte(listSecret), []byte(ownerID), "user-data-encryption", 32)
	if err != nil {
		t.Fatal(err)
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		t.Fatal(err)
	}
	gcm, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		t.Fatal(err)
	}
	return gcm.Seal(nil, nil, buf.Bytes(), storedcodec.MultipartAAD(ownerID, id))
}

func TestStoredCodecAtomicPart(t *testing.T) {
	tail := sealTestPart(t, "[]")
	turn := `{"id":"one","text":"` + strings.Repeat("x", maxEncodedPart) + `","start":0,"end":1,"is_user":false}`
	one := sealTestPart(t, "["+turn+"]")
	for _, tc := range []struct {
		name       string
		part, tail []byte
		want       string
	}{
		{"single", one, tail, "ok"},
		{"multiple", sealTestPart(t, "["+turn+",{}]"), tail, "unavailable"},
		{"oversize", sealTestPart(t, "["+turn+strings.Repeat(" ", 512<<10)+"]"), tail, "unavailable"},
		{"large tail", tail, one, "unavailable"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			sum := sha256.Sum256(tc.part)
			fields := map[string]any{"transcript_segments": map[string]any{
				"format": multipartFormat, "conversation_id": "row", "body_codec": "owner_encrypted_binary_v2",
				"parts": []any{hex.EncodeToString(sum[:])}, "tail": tc.tail,
			}}
			got := storedcodec.Transcript(crypt.New(listSecret), ownerID, fields, func(map[string]any) ([]any, error) {
				return []any{tc.part}, nil
			})
			if string(got.Outcome) != tc.want || (tc.want == "ok" && len(got.Segments) != 1) {
				t.Fatalf("outcome %s with %d turns", got.Outcome, len(got.Segments))
			}
		})
	}
}

func TestAtomicPartListAndDetail(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	text := strings.Repeat("x", maxEncodedPart)
	part := sealTestPart(t, `[{"id":"one","text":"`+text+`","start":0,"end":1,"is_user":false}]`)
	f.capture("row", listNow.Add(-time.Hour), map[string]any{
		"data_protection_level": "standard", "transcript_segments_compressed": true,
		"transcript_segments": map[string]any{
			"format": multipartFormat, "conversation_id": "row", "body_codec": "owner_encrypted_binary_v2",
			"parts": []any{f.partKey(part)}, "tail": sealTestPart(t, "[]"),
		},
	})
	for route, res := range map[string]*httptest.ResponseRecorder{"list": f.poll(""), "detail": f.detail("row", poll)} {
		if res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"text":"`+text+`"`) {
			t.Errorf("%s missing atomic transcript, HTTP %d", route, res.Code)
		}
	}
}
