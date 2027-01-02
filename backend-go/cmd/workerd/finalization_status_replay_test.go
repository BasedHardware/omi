package main

import (
	"errors"
	"log/slog"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestStatusOnlyFinalizationUsesTheQueue(t *testing.T) {
	t.Parallel()
	h := queuetest.OpenCopy(t, queueSchema, queuetest.Policy(), workerdKinds()...)
	cfg := config{statusAudience: "fixture", statusCaller: "fixture@example.invalid"}
	runtime, err := openFinalizationRuntime(t.Context(), t.Context(), cfg, h.Store, slog.Default(), prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	if runtime.docs != nil {
		t.Fatal("status-only runtime opened Firestore")
	}
	handler, ok := runtime.finalizationStatusHandler(cfg).(finalizationStatusEndpoint)
	if !ok {
		t.Fatal("status-only handler was not registered")
	}
	_, lookupErr := handler.lookup(t.Context(), finalization.Ref{Owner: "fixture", ID: "absent"}, 1)
	if !errors.Is(lookupErr, finalization.ErrStale) {
		t.Fatalf("missing queue job: %v", lookupErr)
	}
}
