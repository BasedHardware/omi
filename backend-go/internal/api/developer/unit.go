package developer

import (
	"context"
	"errors"
	"maps"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type routePolicy struct {
	effect  apix.Effect
	auth    apix.AuthClass
	surface apix.Surface
	domain  apix.DataDomain
	scope   string
	buckets []apix.RateLimit
}

// Unit declares the seventeen Slice 1 reads on the apix deletion gate.
func Unit(p Ports) (apix.Unit, error) {
	if p.QueryNames == nil || p.Keys == nil || p.Content == nil || p.Conversations == nil || p.Memories == nil ||
		p.ActionItems == nil || p.Folders == nil || p.Goals == nil || p.Limits == nil ||
		p.Fences.Cutover == nil || p.Fences.Directory == nil || p.Fences.DailyCap == nil {
		return apix.Unit{}, errors.New("developer reads require every read and admission port")
	}
	return apix.Unit{
		Name: "developer", Reasons: Reasons(),
		Routes: append(credentialRoutes(p), contentRoutes(p)...),
	}, nil
}

func keyPolicy(domain apix.DataDomain, scope string, buckets ...apix.RateLimit) routePolicy {
	// A cold credential lookup persists last_used_at and normalized metadata.
	return routePolicy{effect: apix.EffectMutation, auth: apix.AuthDevAPIKey, surface: apix.SurfaceDeveloperAPI, domain: domain, scope: scope, buckets: buckets}
}

func firebasePolicy(surface apix.Surface) routePolicy {
	return routePolicy{effect: apix.EffectPureRead, auth: apix.AuthFirebaseUser, surface: surface, domain: apix.DomainCredentials}
}

func bucket(name string, maxRequests int) apix.RateLimit {
	return apix.RateLimit{Name: "dev:" + name, Subject: apix.SubjectCustom, Max: maxRequests, Window: time.Hour, Outage: apix.OutageRefuse}
}

func conversationPolicy(detail bool) routePolicy {
	name := "conversations_read"
	if detail {
		name = "conversation_detail_read"
	}
	return keyPolicy(apix.DomainConversations, rules.ConversationsRead, bucket("conversation_reads_total", 60), bucket(name, 60))
}

func readRoute[T any](p Ports, path string, policy routePolicy, decode func(apix.Input) (T, *apix.Error),
	read func(context.Context, apix.Call, T) (apix.Output, error)) apix.Route {
	limit := apix.NoRateLimit()
	if len(policy.buckets) > 0 {
		limit = policy.buckets[0]
	}
	handler := apix.Typed(decode, read, func(out apix.Output) apix.Output { return out })
	return apix.Route{
		Method: "GET", Pattern: path,
		Policy: apix.Policy{
			Effect: policy.effect, Auth: []apix.AuthClass{policy.auth}, Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault,
			RateLimit: limit, MaxBodyBytes: apix.BodyNone, Surface: policy.surface, DataDomain: policy.domain,
		},
		Handle: apix.Typed(input, func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
			if path == userPath+"conversations/{conversation_id}" && in.Path("conversation_id") == "search" {
				return apix.Output{}, &apix.Error{Status: 404, Reason: apix.ReasonNoRoute, Detail: "Not Found"}
			}
			headers, refused := admit(ctx, call, p, policy, in)
			if refused != nil {
				return apix.Output{}, withHeaders(refused, headers)
			}
			var names []string
			if p.QueryNames != nil {
				names = p.QueryNames(in)
			} else {
				var err error
				names, err = in.QueryNames()
				if err != nil {
					// net/url drops malformed fields, which could hide a full-reader query.
					return apix.Output{}, withHeaders(badRequest("Invalid query parameters"), headers)
				}
			}
			ignored, refused := checkQueryNames(path, names)
			// FastAPI validates typed parameters before the endpoint rejects unknown names.
			if refused != nil && path == userPath+"screen-activity" {
				if _, issue := decodeScreen(in); issue != nil && issue.Status == 422 {
					return apix.Output{}, withHeaders(issue, headers)
				}
			}
			if refused != nil {
				return apix.Output{}, withHeaders(refused, headers)
			}
			out, err := handler(ctx, call, in)
			if err != nil {
				return apix.Output{}, withHeaders(err, headers)
			}
			if ignored > 0 {
				headers["X-Omi-Ignored-Query-Params"] = strconv.Itoa(ignored)
			}
			maps.Copy(headers, out.Header)
			out.Header = headers
			return out, nil
		}, func(out apix.Output) apix.Output { return out }),
	}
}

func input(in apix.Input) (apix.Input, *apix.Error) { return in, nil }

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func fromRead[T any](result T, err error) (apix.Output, error) {
	if err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: result}, nil
}

func noArgs[T any](read func(context.Context, apix.Call) (T, error)) func(context.Context, apix.Call, struct{}) (apix.Output, error) {
	return func(ctx context.Context, call apix.Call, _ struct{}) (apix.Output, error) {
		return fromRead(read(ctx, call))
	}
}

// Reads exposes only the calling credential and scoped, non-search user reads.
func Reads(store interface {
	Keys
	Content
}, limits RateBucket, fences Fences) apix.Unit {
	p := Ports{Keys: store, Content: store, Limits: limits, Fences: fences}
	return apix.Unit{Name: "developer-reads", Reasons: Reasons(), Routes: append([]apix.Route{callingKey(p)}, profileRoutes(p)...)}
}

func callingKey(p Ports) apix.Route {
	return readRoute(p, "/v1/dev/key", keyPolicy(apix.DomainCredentials, "", bucket("key_read", 120)), empty, noArgs(p.Keys.CallingKey))
}

func credentialRoutes(p Ports) []apix.Route {
	key := callingKey(p)
	inventory := Inventory(p.Keys.ListKeys, []string{"memories.read", "conversations.read", "action_items.read", "goals.read"}, p.Fences)
	return append([]apix.Route{key}, inventory.Routes...)
}

// Inventory declares only the Firebase-authenticated management reads.
func Inventory(list func(context.Context, apix.Call, bool) ([]Document, error), defaults []string, fences Fences) apix.Unit {
	p := Ports{Fences: fences}
	routes := []apix.Route{
		readRoute(p, "/v1/dev/keys", firebasePolicy(apix.SurfaceDeveloperAPI), empty,
			func(ctx context.Context, call apix.Call, _ struct{}) (apix.Output, error) {
				return fromRead(list(ctx, call, false))
			}),
		readRoute(p, "/v1/mcp/keys", firebasePolicy(apix.SurfaceMCP), empty,
			func(ctx context.Context, call apix.Call, _ struct{}) (apix.Output, error) {
				return fromRead(list(ctx, call, true))
			}),
		readRoute(p, "/v1/mcp/keys/scopes", firebasePolicy(apix.SurfaceFirstPartyApp), empty,
			func(context.Context, apix.Call, struct{}) (apix.Output, error) {
				return apix.Output{Body: Document{
					"client_ids": []string{}, "required_scopes": []string{},
					"default_scopes": defaults,
				}}, nil
			}),
	}
	return apix.Unit{Name: "developer-keys", Reasons: Reasons(), Routes: routes}
}
