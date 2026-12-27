package workstreamstore

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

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
		if attempts.Add(1) <= 2 {
			return nil, &net.OpError{Op: "dial", Err: errors.New("refused")}
		}
		return (&net.Dialer{}).DialContext(ctx, network, addr)
	}}
	s := Intents{Store: New(nil, clock.Fixed{}, nil), Index: &AssociationIndex{Gateway: client, GatewayURL: server.URL}}
	if s.embed(t.Context(), "test") != nil || posts.Load() != 3 {
		t.Fatalf("expected two connection retries and two HTTP retries, got %d dials and %d posts", attempts.Load(), posts.Load())
	}
}
