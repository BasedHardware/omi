package supportadminstore_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	testKey = "synthetic-admin-key-32-bytes"
	owner   = "target-test"
	caseRef = "FU-ABC012345678"
	ticket  = "123456ABCDEF"
)

type backends struct {
	steps         []string
	auditFailure  bool
	finishFailure bool
	deleting      bool
	owner         string
	start         supportadmin.AuditStart
	finish        supportadmin.AuditFinish
	legacy        supportadmin.LegacyAudit
	window        supportadmin.Window
	cap           int
	role          bool
	roleFailure   bool
	noAdmin       bool
}

func (p *backends) step(step string) { p.steps = append(p.steps, step) }

func (p *backends) Start(_ context.Context, _ apix.Call, start supportadmin.AuditStart) (string, error) {
	p.step("audit started")
	p.start = start
	if p.auditFailure {
		return "", errors.New("audit write failed")
	}
	return "audit-123", nil
}

func (p *backends) Finish(_ context.Context, _ apix.Call, _ string, finish supportadmin.AuditFinish) error {
	p.step("audit finished")
	p.finish = finish
	if p.finishFailure {
		return errors.New("audit finish failed")
	}
	return nil
}

func (p *backends) Legacy(_ context.Context, _ apix.Call, row supportadmin.LegacyAudit) error {
	p.step("legacy audit")
	p.legacy = row
	return nil
}

func (p *backends) ReadTarget(context.Context, apix.Call, supportadmin.TargetUID) (supportadmin.TargetState, error) {
	p.step("target fence")
	return supportadmin.TargetState{DeletionBlocks: p.deleting, UserExists: true, OnDataPlane: true}, nil
}

func (p *backends) VerifySupportToken(_ context.Context, token string) (string, error) {
	if token == "support-token" {
		return "supporter", nil
	}
	return "", errors.New("test token invalid")
}

func (p *backends) VerifyUnrevokedAdminToken(_ context.Context, token string) (string, error) {
	switch token {
	case "assertion":
		return "operator", nil
	case "other-admin":
		return "other", nil
	default:
		return "", errors.New("test token revoked")
	}
}

func (p *backends) SupportAccess(context.Context, string, time.Time) (bool, error) {
	if p.roleFailure {
		return false, errors.New("test role unavailable")
	}
	return p.role, nil
}

func (p *backends) IsAdmin(context.Context, string) (bool, error) { return !p.noAdmin, nil }

func (p *backends) ResolveEmail(context.Context, apix.Call, string) (string, error) {
	p.step("resolve email")
	return p.owner, nil
}

func (p *backends) ReadAccount(context.Context, apix.Call, supportadmin.TargetUID, time.Time) (supportadmin.AccountUsage, error) {
	p.step("read account")
	limit := int64(100)
	return supportadmin.AccountUsage{Plan: "free", TranscriptionUsed: 42, TranscriptionLimit: &limit}, nil
}

func (p *backends) ReadWindow(_ context.Context, _ apix.Call, _ supportadmin.TargetUID, w supportadmin.Window, limit int) ([]supportadmin.ConversationMetadata, error) {
	p.step("metadata window")
	p.window, p.cap = w, limit
	docs := make([]supportadmin.ConversationMetadata, 51)
	for i := range docs {
		docs[i] = supportadmin.ConversationMetadata{ID: "conversation", StartedAt: w.From, Status: "completed"}
	}
	return docs, nil
}

func (p *backends) Flagged(context.Context, apix.Call, string, int) ([]map[string]any, error) {
	p.step("flagged")
	return []map[string]any{{"uid": owner, "stage": "warning", "private_field": "off-limits"}}, nil
}

func (p *backends) State(context.Context, apix.Call, supportadmin.TargetUID) (supportadmin.FairState, error) {
	p.step("fair-use state")
	return supportadmin.FairState{Fields: map[string]any{"stage": "restrict"}, Version: time.Unix(1, 0)}, nil
}

func (p *backends) Events(context.Context, apix.Call, supportadmin.TargetUID) ([]map[string]any, error) {
	p.step("fair-use evidence")
	return []map[string]any{{"case_ref": caseRef, "private_field": "off-limits"}}, nil
}

func (p *backends) FindCase(context.Context, apix.Call, string) (supportadmin.CaseLocator, error) {
	p.step("locate case owner")
	return supportadmin.CaseLocator{Owner: p.owner, EventID: "case-event"}, nil
}

func (p *backends) CaseEvent(context.Context, apix.Call, supportadmin.TargetUID, string, string, bool) (map[string]any, error) {
	p.step("read case")
	return map[string]any{"case_ref": caseRef, "classifier": map[string]any{"misuse_score": 0.9, "secret": "off-limits"}}, nil
}

func (p *backends) Normalize(_ context.Context, _ apix.Call, _ supportadmin.TargetUID, _ supportadmin.FairState, patch map[string]any) (supportadmin.FairState, bool, error) {
	p.step("fenced expiry")
	return supportadmin.FairState{Fields: patch}, true, nil
}

func (p *backends) Speech(context.Context, apix.Call, supportadmin.TargetUID) supportadmin.Speech {
	return supportadmin.Speech{Daily: 3600000, ThreeDay: 7200000, Weekly: 10800000}
}

func (p *backends) DGBudget(context.Context, apix.Call, supportadmin.TargetUID) (int64, bool) {
	return 10, true
}

func (p *backends) Invalidate(context.Context, apix.Call, supportadmin.TargetUID) error {
	p.step("invalidate cache")
	return nil
}

func (p *backends) ReportDates(context.Context, apix.Call, int) ([]string, error) {
	return []string{"2026-12-10"}, nil
}

func (p *backends) Report(context.Context, apix.Call, string) (map[string]any, error) {
	return map[string]any{"date": "2026-12-10", "total_negative": 2, "text": "off-limits", "entries": []any{
		map[string]any{"event": map[string]any{"uid": owner, "comment": "permitted comment"}, "context": map[string]any{
			"turns": []any{map[string]any{"message_id": "turn", "text": "off-limits"}},
		}},
	}}, nil
}

func (p *backends) EventOwner(context.Context, apix.Call, string) (string, error) {
	p.step("locate feedback owner")
	return p.owner, nil
}

func (p *backends) FeedbackContext(context.Context, apix.Call, supportadmin.TargetUID, supportadmin.ContextQuery) (supportadmin.FeedbackContext, error) {
	p.step("decrypt chat")
	return supportadmin.FeedbackContext{EventID: "event", Turns: []supportadmin.ContextTurn{{Text: "staged chat fixture"}}}, nil
}

func (p *backends) TicketOwner(context.Context, apix.Call, string) (string, error) {
	p.step("locate ticket owner")
	return p.owner, nil
}

func (p *backends) Bundle(context.Context, apix.Call, supportadmin.TargetUID, string) (map[string]any, error) {
	p.step("fetch bundle")
	return map[string]any{"schema_version": 3}, nil
}

func (p *backends) ChunkPage(context.Context, apix.Call, supportadmin.TargetUID, supportadmin.ChunkQuery, time.Time) (supportadmin.ChunkPage, error) {
	p.step("read chunk page")
	return supportadmin.ChunkPage{Report: map[string]any{"chunks": []any{map[string]any{
		"state": "synced", "receipt": "bp_" + strings.Repeat("a", 64), "arbitrary": "off-limits",
	}}}}, nil
}

func (p *backends) Evidence(_ context.Context, _ apix.Call, _ supportadmin.TargetUID, receipts []string) (map[string]supportadmin.SyncEvidence, error) {
	p.step("read ledger evidence")
	stamp := int64(1000)
	return map[string]supportadmin.SyncEvidence{receipts[0]: {AcceptedMS: &stamp}}, nil
}

func staged(t *testing.T, p *backends, key string, limiter apix.Limiter) (http.Handler, apix.Unit) {
	t.Helper()
	c := clock.Fixed{T: time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)}
	identity, err := supportadminstore.NewIdentity(key, "fixture", p, p, c)
	if err != nil {
		t.Fatal(err)
	}
	unit := supportadmin.Unit(supportadmin.Config{AdminConfigured: identity.AdminConfigured(), FairUseEnabled: true,
		DecayEnabled: true, QuietPeriod: 7 * 24 * time.Hour, DailyMS: 3600000, DGBudgetMS: 100},
		supportadmin.Ports{Identity: identity, Audit: p, Targets: p, Directory: p, Accounts: p, Conversations: p,
			FairUse: p, Expiry: p, Meter: p, Feedback: p, Chat: p, Diagnostics: p, Chunks: p, Ledger: p, Clock: c})
	kit := apitest.Open(t, unit, apitest.Deps{Auth: identity.Authenticators(), Gate: apitest.OpenGate{}, Limiter: limiter, Clock: c})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		kit.Handler().ServeHTTP(w, r.WithContext(identity.Bind(r.Context())))
	}), unit
}

func send(t *testing.T, h http.Handler, method, path, body string, headers map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	for name, value := range headers {
		req.Header.Set(name, value)
	}
	res := httptest.NewRecorder()
	h.ServeHTTP(res, req)
	return res
}

func adminHeaders() map[string]string {
	return map[string]string{"X-Admin-Key": testKey, "X-Admin-User": "operator", "X-Admin-Assertion": "assertion",
		"X-Support-Ticket": "fixture-42", "X-Support-Reason": "Read%20one%20record"}
}

func supportHeaders() map[string]string {
	return map[string]string{"Authorization": "Bearer support-token", "X-Support-Ticket": "fixture-42", "X-Support-Reason": "Diagnose%20sync"}
}

func TestStoredOwnersAreFencedBeforeContent(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ path, locate, fetch string }{
		{"/v1/admin/fair-use/case/" + caseRef, "locate case owner", "read case"},
		{"/v1/admin/feedback/events/event/context", "locate feedback owner", "decrypt chat"},
		{"/v1/admin/device-diagnostics/" + ticket, "locate ticket owner", "fetch bundle"},
	} {
		t.Run(c.locate, func(t *testing.T) {
			t.Parallel()
			for _, blocked := range []bool{true, false} {
				p := &backends{owner: owner, deleting: blocked}
				h, _ := staged(t, p, testKey, apitest.Unlimited{})
				res := send(t, h, "GET", c.path, "", adminHeaders())
				want := []string{"audit started", c.locate, "target fence"}
				status := 409
				if !blocked {
					want = append(want, c.fetch)
					status = 200
				}
				want = append(want, "audit finished")
				if res.Code != status || !slices.Equal(p.steps, want) ||
					p.start.Target.String() != "" || p.finish.Target.String() != owner || p.finish.Status != status {
					t.Fatalf("code=%d body=%s steps=%v started=%v finished=%v", res.Code, res.Body, p.steps, p.start, p.finish)
				}
			}
		})
	}
}

func TestPublicCaseFenceControlsExpiryAndOmitsOwner(t *testing.T) {
	t.Parallel()
	for _, deleting := range []bool{true, false} {
		p := &backends{owner: owner, deleting: deleting}
		h, _ := staged(t, p, testKey, apitest.Unlimited{})
		res := send(t, h, "GET", "/v1/fair-use/case/"+caseRef+"/status", "", nil)
		want := []string{"locate case owner", "target fence", "read case", "fair-use state"}
		stage := "restrict"
		if !deleting {
			want = append(want, "fenced expiry", "invalidate cache")
			stage = "throttle"
		}
		if res.Code != 200 || !slices.Equal(p.steps, want) || strings.Contains(res.Body.String(), owner) ||
			!strings.Contains(res.Body.String(), `"stage":"`+stage+`"`) {
			t.Fatalf("public response %d %s, steps %v", res.Code, res.Body, p.steps)
		}
	}
}

func TestAuditFailuresAndUnresolvedOwners(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name, owner, detail string
		start, finish       bool
		status              int
		steps               []string
	}{
		{"unavailable", owner, "support_audit_unavailable", true, false, 503, []string{"audit started"}},
		{"finish failed", owner, "audit-123", false, true, 500, []string{"audit started", "locate feedback owner", "target fence", "decrypt chat", "audit finished"}},
		{"invalid owner", "a/b", "No feedback event", false, false, 404, []string{"audit started", "locate feedback owner", "audit finished"}},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			p := &backends{owner: c.owner, auditFailure: c.start, finishFailure: c.finish}
			h, _ := staged(t, p, testKey, apitest.Unlimited{})
			res := send(t, h, "GET", "/v1/admin/feedback/events/event/context", "", adminHeaders())
			if res.Code != c.status || !strings.Contains(res.Body.String(), c.detail) || !slices.Equal(p.steps, c.steps) ||
				strings.Contains(res.Body.String(), "staged chat fixture") {
				t.Fatalf("response %d %s, steps %v", res.Code, res.Body, p.steps)
			}
			if c.name == "invalid owner" && p.finish.Target.String() != "" {
				t.Fatalf("unresolved target populated: %v", p.finish)
			}
		})
	}
}

func TestOperatorRefusals(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ name, header, value, path, detail string }{
		{"supportadmin-missing-key", "X-Admin-Key", "", "flagged", "Invalid admin key"},
		{"wrong key", "X-Admin-Key", "wrong", "flagged", "Invalid admin key"},
		{"oversized key", "X-Admin-Key", strings.Repeat("x", 1025), "flagged", "Invalid admin key"},
		{"supportadmin-operator-required", "X-Admin-User", "", "flagged", "operator_required"},
		{"anonymous actor", "X-Admin-User", "unattributed", "flagged", "operator_required"},
		{"redacted actor", "X-Admin-User", "person@example.test", "flagged", "operator_required"},
		{"oversized actor", "X-Admin-User", strings.Repeat("é", 33), "flagged", "operator_required"},
		{"wrong actor", "X-Admin-Assertion", "other-admin", "user/" + owner, "operator_verification_required"},
		{"revoked assertion", "X-Admin-Assertion", "revoked", "user/" + owner, "operator_verification_required"},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			p := &backends{owner: owner}
			h, _ := staged(t, p, testKey, apitest.Unlimited{})
			headers := adminHeaders()
			headers[c.header] = c.value
			res := send(t, h, "GET", "/v1/admin/fair-use/"+c.path, "", headers)
			if res.Code != 403 || res.Body.String() != "{\"detail\":\""+c.detail+"\"}" || len(p.steps) != 0 {
				t.Fatalf("response %d %q, steps %v", res.Code, res.Body, p.steps)
			}
		})
	}
}

func TestSupportRoleCheckedPerRequest(t *testing.T) {
	t.Parallel()
	p := &backends{owner: owner, role: true}
	h, _ := staged(t, p, testKey, apitest.Unlimited{})
	path := "/v1/support/lookup?email=OWNER%40EXAMPLE.TEST"
	res := send(t, h, "GET", path, "", supportHeaders())
	if res.Code != 200 || !strings.Contains(res.Body.String(), `"email":"owner@example.test"`) ||
		p.finish.Target.String() != owner || p.legacy.ActorUID != "supporter" || p.legacy.Action != "lookup" {
		t.Fatalf("lookup %d %s, finish %+v, legacy %+v", res.Code, res.Body, p.finish, p.legacy)
	}
	p.role, p.steps = false, nil
	res = send(t, h, "GET", path, "", supportHeaders())
	if res.Code != 403 || !strings.Contains(res.Body.String(), "Support access denied") || len(p.steps) != 0 {
		t.Fatalf("after revocation %d %s steps %v", res.Code, res.Body, p.steps)
	}
	p.roleFailure = true
	if res := send(t, h, "GET", path, "", supportHeaders()); res.Code != 503 {
		t.Fatalf("role outage response %d %s", res.Code, res.Body)
	}
	if res := send(t, h, "GET", path, "", adminHeaders()); res.Code != 401 {
		t.Fatalf("admin fallback response %d %s", res.Code, res.Body)
	}
}

func TestSliceOneRouteInventoryAndProjections(t *testing.T) {
	t.Parallel()
	p := &backends{owner: owner, role: true}
	h, unit := staged(t, p, testKey, apitest.Unlimited{})
	if len(unit.Routes) != 12 {
		t.Fatalf("mounted %d draft routes", len(unit.Routes))
	}
	for _, c := range []struct {
		method, path, body, marker string
		headers                    map[string]string
	}{
		{"GET", "/v1/support/trace?email=a%40b.test&from=2026-12-01T00:00:00Z&to=2026-12-08T00:00:00Z", "", `"truncated":true`, supportHeaders()},
		{"GET", "/v1/admin/fair-use/flagged", "", `"stage":"warning"`, adminHeaders()},
		{"GET", "/v1/admin/fair-use/user/" + owner, "", `"current_speech_ms"`, adminHeaders()},
		{"GET", "/v1/admin/feedback/reports", "", `"dates":["2026-12-10"]`, adminHeaders()},
		{"GET", "/v1/admin/feedback/reports/2026-12-10", "", `"comment":"permitted comment"`, adminHeaders()},
		{"GET", "/v1/fair-use/status", "", `"daily_hours":1`, map[string]string{"Authorization": apitest.Bearer(owner)}},
		{"POST", "/v1/admin/chunk-diagnostics/lookup", `{"uid":"target-test","window":1}`, `"server":{"accepted_ms":1000}`, adminHeaders()},
	} {
		res := send(t, h, c.method, c.path, c.body, c.headers)
		if res.Code != 200 || !strings.Contains(res.Body.String(), c.marker) || strings.Contains(res.Body.String(), "off-limits") ||
			strings.Contains(res.Body.String(), `"receipt"`) {
			t.Errorf("%s: %d %s", c.path, res.Code, res.Body)
		}
	}
	if p.cap != 51 || p.window.To.Sub(p.window.From) != 7*24*time.Hour {
		t.Fatalf("trace window: %+v, limit %d", p.window, p.cap)
	}
	for _, path := range []string{"/v1/admin/fair-use/user/" + owner + "/reset", "/v1/admin/feedback/reports/generate-yesterday", "/v1/mobile/device-diagnostics", "/v1/mobile/chunk-diagnostics"} {
		if res := send(t, h, "POST", path, "{}", adminHeaders()); res.Code != 404 && res.Code != 405 {
			t.Errorf("Slice 2 route %s unexpectedly served: %d", path, res.Code)
		}
	}
	_, disabled := staged(t, p, "short", apitest.Unlimited{})
	for _, r := range disabled.Routes {
		if slices.Contains(r.Policy.Auth, apix.AuthAdminKey) {
			t.Errorf("short key mounted %s", r.Pattern)
		}
	}
}

func TestChunkUIDBoundsAndTicket(t *testing.T) {
	t.Parallel()
	p := &backends{owner: owner, noAdmin: false}
	h, _ := staged(t, p, testKey, apitest.Unlimited{})
	for _, uid := range []string{"", "a.b", "a/b", "é", strings.Repeat("a", 129), "a b"} {
		raw, err := json.Marshal(map[string]any{"uid": uid, "window": 1})
		if err != nil {
			t.Fatal(err)
		}
		res := send(t, h, "POST", "/v1/admin/chunk-diagnostics/lookup", string(raw), adminHeaders())
		if res.Code != 422 || len(p.steps) != 0 {
			t.Fatalf("invalid uid: %d %s, %v", res.Code, res.Body, p.steps)
		}
	}
	headers := adminHeaders()
	delete(headers, "X-Support-Ticket")
	res := send(t, h, "GET", "/v1/admin/fair-use/user/"+owner, "", headers)
	if res.Code != 422 || !bytes.Contains(res.Body.Bytes(), []byte("X-Support-Ticket is required")) || len(p.steps) != 0 {
		t.Fatalf("ticket gate: %d %s, %v", res.Code, res.Body, p.steps)
	}
}

type countedLimit struct {
	count  int64
	key    string
	policy apix.RateLimit
	fail   bool
}

func (c *countedLimit) Take(_ context.Context, policy apix.RateLimit, key string) (apix.Count, error) {
	c.policy, c.key = policy, key
	if c.fail {
		return apix.Count{}, errors.New("limiter unavailable")
	}
	c.count++
	return apix.Count{Current: c.count, Max: int64(policy.Max), TTLSeconds: 60}, nil
}

func TestPublicCaseIPLimitAndOutage(t *testing.T) {
	t.Parallel()
	limit := &countedLimit{}
	p := &backends{owner: owner, deleting: true}
	h, _ := staged(t, p, testKey, limit)
	for i := range 11 {
		res := send(t, h, "GET", "/v1/fair-use/case/"+caseRef+"/status", "", nil)
		status := 200
		if i == 10 {
			status = 429
		}
		if res.Code != status {
			t.Fatalf("request %d gave %d %s, want %d", i+1, res.Code, res.Body, status)
		}
	}
	if len(p.steps) != 40 || limit.key != "192.0.2.1" || limit.policy.Name != "fair_use_case_status" ||
		limit.policy.Window != time.Minute || limit.policy.Subject != apix.SubjectIP {
		t.Fatalf("limit %v, key %q, store operations %v", limit.policy, limit.key, p.steps)
	}
	limit.fail = true
	if res := send(t, h, "GET", "/v1/fair-use/case/"+caseRef+"/status", "", nil); res.Code != 200 {
		t.Fatalf("limit outage %d %s", res.Code, res.Body)
	}
}
