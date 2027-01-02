package githubreleases

import (
	"context"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestInstallerProgress(t *testing.T) {
	// The transfer exceeds the read timeout but every read makes progress.
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		for range 4 {
			if _, err := w.Write([]byte("data")); err != nil {
				return
			}
			if err := http.NewResponseController(w).Flush(); err != nil {
				return
			}
			time.Sleep(60 * time.Millisecond)
		}
	}))
	defer s.Close()
	tr := candidateTransport(200 * time.Millisecond)
	tr.ResponseHeaderTimeout = 5 * time.Second
	c := NewCandidates("test", nil, tr)
	body := c.open(t.Context(), s.URL+"/Omi.zip")
	if body == nil {
		t.Fatal("installer unavailable")
	}
	n, err := io.Copy(io.Discard, body)
	if closeErr := body.Close(); err != nil || closeErr != nil || n != 16 {
		t.Fatalf("downloaded %d: %v, %v", n, err, closeErr)
	}

	t.Run("gap exceeds idle deadline", func(t *testing.T) {
		slow := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if _, err := w.Write([]byte("data")); err != nil {
				return
			}
			if err := http.NewResponseController(w).Flush(); err != nil {
				return
			}
			select {
			case <-time.After(250 * time.Millisecond):
			case <-r.Context().Done():
			}
		}))
		defer slow.Close()
		tr := candidateTransport(80 * time.Millisecond)
		tr.ResponseHeaderTimeout = 5 * time.Second
		c := NewCandidates("test", nil, tr)
		body := c.open(t.Context(), slow.URL+"/Omi.zip")
		if body == nil {
			t.Fatal("installer unavailable")
		}
		n, err := io.Copy(io.Discard, body)
		timeout, ok := errors.AsType[net.Error](err)
		if closeErr := body.Close(); closeErr != nil || !ok || !timeout.Timeout() {
			t.Fatalf("expected idle timeout after %d bytes: %v, close: %v", n, err, closeErr)
		}
	})
}

func TestInstallerStalledRead(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if err := http.NewResponseController(w).Flush(); err != nil {
			return
		}
		<-r.Context().Done()
	}))
	defer s.Close()
	c := NewCandidates("test", nil, candidateTransport(500*time.Millisecond))
	if defaultTimeout != 15*time.Second || c.client.Timeout != 10*time.Minute {
		t.Fatal("unexpected transfer bounds")
	}
	ctx, stop := context.WithTimeout(t.Context(), 5*time.Second)
	defer stop()
	body := c.open(ctx, s.URL+"/omi.dmg")
	if body == nil {
		t.Fatal("missing installer body")
	}
	_, err := body.Read(make([]byte, 1))
	timeout, ok := errors.AsType[net.Error](err)
	if closeErr := body.Close(); closeErr != nil || !ok || !timeout.Timeout() || ctx.Err() != nil {
		t.Fatalf("stalled read: %v close: %v parent: %v", err, closeErr, ctx.Err())
	}
}
