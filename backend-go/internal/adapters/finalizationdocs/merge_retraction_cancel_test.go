package finalizationdocs

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestMergeRetractionCancelIsNotSentinel(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
		if _, err := w.Write([]byte(`{"status":"retracted"}`)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := httpx.New(server.URL, 1, time.Second, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	retractor := HTTPMergeRetraction{Client: client, Bearer: func(context.Context) (string, error) { return "tok", nil }}
	claim := finalization.MergeJob{ID: "job", Owner: "owner", Sources: []string{"src"}, Generation: 1, Epoch: 1}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	err = retractor.Retract(ctx, queuetest.Admitting(t, "owner"), claim, "src")
	if !errors.Is(err, context.Canceled) || errors.Is(err, errMergeRetraction) {
		t.Fatalf("cancel = %v", err)
	}
}

func TestMergeRetractionStatusKeepsSentinelAndStatus(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	t.Cleanup(server.Close)
	client, err := httpx.New(server.URL, 1, time.Second, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	retractor := HTTPMergeRetraction{Client: client, Bearer: func(context.Context) (string, error) { return "tok", nil }}
	claim := finalization.MergeJob{ID: "job", Owner: "owner", Sources: []string{"src"}, Generation: 1, Epoch: 1}
	err = retractor.Retract(t.Context(), queuetest.Admitting(t, "owner"), claim, "src")
	if !errors.Is(err, errMergeRetraction) || !strings.Contains(err.Error(), "500") {
		t.Fatalf("status error = %v", err)
	}
}
