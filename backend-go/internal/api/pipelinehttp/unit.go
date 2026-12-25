// Package pipelinehttp declares the dark batch and conversation task HTTP boundary.
package pipelinehttp

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Object represents JSON document fields.
type Object = map[string]any

// Lease pairs a segment with its current fencing token.
type Lease struct{ SegmentID, Token string }

// Capacity bounds one pull against the worker snapshot.
type Capacity struct {
	Limit, Slots, Reserved int
	Observed, MaxSeconds   float64
}

// Batch describes one validated scheduler operation.
type Batch struct {
	Action, Stage, Budget string
	Capacity              Capacity
	Leases                []Lease
	Result                Object
}

// BatchResult carries leases or per-segment admission decisions.
type BatchResult struct {
	Leases   []Object
	Accepted []string
	Retry    map[string]int
	Held     map[string]string
}

// Mutation identifies an immutable client intent.
type Mutation struct {
	ID, ConversationID string
	Base               time.Time
	Operation          Object
}

// Page selects one scoped task conversation page.
type Page struct {
	Query, Cursor string
	Folder        *string
	Starred       *bool
	Start, End    time.Time
	Discarded     bool
	Limit         int
}

// Work carries a validated delivery and its durable execution identity.
type Work struct {
	Action, Stage, Owner, ID, Token, Conversation, Kind, TaskName, Queue string
	Lock                                                                 string
	Generation, OwnerEpoch, Epoch, RetryCount                            int64
	Trigger, Lane, Phase, RunID, Step                                    string
	Partition                                                            int
	Finish                                                               time.Time
	Payload                                                              Object
	Operation, BlobURI                                                   string
	FinalAttempt                                                         bool
}

// Claim grants work or records why delivery stopped.
type Claim struct {
	Rewake       *Wake
	Work         Work
	Stop, Reason string
}

// Result reports domain outcomes without HTTP status codes.
type Result struct {
	Outcome, Reason   string
	Projection        Object
	Metrics           []byte
	Wakes             []Wake
	Counts            map[string]int
	Enqueued, Started int
}

// Wake identifies an idempotent follow-up dispatch.
type Wake struct {
	Queue                   string
	Kind, Key, Token, Owner string
	Due                     time.Time
}

// Artifact holds a versioned blob for one execution.
type Artifact struct {
	URI, Generation string
	Data            []byte
}

// TaskDispatcher enqueues a named wake.
type TaskDispatcher interface {
	Dispatch(context.Context, apix.Call, Wake) error
}

// PipelineExecutor runs a provider or maintenance pass under the supplied operation ID.
type PipelineExecutor interface {
	Execute(context.Context, apix.Call, Work, Artifact) (Result, error)
}

// BlobStore reads a claimed artifact.
type BlobStore interface {
	Read(context.Context, apix.Call, Work) (Artifact, error)
}

// Store owns all transaction boundaries.
type Store interface {
	Batch(context.Context, apix.Call, Batch) (BatchResult, error)
	Claim(context.Context, apix.Call, Work) (Claim, error)
	Finish(context.Context, apix.Call, Work, Result) (string, error)
	Mutate(context.Context, apix.Call, Mutation) (Object, error)
	Presence(context.Context, apix.Call, []string) (map[string]bool, error)
	Page(context.Context, apix.Call, Page) (Object, error)
}

// Ports supplies request dependencies and rollout switches.
type Ports struct {
	Store                                                  Store
	Executor                                               PipelineExecutor
	Dispatcher                                             TaskDispatcher
	Blobs                                                  BlobStore
	Stage                                                  string
	Recovery, Backfill, ForeignEnrichment, ReadOnlyMetrics bool
	Settlement, CommitWake                                 func(string) bool
}

const (
	batch  = "/v2/batch-pipeline/"
	v3     = "/v1/conversations-v3/"
	final  = "/v1/conversation-finalization-jobs/run"
	enrich = "/v2/enrichment/"
	user   = "/v1/conversations/"
)

func routes() []string {
	return []string{
		batch + "pull",
		batch + "heartbeat",
		batch + "complete",
		batch + "fail",
		batch + "recover-quarantine",
		batch + "redrive-dead",
		batch + "requeue-quarantined",
		batch + "requeue-record",
		batch + "shadow-recover",
		batch + "shadow-project",
		batch + "commit-wake",
		batch + "reconcile",
		batch + "metrics",
		batch + "authorize-compute",
		batch + "provider-stt/run",
		enrich + "run",
		enrich + "sweep",
		final,
		user + "{conversation_id}/mutations",
		user + "task-presence",
		user + "with-tasks/page",
		v3 + "reconcile",
		v3 + "memory",
		v3 + "sweep",
		v3 + "backfill",
		v3 + "legacy-users",
	}
}

func scope(path string) string {
	switch path {
	case user + "{conversation_id}/mutations", user + "task-presence", user + "with-tasks/page":
		return ""
	case batch + "recover-quarantine":
		return "recovery"
	case batch + "shadow-recover", batch + "shadow-project", batch + "commit-wake":
		return "shadow"
	case batch + "provider-stt/run":
		return "provider"
	case enrich + "run", enrich + "sweep":
		return "enrichment"
	case final:
		return "finalization"
	case v3 + "reconcile", v3 + "memory", v3 + "sweep", v3 + "backfill", v3 + "legacy-users":
		return "sync"
	default:
		return "worker"
	}
}

// OIDC binds only the audiences and invoker identities that actually verified.
// Multiple routes can share a configured identity pair.
type OIDC map[string]*apix.InternalOIDC

// Authenticate collects verified route scopes without trusting request headers.
func (o OIDC) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if len(o) == 0 {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Task dispatch not configured on this service"}
	}
	if !strings.HasPrefix(in.Header("Authorization"), "Bearer ") {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Missing bearer token"}
	}
	p := apix.Principal{Class: apix.AuthInternalOIDC}
	for _, name := range []string{"worker", "shadow", "recovery", "provider", "enrichment", "finalization", "sync"} {
		if verifier := o[name]; verifier != nil {
			if _, err := verifier.Authenticate(ctx, class, in); err == nil {
				p.Scopes = append(p.Scopes, name)
			}
		}
	}
	if len(p.Scopes) == 0 {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid OIDC token"}
	}
	return p, nil
}

func policy(path string) apix.Policy {
	p := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthInternalOIDC}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutSyncJob, MaxBodyBytes: 1 << 20, Surface: apix.SurfaceInternalTask, DataDomain: apix.DomainConversations,
		Headers: []string{"X-CloudTasks-TaskName", "X-CloudTasks-QueueName", "X-CloudTasks-TaskRetryCount", "X-Omi-Admission-Seconds"}}
	if strings.HasPrefix(path, batch) {
		p.DataDomain = apix.DomainSyncAudio
	}
	if path == batch+"shadow-project" {
		p.MaxBodyBytes = 9 << 20
	}
	if path == batch+"commit-wake" {
		p.Timeout = apix.TimeoutDefault
	}
	if path == final {
		p.Timeout = apix.TimeoutListenFinalization
	}
	if slices.Contains([]string{batch + "metrics", v3 + "sweep", v3 + "legacy-users", enrich + "sweep"}, path) {
		p.MaxBodyBytes = apix.BodyNone
	}
	if scope(path) != "" {
		return p
	}
	p.Auth = []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}
	p.Surface = apix.SurfaceFirstPartyApp
	p.Deletion = apix.GateEnforced
	p.Timeout = apix.TimeoutDefault
	p.Headers = nil
	if path == user+"task-presence" || path == user+"with-tasks/page" {
		p.RateLimit = apix.RateLimit{Name: "conversations:search", Subject: apix.SubjectUID, Max: 60, Window: time.Hour, Outage: apix.OutageAllow}
		if path == user+"task-presence" {
			p.RateLimit.Name = "conversations:task-presence"
			p.RateLimit.Max = 120
			// The only write is Python's 15-second result cache entry in Redis.
			p.Effect = apix.EffectReadWithCache
			p.JSONBody = true
		}
	}
	return p
}

// Unit returns all routes without registering them in a server.
func Unit(p Ports) apix.Unit {
	u := apix.Unit{Name: "pipelinehttp", Reasons: Reasons()}
	for _, path := range routes() {
		method := "POST"
		if path == batch+"metrics" {
			method = "GET"
		}
		u.Routes = append(u.Routes, apix.Route{Method: method, Pattern: path, Policy: policy(path), Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			auth := scope(path)
			principal := c.Principal()
			if auth != "" && (principal.Class != apix.AuthInternalOIDC || !slices.Contains(principal.Scopes, auth)) {
				return detail(403, "Unexpected token identity"), nil
			}
			if auth == "" && (c.Tenant() == "" || principal.Class != apix.AuthFirebaseUser && principal.Class != apix.AuthAdminKeyUID) {
				return detail(401, "Unauthorized"), nil
			}
			return p.handle(ctx, c, path, in)
		}})
	}
	return u
}

const unavailable apix.Reason = "pipeline_unavailable"

// Reasons declares the bounded handler failure labels.
func Reasons() []apix.Reason { return []apix.Reason{unavailable} }
