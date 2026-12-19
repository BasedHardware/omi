package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func reportReplayStatus(t *testing.T, family *finalization.Service, intent finalization.Intent, phase string) {
	t.Helper()
	body := fmt.Sprintf(`{"owner":%q,"conversation":%q,"job":%q,"revision":%d}`,
		intent.Ref.Owner, intent.Ref.ID, intent.JobID, intent.Revision)
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, finalizationStatusPath, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer replay-only")
	rec := httptest.NewRecorder()
	handler := finalizationStatusEndpoint{
		audience: "fixture", caller: "fixture", lookup: family.Status,
		slots: make(chan struct{}, finalizationStatusReaders),
		validate: func(_ context.Context, token, audience string) (*idtoken.Payload, error) {
			if token != "replay-only" || audience != "fixture" {
				t.Fatal("invalid fixture authorization")
			}
			return &idtoken.Payload{Issuer: "accounts.google.com", Claims: map[string]any{
				"email": "fixture", "email_verified": true,
			}}, nil
		},
	}
	requestWithoutToken := req.Clone(t.Context())
	requestWithoutToken.Header.Del("Authorization")
	handler.ServeHTTP(rec, requestWithoutToken)
	if rec.Code != http.StatusForbidden {
		t.Fatalf("unauthenticated status request returned %d", rec.Code)
	}
	rec = httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("private finalization status returned %d", rec.Code)
	}
	fmt.Printf("FINALIZATION_STATUS_%s=%s\n", phase, strings.TrimSpace(rec.Body.String()))
}

func TestStatusOnlyFinalizationUsesTheQueue(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy(), workerdKinds()...)
	cfg := config{statusAudience: "fixture", statusCaller: "fixture@example.invalid"}
	runtime, err := openFinalizationRuntime(t.Context(), t.Context(), cfg, h.Store, slog.Default())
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
