package gateway

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The api_surface values of the ledger.
const (
	surfaceChat       = "openai_chat_completions"
	surfaceEmbeddings = "openai_embeddings"
)

const (
	budgetHeader        = "X-Omi-Background-Flex-Budget-Ms"
	summaryBudgetHeader = "X-Omi-Background-Summary-Flex-Budget-Ms"
)

func budgetMillis(raw string) int {
	if len(raw) > 6 {
		return 0
	}
	n := 0
	for _, c := range raw {
		if c < '0' || c > '9' {
			return 0
		}
		n = n*10 + int(c-'0')
	}
	return n
}

// keyedProviders are the providers a keyed request may be dispatched to: the ones whose
// call is a single dispatch.
func keyedProviders() []string { return []string{"openai", "openrouter", "anthropic"} }

// run identifies one request to the ledger.
type run struct {
	requestID  string
	invocation string
	// keyed marks a request under an idempotency claim; scope and environment name it.
	keyed              bool
	scope, environment string
}

// completion is a finished request: what to answer and what was attempted to get there.
type completion struct {
	status  int
	reason  apix.Reason
	body    rules.Value
	entries []LedgerEntry
	stream  *chatStream
}

func failed(failure rules.Failure, entries []LedgerEntry) completion {
	return completion{status: rules.Status(failure), reason: failureReason(failure), body: rules.ErrorBody(failure), entries: entries}
}

// chat is POST /v1/chat/completions: one completion, attempted on the lane's route and
// recorded in the ledger before the answer leaves.
func (u *unit) chat(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	caller, denial := u.admit(call, in)
	if refused := denied(denial); refused != nil {
		return apix.Output{}, refused
	}
	if header(in, headerIdempotencyKey).Present {
		return u.keyedRefuse(RouteChat, rules.KeyedOperationsRoute)
	}
	requestID := u.requestID(in)
	headers := map[string]string{headerRequestID: requestID}
	body, failure := objectBody(in.Body)
	if failure != nil {
		return u.refuse(RouteChat, *failure, headers)
	}
	envelope := proactivityPresent(in)
	if len(envelope) > 0 || strings.HasPrefix(caller.UsageFeature, "proactivity_v2_") {
		// backend/config/proactivity_v2_producers.json currently enables no producers.
		if detail := proactivityError(in, caller, u.credentials(in).Payer(), requestID, nil); detail != "" {
			return u.refuse(RouteChat, rules.InvalidRequest(detail, ""), headers)
		}
		// The proactivity budget is not ported; dispatching without it would spend
		// outside the budget, so the request is refused.
		return u.refuse(RouteChat, notPorted("proactivity budget"), headers)
	}
	done := u.complete(ctx, call, in, caller, body, run{requestID: requestID, invocation: u.ports.Entropy.UUID()})
	if done.stream != nil {
		headers["Content-Type"] = "text/event-stream; charset=utf-8"
		return apix.Output{Status: 200, Header: headers, StreamWithCall: done.stream.write}, nil
	}
	u.record(ctx, call, caller.UserUID, done.entries)
	return u.reply(RouteChat, done.reason, done.status, done.body, headers)
}

// complete resolves, executes and prices one chat request.
func (u *unit) complete(ctx context.Context, call apix.Call, in apix.Input, caller rules.Caller, body rules.Value, r run) completion {
	cred := u.credentials(in)
	opts := ChatOptions{Mode: cred.Mode}
	if r.keyed {
		opts.AttemptCap = 1
	}
	if caller.Name == "backend" {
		opts.BudgetMs = budgetMillis(header(in, budgetHeader).Value)
		opts.SummaryBudgetMs = budgetMillis(header(in, summaryBudgetHeader).Value)
	}
	plan, refused := u.ports.Resolver.Chat(body, opts)
	if refused != nil {
		return failed(*refused, nil)
	}
	inv := u.invocation(r.invocation, r.requestID, caller, surfaceChat, cred, plan.LaneID)
	inv.Scope, inv.Environment = r.scope, r.environment
	if r.keyed && (len(plan.Serving.Steps) == 0 || !slices.Contains(keyedProviders(), plan.Serving.Steps[0].Ref.Provider)) {
		return failed(rules.InvalidRequest("idempotency requires a single-dispatch chat route", ""), nil)
	}
	if plan.Stream && (r.keyed || u.ports.Streams == nil) {
		return failed(notPorted("streaming"), nil)
	}
	j := job{
		lane: plan.LaneID, cred: cred, deadline: u.ports.Clock.Now().Add(plan.Serving.Timeout), trace: &trace{},
		send:    u.ports.Providers.Chat,
		prepare: func(request rules.Value) rules.Value { return scopeCache(request, caller) },
		read: func(step Step, response rules.Value) (rules.Receipt, string, bool) {
			if !rules.ChatShapeOK(response) {
				return rules.Receipt{}, "", false
			}
			return rules.ChatReceipt(response, rules.CacheRequested(step.Request)), rules.ChatCacheMode(step.Request), true
		},
	}
	if plan.Stream {
		j.stream = &chatStream{unit: u, inv: inv, owner: caller.UserUID, trace: j.trace}
	}
	if r.keyed {
		j.budget = 1
	}
	response, failure := u.runRoute(ctx, call, j, plan.Serving, rules.FailureNone)
	if failure != nil && !j.trace.terminal && j.budget == 0 && ctx.Err() == nil && call.Err() == nil &&
		plan.HasLKG && plan.Serving.ArtifactID != plan.LastKnownGood.ArtifactID && slices.Contains(plan.LKGOn, failure.Class) {
		// The last-known-good route answers a failure of the serving route once.
		response, failure = u.runRoute(ctx, call, j, plan.LastKnownGood, failure.Class)
	}
	if failure == nil && j.stream != nil {
		return completion{stream: j.stream}
	}
	entries := u.entries(inv, j.trace)
	if failure != nil {
		return failed(*failure, entries)
	}
	return completion{
		status: 200, reason: apix.ReasonOK, body: response.With("model", rules.String(plan.Model)), entries: entries,
	}
}

// embeddings is POST /v1/embeddings.
func (u *unit) embeddings(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	caller, denial := u.admit(call, in)
	if refused := denied(denial); refused != nil {
		return apix.Output{}, refused
	}
	requestID := u.requestID(in)
	headers := map[string]string{headerRequestID: requestID}
	body, failure := objectBody(in.Body)
	if failure != nil {
		return u.refuse(RouteEmbeddings, *failure, headers)
	}
	plan, failure := u.ports.Resolver.Embedding(body)
	if failure != nil {
		return u.refuse(RouteEmbeddings, *failure, headers)
	}
	cred := u.credentials(in)
	inv := u.invocation(u.ports.Entropy.UUID(), requestID, caller, surfaceEmbeddings, cred, plan.LaneID)
	j := job{
		lane: plan.LaneID, cred: cred, deadline: u.ports.Clock.Now().Add(plan.Route.Timeout), trace: &trace{},
		send: u.ports.Providers.Embed,
		read: func(_ Step, response rules.Value) (rules.Receipt, string, bool) {
			return rules.EmbeddingReceipt(response), "none", rules.EmbeddingsShapeOK(response)
		},
	}
	// An embeddings lane has one provider: only the primary is ever called.
	route := plan.Route
	route.Steps = route.Steps[:min(len(route.Steps), 1)]
	response, failure := u.runRoute(ctx, call, j, route, rules.FailureNone)
	u.record(ctx, call, caller.UserUID, u.entries(inv, j.trace))
	if failure != nil {
		return u.refuse(RouteEmbeddings, *failure, headers)
	}
	return u.reply(RouteEmbeddings, apix.ReasonOK, 200, response, headers)
}

// notPorted refuses a capability this build does not serve yet. Refusing is the safe
// answer: the Python service still serves it.
func notPorted(what string) rules.Failure {
	return rules.Failure{
		Code: rules.CodeCapabilityNotSupported, Class: rules.CapabilityMismatch,
		Message: what + " is not served by the Go gateway yet",
	}
}

func proactivityPresent(in apix.Input) []string {
	var present []string
	for _, name := range proactivityHeaders() {
		if header(in, name).Present {
			present = append(present, name)
		}
	}
	return present
}

func proactivityError(in apix.Input, caller rules.Caller, payer rules.Payer, requestID string, enabled []string) string {
	const identity = "invalid proactivity identity"
	item := header(in, "x-omi-proactivity-item").Value
	producer := header(in, "x-omi-proactivity-producer").Value
	call := header(in, "x-omi-proactivity-call").Value
	step := header(in, "x-omi-proactivity-step").Value
	if item == "" || producer == "" || call == "" || step == "" || caller.Name != "backend" || caller.UserUID == "" || payer != rules.PayerOmi {
		return identity
	}
	if len(item) != 32 || strings.Trim(item, "0123456789abcdef") != "" {
		return "invalid proactivity item"
	}
	if !slices.Contains(enabled, producer) || !rules.CanonicalUUID(call) {
		return identity
	}
	steps := []string{"gate", "generate", "critic", "prefilter", "dedupe", "usefulness", "phrase"}
	if !slices.Contains(steps, step) || requestID != call || caller.UsageFeature != "proactivity_v2_"+producer {
		return "invalid proactivity attribution"
	}
	if producer == "commitment_followup" && step != "phrase" {
		return "invalid proactivity step"
	}
	return ""
}
