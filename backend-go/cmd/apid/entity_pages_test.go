package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestEntityPagesRefuseAudienceOverride(t *testing.T) {
	t.Setenv("REVIEW_SURFACE_MODE", "on")
	for _, value := range []string{"", "0", "25", "100", "abc"} {
		t.Setenv("DREAM_AGENT_PAID_PERCENT", value)
		unit, err := new(batch).entityPages()
		if err != nil {
			t.Fatal(err)
		}
		kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/entities/person:a/page", nil)
		req.Header.Set("Authorization", apitest.Bearer("uid-test-page"))
		got := httptest.NewRecorder()
		kit.Handler().ServeHTTP(got, req)
		if got.Code != http.StatusServiceUnavailable {
			t.Errorf("override %q: got %d, want 503", value, got.Code)
		}
	}
}

func TestReviewReadsOpenLoopsSwitchPerRequest(t *testing.T) {
	t.Setenv("REVIEW_SURFACE_MODE", "on")
	t.Setenv("OPEN_LOOPS_ENABLED", "on")
	unit, err := new(batch).review()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, value := range []string{"0", " NO ", "False", "off"} {
		t.Setenv("OPEN_LOOPS_ENABLED", value)
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/review/open-loops", nil)
		req.Header.Set("Authorization", apitest.Bearer("uid-test-loop"))
		got := httptest.NewRecorder()
		kit.Handler().ServeHTTP(got, req)
		if got.Code != http.StatusOK {
			t.Errorf("switch %q: got %d, want 200", value, got.Code)
		}
	}
}

func TestEntityRequestBudget(t *testing.T) {
	t.Setenv("OMI_LIST_READ_BUDGET_SECONDS", "30")
	b := batch{docs: docstoretest.Open(t).Store}
	reader := b.entityReader()
	var deadline time.Time
	reader.HistoryPayload = func(ctx context.Context, _ apix.Call) (string, bool) {
		deadline, _ = ctx.Deadline()
		return "", false
	}
	call := apitest.CallForTest(t, "uid-test-page")
	start := time.Now()
	_, _, err := reader.EntityPage(t.Context(), call, "person:missing", "", "")
	if deadline.Before(start.Add(30*time.Second)) || deadline.After(time.Now().Add(30*time.Second)) {
		t.Fatalf("page deadline relative to start = %v, want 30s override (err=%v)", deadline.Sub(start), err)
	}
}
