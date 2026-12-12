package adminopstailstore_test

import (
	"context"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type remote struct{}

func (remote) Authenticate(_ context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if in.Header("Authorization") != class.String() {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "refused"}
	}
	p := apix.Principal{Class: class, RateKey: "test-operator", Scopes: []string{in.Header("X-Test-Scope")}}
	if class == apix.AuthFirebaseUser {
		p.Tenant = "fixture-owner"
	}
	return p, nil
}
func (remote) Feedback(_ context.Context, _ apix.Call, d time.Time) (api.Feedback, error) {
	return api.Feedback{Date: d.Format(time.DateOnly)}, nil
}
func (remote) Lifecycle(context.Context, apix.Call, api.Lifecycle) (api.Counts, error) {
	return api.Counts{Created: 1, Existing: 2, Skipped: 3}, nil
}
func (remote) Canary(context.Context, apix.Call) (api.Object, error) {
	return api.Object{"canary": true}, nil
}
func (remote) Drain(context.Context, apix.Call, api.Tick) ([]string, error) {
	return []string{"complete", "complete", "failed", "other"}, nil
}
func (remote) ReviewSweep(context.Context, apix.Call) (api.Object, error) {
	return api.Object{"review": true}, nil
}
func (remote) Retry(context.Context, apix.Call) (api.Object, error) {
	return api.Object{"retry": true}, nil
}
func (remote) NonActive(_ context.Context, _ apix.Call, _, _ string, s []string) (api.Object, error) {
	return api.Object{"sources": s}, nil
}
func (remote) OwnerRuns(_ context.Context, _ apix.Call, n int) (api.Object, error) {
	return api.Object{"limit": n}, nil
}
func (remote) Census(context.Context, apix.Call, float64, float64) (api.Object, error) {
	return api.Object{"total": 0}, nil
}
func (remote) Explain(_ context.Context, _ apix.Call, _, id string) (api.Object, error) {
	return api.Object{"conversation": id}, nil
}
func (remote) Submit(_ context.Context, _ apix.Call, s api.Submission) (api.Object, error) {
	return api.Object{"version": s.Version}, nil
}
func (remote) Enrolled(_ context.Context, _ apix.Call, platform string) (bool, error) {
	return platform == "ios", nil
}
func (remote) RetentionReady(context.Context, apix.Call) error           { return nil }
func (remote) Upload(context.Context, apix.Call, []byte) (string, error) { return "0123456789AB", nil }
func (remote) Export(_ context.Context, _ apix.Call, _ api.Action, o api.ExportOptions) (api.Object, error) {
	return api.Object{"days": o.Days}, nil
}
func (remote) Resolve(_ context.Context, _ apix.Call, email string) (string, error) {
	if email == "test@example.org" {
		return "fixture-owner", nil
	}
	return "", nil
}
func (remote) Dossier(context.Context, apix.Call, string) (api.Object, error) {
	return api.Object{"exists": true}, nil
}
func (remote) Section(context.Context, apix.Call, string, string) (api.Object, error) {
	return api.Object{}, nil
}
func (remote) Trace(_ context.Context, _ apix.Call, _ string, _, _ time.Time, n int) ([]api.Object, error) {
	return make([]api.Object, n), nil
}
func (remote) Conversation(context.Context, apix.Call, string, string) (api.Object, error) {
	return api.Object{"internal": "private", "transcript_segments": []any{api.Object{"text": "consented", "secret": "private"}}}, nil
}
func (remote) Retention(_ context.Context, _ apix.Call, _, _, month string) (api.Object, error) {
	return api.Object{"month": month}, nil
}
func (remote) Holds(_ context.Context, _ apix.Call, a api.Action, _ bool, _ string) (api.Object, error) {
	return api.Object{"command": a.Command}, nil
}
func (remote) Credits(_ context.Context, _ apix.Call, a api.Action, _ api.CreditOptions) (api.Object, error) {
	return api.Object{"command": a.Command}, nil
}
func (remote) Uploads(_ context.Context, _ apix.Call, a api.Action, _ api.CancelOptions) (api.Object, error) {
	return api.Object{"command": a.Command}, nil
}
