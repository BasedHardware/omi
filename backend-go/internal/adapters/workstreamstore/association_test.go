package workstreamstore

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/tiktoken-go/tokenizer/codec"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestEmbeddingRetryBudgets(t *testing.T) {
	var attempts, posts atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		posts.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer server.Close()
	client := server.Client()
	client.Transport = &http.Transport{DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
		if attempts.Add(1) == 1 {
			return nil, &net.OpError{Op: "dial", Err: errors.New("refused")}
		}
		return (&net.Dialer{}).DialContext(ctx, network, addr)
	}}
	s := Intents{Store: New(nil, clock.Fixed{}, nil), Index: &AssociationIndex{Gateway: client, GatewayURL: server.URL}}
	if s.embed(t.Context(), "test") != nil || attempts.Load() != 1 {
		t.Fatal("gateway query retried connection failure")
	}
	if s.embed(t.Context(), "test") != nil || posts.Load() != 3 {
		t.Fatalf("expected two HTTP retries, got %d dials and %d posts", attempts.Load(), posts.Load())
	}
}

// Serialize mergeable ranks in tiktoken's cache format and compare with
// the hash pinned in tiktoken_ext/openai_public.py (cl100k_base).
func TestCl100kVocabulary(t *testing.T) {
	h := sha256.New()
	enc := codec.NewCl100kBase()
	for rank := range uint(100256) {
		value, err := enc.Decode([]uint{rank})
		if err != nil {
			t.Fatal(err)
		}
		if _, err = fmt.Fprintf(h, "%s %d\n", base64.StdEncoding.EncodeToString([]byte(value)), rank); err != nil {
			t.Fatal(err)
		}
	}
	if fmt.Sprintf("%x", h.Sum(nil)) != "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7" {
		t.Fatal("unexpected cl100k ranks")
	}
	// Python encoding.encode_ordinary counts, including both sides of the cap.
	for _, tc := range []struct {
		piece         string
		repeat, count int
	}{
		{"🧭", 3900, 11700}, {"界", 3900, 3900}, {"🔜 hello 123\nǅ 字\t", 320, 3520}, {"a ", 8190, 8191}, {"a ", 8191, 8192},
	} {
		input := strings.Repeat(tc.piece, tc.repeat)
		if n, err := enc.Count(input); err != nil || n != tc.count {
			t.Fatalf("%q count %d, want %d (%v)", tc.piece, n, tc.count, err)
		}
		fit, err := gatewayInput(input)
		if err != nil {
			t.Fatal(err)
		}
		n, err := enc.Count(fit)
		if err != nil || n > embeddingLimit || !strings.HasPrefix(input, fit) || (fit == input) != (tc.count <= embeddingLimit) {
			t.Errorf("%q fit %d (%v)", tc.piece, n, err)
		}
	}
}

func TestEmbeddingRetryAfter(t *testing.T) {
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	response := &http.Response{Header: make(http.Header)}
	response.Header.Set("Retry-After", now.Add(5*time.Second).Format(http.TimeFormat))
	if embeddingBackoff(true, response, now, 0) != 5*time.Second {
		t.Error("retry date")
	}
	response.Header.Set("Retry-After-Ms", "1200")
	if embeddingBackoff(true, response, now, 1) != 1200*time.Millisecond {
		t.Error("millisecond delay")
	}
	response.Header.Set("Retry-After-Ms", "61000")
	if delay := embeddingBackoff(true, response, now, 1); delay < 750*time.Millisecond || delay > time.Second {
		t.Error("excessive delay", delay)
	}
	if delay := embeddingBackoff(false, response, now, 0); delay < 50*time.Millisecond || delay > 100*time.Millisecond {
		t.Error("gateway delay", delay)
	}
}
