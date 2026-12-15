package cloudhttp

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestBounds(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/wait":
			<-r.Context().Done()
		case "/redirect":
			http.Redirect(w, r, "/large", http.StatusFound)
		default:
			http.Error(w, "long", http.StatusBadRequest)
		}
	}))
	defer server.Close()
	client, err := New(Config{server.Client(), server.URL, time.Second})
	if err != nil {
		t.Fatal(err)
	}
	if _, err = client.Do(t.Context(), Request{Path: "/large", Limit: 4}); !errors.Is(err, ErrLimit) {
		t.Fatal(err)
	}
	if _, err = client.Do(t.Context(), Request{Path: "/redirect", Limit: 1024}); !Status(err, http.StatusFound) {
		t.Fatal(err)
	}
	if _, err = client.Do(t.Context(), Request{Path: "/wait"}); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal(err)
	}
}
