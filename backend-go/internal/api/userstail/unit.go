// Package userstail implements the users tail and its full-mode session audio subset.
package userstail

import (
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type object = map[string]any
type output = apix.Output
type input = apix.Input
type call = apix.Call

// Ports are supplied by the composition root. No provider is opened by Unit.
type Ports struct {
	Clock    clock.Clock
	Profiles Profiles
	Privacy  Privacy
	Storage  Storage
	Billing  Billing
	Budget   BudgetAuthority
	Data     Data
	Tasks    Tasks
	Export   Exporter
	Floors   map[string]int
}

// Profiles persists authenticated user settings.
type Profiles interface {
	Onboarding(context.Context, apix.Call) (object, error)
	Sync(context.Context, apix.Call, bool) error
	Train(context.Context, apix.Call, bool) error
	Keys(context.Context, apix.Call, map[string]string) error
	Prefer(context.Context, apix.Call, string) error
	Surface(context.Context, apix.Call, string, bool) (bool, error)
}

// Privacy owns protection changes and migration discovery.
type Privacy interface {
	Level(context.Context, apix.Call, bool) error
	Inventory(context.Context, apix.Call) ([]object, error)
	Migrate(context.Context, apix.Call, string, string, []string) error
	Revoke(context.Context, apix.Call) error
	DeletePerson(context.Context, apix.Call, string) error
	Sample(context.Context, apix.Call, string, int, string) (string, error)
}

// Storage performs journal erasure and GCS operations keyed by call.Operation.
type Storage interface {
	Recordings(context.Context, apix.Call) error
	Speech(context.Context, apix.Call, string, string) error
}

// Data is the durable control and telemetry store.
type Data interface {
	Control(context.Context, apix.Call) (object, error)
	Choice(context.Context, apix.Call, string, *Choice) (*Choice, error)
	Record(context.Context, apix.Call, []Signal) (int, error)
	Usage(context.Context, apix.Call, Usage) error
}

// Tasks separates durable task dispatch and notifications from request validation.
type Tasks interface {
	Purge(context.Context, apix.Call, string, int64, string) (string, error)
	NotifyTraining(context.Context, apix.Call) error
	Promote(context.Context, apix.Call) error
	Process(context.Context, apix.Call, string) (*Backlog, error)
}

// Exporter eagerly prepares a spool or supplies a lazy, completion-marked stream.
type Exporter interface {
	Prepare(context.Context, apix.Call, bool) (func(context.Context, apix.Call, apix.StreamWriter) error, error)
}

func route(method, path string, policy apix.Policy, fn apix.HandlerFunc) apix.Route {
	return apix.Route{Method: method, Pattern: path, Policy: policy, Handle: fn}
}

func limited(name string, n int, d time.Duration) apix.RateLimit {
	return apix.RateLimit{Name: name, Subject: apix.SubjectUID, Max: n, Window: d, Outage: apix.OutageRefuse}
}

// Unit declares all policies without mounting or opening connections.
func Unit(p Ports) apix.Unit {
	if p.Budget == nil {
		p.Budget = p.Billing
	}
	return unit(p, audioRoutes{p.Billing, p.Tasks})
}

// MigrationName selects only the authenticated batch migration endpoint.
const MigrationName = "user-migration"

// MigrationUnit leaves every unrelated tail route unmounted.
func MigrationUnit(privacy Privacy) apix.Unit {
	u := Unit(Ports{Privacy: privacy})
	u.Name = MigrationName
	u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool {
		return r.Pattern != "/v1/users/migration/batch-requests"
	})
	return u
}

// AudioUnit exposes only the two full-mode audio routes. Other tail routes
// have separate provider dependencies and remain unmounted.
func AudioUnit(audio interface {
	AudioSubscription
	ProcessingChoice
}) apix.Unit {
	u := unit(Ports{}, audioRoutes{audio, audio})
	u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool {
		return r.Pattern != "/v1/users/me/subscription" && r.Pattern != "/v1/users/processing-backlog/process"
	})
	return u
}

func unit(p Ports, audio audioRoutes) apix.Unit {
	write := apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile, MaxBodyBytes: apix.BodyNone, Effect: apix.EffectMutation}
	read, body := write, write
	read.Effect, body.MaxBodyBytes = apix.EffectPureRead, 1<<20
	task := body
	task.Deletion = apix.GateNone
	task.Auth, task.Timeout, task.Surface, task.DataDomain = []apix.AuthClass{apix.AuthInternalOIDC}, apix.TimeoutAccountDeletionWipe, apix.SurfaceInternalTask, apix.DomainConversations
	keys, clearKeys := body, write
	keys.BYOK, clearKeys.BYOK = apix.BYOKRecovery, apix.BYOKRecovery
	control := read
	control.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	control.Headers = []string{"X-App-Platform", "X-App-Build", "X-App-Version"}
	billing, quota, process := write, read, write
	billing.BYOK, billing.DataDomain = apix.BYOKRecovery, apix.DomainBilling
	billing.Headers = []string{"X-App-Platform", "X-App-Build", "X-App-Version", "X-Omi-Plan-Identity", "X-Omi-Storefront-Region"}
	quota.Headers, quota.DataDomain = []string{"X-App-Platform"}, apix.DomainBilling
	process.Headers, process.DataDomain = []string{"Idempotency-Key"}, apix.DomainConversations
	surface, evidence := body, body
	surface.RateLimit, surface.DataDomain = limited("users:surface_state", 60, time.Minute), apix.DomainMetrics
	evidence.RateLimit, evidence.DataDomain = limited("episodes:write", 60, time.Hour), apix.DomainConversations
	evidence.RateLimit.Outage = apix.OutageAllow
	choice := read
	choice.BYOK, choice.Headers, choice.RateLimit = apix.BYOKRecovery, []string{"X-Omi-Held-Content", "X-App-Platform"}, limited("users:budget_choice", 6, time.Minute)
	putChoice := choice
	putChoice.MaxBodyBytes, putChoice.Effect = body.MaxBodyBytes, apix.EffectMutation
	return apix.Unit{Name: "userstail", Reasons: []apix.Reason{"tail_refusal", "task_retry"}, Routes: []apix.Route{
		route("POST", "/v1/conversations/deletion-batch-purges/run", task, p.purge),
		route("DELETE", "/v1/users/store-recording-permission", write, p.revoke),
		route("GET", "/v1/users/onboarding", write, p.onboard),
		route("POST", "/v1/users/private-cloud-sync", write, p.sync),
		route("DELETE", "/v1/users/people/{person_id}", write, p.person),
		route("DELETE", "/v1/users/people/{person_id}/speech-samples/{sample_index}", write, p.sample),
		route("POST", "/v1/users/migration/requests", body, p.migrate),
		route("GET", "/v1/users/migration/requests", read, p.inventory),
		route("POST", "/v1/users/migration/batch-requests", body, p.batch),
		route("POST", "/v1/users/migration/requests/data-protection-level/finalize", body, p.finalize),
		route("PUT", "/v1/users/preferences/app", write, p.prefer),
		route("POST", "/v1/users/training-data-opt-in", write, p.training),
		route("POST", "/v1/users/me/byok-active", keys, p.activate),
		route("DELETE", "/v1/users/me/byok-active", clearKeys, p.deactivate),
		route("GET", "/v1/users/me/subscription", billing, audio.subscription),
		route("POST", "/v1/users/processing-backlog/process", process, audio.process),
		route("GET", "/v1/users/me/usage-quota", quota, p.quota),
		route("GET", "/v1/users/export", read, p.export),
		route("POST", "/v1/users/me/llm-usage", body, p.usage),
		route("POST", "/v1/users/client-state", surface, p.surface),
		route("GET", "/v1/account/cutover/control", control, p.control),
		route("GET", "/v1/users/budget-choice", choice, p.choice),
		route("PUT", "/v1/users/budget-choice", putChoice, p.putChoice),
		route("POST", "/v1/capture/boundary-evidence", evidence, p.evidence),
	}}
}

// Refuse preserves Python's detail envelope across adapter and HTTP errors.
func Refuse(status int, detail any) *apix.Error {
	return &apix.Error{Status: status, Detail: detail, Reason: "tail_refusal"}
}

func invalid(where, key string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{where, key}, Msg: "Invalid value"})
}

func ok(err error) (output, error) { return output{Body: object{"status": "ok", "message": nil}}, err }

func query(in input, key string) (string, bool) {
	values := in.Query(key)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

func boolean(in input, key string, required bool) (bool, error) {
	value, set := query(in, key)
	if !set && !required {
		return false, nil
	}
	switch strings.ToLower(value) {
	case "true", "yes", "on", "t", "1", "y":
		return true, nil
	case "false", "no", "off", "f", "0", "n":
		return false, nil
	}
	return false, invalid("query", key)
}

func (p Ports) purge(ctx context.Context, c call, in input) (output, error) {
	var job struct {
		ID         string `json:"job_id"`
		Generation int64  `json:"generation"`
		Kind       string `json:"kind"`
	}
	job.Kind = "batch_purge"
	decoded := json.Unmarshal(in.Body, &job) == nil
	if !decoded || job.ID == "" || job.Generation < 1 || (job.Kind != "batch_purge" && job.Kind != "erasure") {
		return output{Body: object{"status": "dropped", "reason": "invalid_payload"}}, nil
	}
	outcome, err := p.Tasks.Purge(ctx, c, job.ID, job.Generation, job.Kind)
	if err == nil {
		return output{Body: object{"status": "done", "outcome": outcome}}, nil
	}
	return output{Status: 500, Reason: "task_retry", Body: object{"status": "retry"}}, nil
}

func (p Ports) onboard(ctx context.Context, c call, _ input) (output, error) {
	state, err := p.Profiles.Onboarding(ctx, c)
	return output{Body: state}, err
}

func (p Ports) sync(ctx context.Context, c call, in input) (output, error) {
	value, err := boolean(in, "value", true)
	if err != nil {
		return output{}, err
	}
	return ok(p.Profiles.Sync(ctx, c, value))
}

func (p Ports) training(ctx context.Context, c call, in input) (output, error) {
	value, err := boolean(in, "enable_cloud_sync", false)
	if err != nil {
		return output{}, err
	}
	if err = p.Profiles.Train(ctx, c, value); err != nil {
		return output{}, err
	}
	return output{Body: object{"status": "ok", "message": "Your request has been submitted for review. We will let you know soon."}}, p.Tasks.NotifyTraining(ctx, c)
}

func (p Ports) prefer(ctx context.Context, c call, in input) (output, error) {
	app, set := query(in, "app_id")
	if !set {
		return output{}, invalid("query", "app_id")
	}
	return output{Body: object{"status": "ok", "message": "App " + app + " set as preferred app for user " + c.Tenant() + "."}}, p.Profiles.Prefer(ctx, c, app)
}

func (p Ports) revoke(ctx context.Context, c call, _ input) (output, error) {
	if err := p.Privacy.Revoke(ctx, c); err != nil {
		return output{}, err
	}
	return ok(p.Storage.Recordings(ctx, c))
}

func (p Ports) person(ctx context.Context, c call, in input) (output, error) {
	id := in.Path("person_id")
	if err := p.Privacy.DeletePerson(ctx, c, id); err != nil {
		return output{}, err
	}
	return output{Status: 204}, p.Storage.Speech(ctx, c, id, "")
}

func (p Ports) sample(ctx context.Context, c call, in input) (output, error) {
	id := in.Path("person_id")
	idx, err := strconv.Atoi(in.Path("sample_index"))
	if err != nil {
		return output{}, invalid("path", "sample_index")
	}
	path, err := p.Privacy.Sample(ctx, c, id, idx, "")
	if err != nil {
		return output{}, err
	}
	filename := path[strings.LastIndexByte(path, '/')+1:]
	if filename == "" || filename == "." || filename == ".." {
		return output{}, Refuse(404, "Sample not found")
	}
	if sampleID, sent := query(in, "sample_id"); sent && sampleID != filename {
		return output{}, Refuse(409, "Sample list changed")
	}
	if err = p.Storage.Speech(ctx, c, id, filename); err != nil {
		return output{}, err
	}
	_, err = p.Privacy.Sample(ctx, c, id, idx, path)
	return ok(err)
}

func (p Ports) export(ctx context.Context, c call, in input) (output, error) {
	stream, err := boolean(in, "stream", false)
	if err != nil {
		return output{}, err
	}
	headers := map[string]string{"Content-Disposition": `attachment; filename="omi-export.json"`, "Cache-Control": "private, no-store", "Content-Type": "application/json"}
	if stream {
		headers["X-Accel-Buffering"] = "no"
	}
	fn, err := p.Export.Prepare(ctx, c, stream)
	return output{Header: headers, StreamWithCall: fn}, err
}

// BudgetUnit selects only the two capability-gated choice routes.
func BudgetUnit(p Ports) apix.Unit {
	u := Unit(p)
	u.Name = "budget-choice"
	u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool { return r.Pattern != "/v1/users/budget-choice" })
	for i := range u.Routes {
		u.Routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return u
}
