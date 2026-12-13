package stagedtasks

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type resolutionStub struct {
	generation int64
	request    Resolution
	err        error
}

func (s *resolutionStub) ResolutionGeneration(context.Context, apix.Call) (int64, error) {
	return s.generation, nil
}

func (s *resolutionStub) Resolve(_ context.Context, _ apix.Call, request Resolution) (ResolutionReceipt, error) {
	s.request = request
	return ResolutionReceipt{
		ID: "receipt_example", ResolvedAt: time.Unix(1000, 123000000).UTC(), NewlyResolved: true,
	}, s.err
}

func TestResolutionRoutes(t *testing.T) {
	for _, action := range []struct {
		path   string
		status TerminalStatus
	}{{"reject", Rejected}, {"expire", Expired}} {
		t.Run(action.path, func(t *testing.T) {
			store := &resolutionStub{generation: 3}
			handler := resolutionHandler(t, store)
			response := sendResolution(t.Context(), handler, action.path, "3.0", `{"reason":"User reason"}`)
			if response.Code != http.StatusOK || store.request != (Resolution{
				CandidateID: "detail", Generation: 3, Status: action.status, Reason: "User reason",
			}) {
				t.Fatalf("resolution = %d %s, request %+v", response.Code, response.Body, store.request)
			}
			for _, field := range []string{
				`"status":"` + string(action.status) + `"`, `"newly_resolved":true`, `"task_id":null`,
				`"workstream_id":null`, `"creation_receipt":null`, `"resolved_at":"1970-01-01T00:16:40.123000Z"`,
			} {
				if !strings.Contains(response.Body.String(), field) {
					t.Errorf("receipt lacks %s: %s", field, response.Body)
				}
			}
		})
	}
}

func TestResolutionRequestRefusals(t *testing.T) {
	tests := []struct {
		name, header, body, detail string
		storeError                 error
		code                       int
	}{
		{name: "missing header", body: `{}`, code: 422, detail: `["header","X-Account-Generation"]`},
		{name: "negative generation", header: "-1", body: `{}`, code: 422, detail: "greater_than_equal"},
		{name: "malformed generation", header: "0x3", body: `{}`, code: 422, detail: "int_parsing"},
		{name: "missing body", header: "3", code: 422, detail: "Field required"},
		{name: "non-object body", header: "3", body: `[]`, code: 422, detail: "model_attributes_type"},
		{name: "invalid JSON", header: "3", body: `{"reason":}`, code: 422, detail: "json_invalid"},
		{name: "non-string reason", header: "3", body: `{"reason":7}`, code: 422, detail: "string_type"},
		{name: "long reason", header: "3", body: `{"reason":"` + strings.Repeat("é", 65) + `"}`, code: 422, detail: "string_too_long"},
		{name: "forbid extras", header: "3", body: `{"unexpected":true}`, code: 422, detail: "extra_forbidden"},
		{name: "generation above Firestore range", header: "9223372036854775808", body: `{}`, code: 409, detail: "Account generation mismatch"},
		{name: "precheck generation", header: "2", body: `{}`, code: 409, detail: "Account generation mismatch"},
		{name: "missing Candidate", header: "3", body: `{}`, code: 404, detail: "Candidate or task not found", storeError: ErrResolutionMissing},
		{name: "conflicting status", header: "3", body: `{}`, code: 409, detail: "Candidate already expired", storeError: ResolutionConflictError("Candidate already expired")},
		{name: "strict parse error", header: "3", body: `{}`, code: 500, storeError: errors.New("malformed workflow control")},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			store := &resolutionStub{generation: 3, err: test.storeError}
			response := sendResolution(t.Context(), resolutionHandler(t, store), "reject", test.header, test.body)
			if response.Code != test.code || !strings.Contains(response.Body.String(), test.detail) {
				t.Fatalf("response = %d %s; want %d containing %q", response.Code, response.Body, test.code, test.detail)
			}
			if test.storeError == nil && store.request.CandidateID != "" {
				t.Fatalf("request reached the mutation port: %+v", store.request)
			}
		})
	}
}

func resolutionHandler(t *testing.T, store ResolutionStore) http.Handler {
	t.Helper()
	unit, err := WithResolution(apix.Unit{Name: "staged-tasks"}, store)
	if err != nil {
		t.Fatal(err)
	}
	return apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
}

func sendResolution(ctx context.Context, handler http.Handler, action, generation, body string) *httptest.ResponseRecorder {
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, "/v1/candidates/detail/"+action, strings.NewReader(body))
	req.Header.Set("Authorization", apitest.Bearer("user-test"))
	if generation != "" {
		req.Header.Set(generationHeader, generation)
	}
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	return rec
}
