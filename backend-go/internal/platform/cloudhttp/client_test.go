package cloudhttp

import (
	"context"
	"errors"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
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
	data, err := client.Do(t.Context(), Request{Path: "/large", Limit: math.MaxInt64})
	if !Status(err, http.StatusBadRequest) || string(data) != "long\n" {
		t.Fatalf("maximum limit: %q, %v", data, err)
	}
	if _, err = client.Do(t.Context(), Request{Path: "/redirect", Limit: 1024}); !Status(err, http.StatusFound) {
		t.Fatal(err)
	}
	client.timeout = 50 * time.Millisecond
	if _, err = client.Do(t.Context(), Request{Path: "/wait"}); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal(err)
	}
}

type receiptTransport struct{ pool *pgxpool.Pool }

type receiptBody struct{ io.Reader }

func (receiptBody) Close() error { return context.Canceled }

func (tr receiptTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	if err := r.Body.Close(); err != nil {
		return nil, err
	}
	tag, err := tr.pool.Exec(r.Context(), "INSERT INTO receipts VALUES (1) ON CONFLICT DO NOTHING")
	if err != nil {
		return nil, err
	}
	code := http.StatusCreated
	if tag.RowsAffected() == 0 {
		code = http.StatusConflict
	}
	return &http.Response{StatusCode: code, Body: receiptBody{strings.NewReader("receipt")}}, nil
}

func TestCompletedPostSurvivesResponseCloseFailure(t *testing.T) {
	t.Parallel()
	pool, err := pgxpool.New(t.Context(), pgtest.New(t))
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	if _, err = pool.Exec(t.Context(), "CREATE TABLE receipts (id int PRIMARY KEY)"); err != nil {
		t.Fatal(err)
	}
	client, err := New(Config{&http.Client{Transport: receiptTransport{pool}}, "http://127.0.0.1", 5 * time.Second})
	if err != nil {
		t.Fatal(err)
	}
	req := Request{Method: http.MethodPost, Body: []byte("create"), Limit: 7}
	if data, err := client.Do(t.Context(), req); err != nil || string(data) != "receipt" {
		t.Errorf("committed post: %q, %v", data, err)
	}
	req.Limit = math.MaxInt64
	if data, err := client.Do(t.Context(), req); !Status(err, http.StatusConflict) || string(data) != "receipt" {
		t.Errorf("duplicate post: %q, %v", data, err)
	}
}
