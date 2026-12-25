package taskspacestail

import (
	"context"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Evaluation carries the bound device and optional material version hint.
type Evaluation struct {
	Device   *string `json:"device_id"`
	Material *string `json:"material_hint"`
}

// Projection contains only client-visible recommendation fields.
type Projection struct {
	Schema          int        `json:"schema_version"`
	ID              string     `json:"evaluation_id"`
	Output          string     `json:"output_version"`
	Material        string     `json:"material_version"`
	Generated       time.Time  `json:"generated_at"`
	Expires         time.Time  `json:"expires_at"`
	Recommendations []Document `json:"recommendations"`
}

// Recommendations binds evaluation to the account generation observed at admission.
type Recommendations interface {
	// Product returns the current account generation and product eligibility.
	Product(context.Context, apix.Call) (int64, bool, error)
	Evaluate(context.Context, apix.Call, Evaluation, int64, string) (Projection, error)
}

// Compute gates generated compute and dispatches accepted Wrapped jobs.
type Compute interface {
	Require(context.Context, apix.Call, string, bool) error
	SubmitWrapped(context.Context, apix.Call, int, string) error
}

// Sweeper runs a bounded candidate outbox pass under service identity.
type Sweeper interface {
	Sweep(context.Context, apix.Call, int, time.Duration, string) (SweepCounts, error)
}

// SweepCounts enumerates all public dispositions without exposing candidate IDs.
type SweepCounts struct {
	Inspected  int `json:"inspected"`
	Generation int `json:"dead_letter_generation_mismatch"`
	InDoubt    int `json:"dead_letter_in_doubt"`
	Malformed  int `json:"dead_letter_malformed"`
	Missing    int `json:"dead_letter_missing_created_at"`
	Stale      int `json:"dead_letter_stale_abandoned"`
	Errors     int `json:"error"`
	Recovered  int `json:"recovered_external_id"`
	Retried    int `json:"retried"`
	Deleting   int `json:"skipped_account_deleting"`
	Budget     int `json:"skipped_attempt_budget"`
	Lease      int `json:"skipped_live_lease"`
	Unclaimed  int `json:"skipped_not_claimed"`
	NotDue     int `json:"skipped_not_due"`
	Young      int `json:"skipped_pending_young"`
}

func (d Dependencies) intelligence() []apix.Route {
	p := policy(false)
	p.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	p.Headers = []string{"X-App-Platform", "X-Device-Id-Hash"}
	post := p
	post.MaxBodyBytes = 1 << 20
	service := policy(false)
	service.Auth = []apix.AuthClass{apix.AuthInternalOIDC}
	service.Deletion = apix.GateNone
	service.Surface = apix.SurfaceInternalTask
	service.Timeout = apix.TimeoutSyncJob
	return []apix.Route{
		route("GET", "/v1/what-matters-now", p, decodeEvaluation(false), d.evaluate),
		route("POST", "/v1/what-matters-now/evaluate", post, decodeEvaluation(true), d.evaluate),
		route("POST", "/v2/candidate-integrations/sweep", service, func(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }, d.sweep),
	}
}

func (d Dependencies) sweep(ctx context.Context, c apix.Call, _ struct{}) (apix.Output, error) {
	counts, err := d.Sweep.Sweep(ctx, c, 200, 50*time.Second, c.Operation("candidate_sweep"))
	return body(counts), err
}

func matches(pattern, s string) bool { return regexp.MustCompile(pattern).MatchString(s) }

const stable = "^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"

type evaluationRequest struct {
	Evaluation
	platform, hash string
}

func decodeEvaluation(post bool) func(apix.Input) (evaluationRequest, *apix.Error) {
	return func(in apix.Input) (evaluationRequest, *apix.Error) {
		var e evaluationRequest
		if post {
			if !decode(in, &e.Evaluation, true) || e.Device != nil && !matches(stable, *e.Device) || e.Material != nil && !matches(stable, *e.Material) {
				return e, invalid("body", "evaluation")
			}
		} else if len(in.Query("device_id")) > 0 {
			id := last(in, "device_id")
			if id == "" || len([]rune(id)) > 128 {
				return e, invalid("query", "device_id")
			}
			e.Device = &id
		}
		e.platform = in.Header("X-App-Platform")
		e.hash = in.Header("X-Device-Id-Hash")
		return e, nil
	}
}

func bindDevice(r evaluationRequest) (Evaluation, *apix.Error) {
	e := r.Evaluation
	platform := strings.ToLower(strings.TrimSpace(r.platform))
	hash := strings.ToLower(strings.TrimSpace(r.hash))
	if !matches("^(android|ios|linux|macos|web|windows)$", platform) || !matches("^[a-f0-9]{8}$", hash) {
		if e.Device != nil {
			return e, refuse(422, "X-App-Platform and X-Device-Id-Hash are required for device-scoped state")
		}
		return e, nil
	}
	id := platform + "_" + hash
	if e.Device != nil && *e.Device != hash && *e.Device != id {
		return e, refuse(403, "Device scope mismatch")
	}
	e.Device = &id
	return e, nil
}

func (d Dependencies) evaluate(ctx context.Context, c apix.Call, req evaluationRequest) (apix.Output, error) {
	if err := d.Compute.Require(ctx, c, "what_matters_now", true); err != nil {
		return apix.Output{}, err
	}
	gen, ok, err := d.Recommendations.Product(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok {
		return apix.Output{}, refuse(404, "Not found")
	}
	e, problem := bindDevice(req)
	if problem != nil {
		return apix.Output{}, problem
	}
	result, err := d.Recommendations.Evaluate(ctx, c, e, gen, c.Operation("evaluate"))
	if err != nil {
		return apix.Output{}, err
	}
	current, ok, err := d.Recommendations.Product(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok || current != gen {
		return apix.Output{}, refuse(404, "Not found")
	}
	result.Schema = 1
	if result.Recommendations == nil {
		result.Recommendations = []Document{}
	}
	return body(result), nil
}

// Wrapped owns the transactional generation claim.
type Wrapped interface {
	// Start returns the observed state, atomically claiming a runnable generation when claim is true.
	Start(ctx context.Context, c apix.Call, claim bool) (string, error)
}

func (d Dependencies) wrappedRoute() apix.Route {
	p := policy(false)
	p.RateLimit = limit("wrapped:generate", 2, 24*time.Hour)
	p.DataDomain = apix.DomainUserProfile
	return route("POST", "/v1/wrapped/{year}/generate", p, func(in apix.Input) (int, *apix.Error) {
		year, err := strconv.Atoi(in.Path("year"))
		if err != nil {
			return 0, invalid("path", "year")
		}
		if year != 2025 {
			return 0, refuse(400, "Only year 2025 is currently supported")
		}
		return year, nil
	}, d.generate)
}

func (d Dependencies) generate(ctx context.Context, c apix.Call, year int) (apix.Output, error) {
	state, err := d.Wrapped.Start(ctx, c, false)
	if err != nil {
		return apix.Output{}, err
	}
	if state != "done" && state != "processing" {
		if err = d.Compute.Require(ctx, c, "wrapped_analysis", false); err != nil {
			return apix.Output{}, err
		}
		state, err = d.Wrapped.Start(ctx, c, true)
		if err != nil {
			return apix.Output{}, err
		}
	}
	switch state {
	case "done":
		return body(Document{"status": "done", "message": "Your Wrapped 2025 is already generated"}), nil
	case "processing":
		return body(Document{"status": "processing", "message": "Generation is already in progress"}), nil
	}
	message := "Starting Wrapped 2025 generation..."
	if state == "stuck" {
		message = "Restarting stuck generation..."
	}
	return body(Document{"status": "processing", "message": message}), d.Compute.SubmitWrapped(ctx, c, year, c.Operation("wrapped_2025"))
}
