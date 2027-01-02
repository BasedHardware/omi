package chatsessionstore

import (
	"context"
	"errors"
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
)

// TestFailedSignature pins both answers to a signer that fails: Python's blank thumbnail, and
// the counted refusal apid's desktop unit asks for. Neither reaches the shared URL cache.
func TestFailedSignature(t *testing.T) {
	t.Parallel()
	for name, signErr := range map[string]error{"error": errors.New("signBlob denied"), "empty URL": nil} {
		for _, refuse := range []bool{false, true} {
			refused := 0
			cache := &replayCache{}
			thumbs := &Thumbnails{Bucket: "omi-chat-files-test", Cache: cache, RefuseFailed: refuse, Refused: func() { refused++ },
				Sign: func(context.Context, string, string) (string, error) { return "", signErr }}
			got, err := thumbs.sign(t.Context(), owner, owner+"/synthetic.png")
			if got != "" || len(cache.puts) != 0 {
				t.Fatalf("%s: thumbnail = %q, cache writes %v", name, got, cache.puts)
			}
			if !refuse {
				if err != nil || refused != 0 {
					t.Fatalf("%s: degraded = %v, %d refusals", name, err, refused)
				}
				continue
			}
			statusIs(t, err, http.StatusServiceUnavailable, chatsessions.ThumbnailUnsigned)
			if refused != 1 {
				t.Fatalf("%s: refusals counted = %d", name, refused)
			}
		}
	}
}
