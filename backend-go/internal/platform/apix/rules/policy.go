package rules

import (
	"slices"
	"strings"
	"time"
)

// Principal kinds, as apix.PrincipalKind spells them.
const (
	KindTenant  = "tenant"
	KindService = "service"
	KindEither  = "either"
)

// Gate modes, as apix.DeletionGate spells them.
const (
	GateEnforced = "enforced"
	GateOpen     = "open"
	GateNone     = "none"
)

// NoLimitName is the RateLimit.Name of a route with no limit.
const NoLimitName = "none"

// Rate subjects the shell keys itself, as apix.RateSubject spells them.
const (
	SubjectUID    = "uid"
	SubjectAPIKey = "api_key"
	SubjectAppKey = "app_key"
	SubjectIP     = "ip"
	SubjectCustom = "custom"
	SubjectNone   = "none"
)

// OutageNone is the RateLimit.Outage of a route with no limit.
const OutageNone = "none"

// AuthFact is one accepted mechanism of a route, as the shell knows it.
type AuthFact struct {
	Name string
	// Kind is the class's principal kind; "" for a value outside the closed set.
	Kind string
	// Public is the no-credentials class; Signed is the class verified by the route's own rule.
	Public, Signed bool
	// HasAuthenticator is whether the server was given a verifier for the class.
	HasAuthenticator bool
}

// RouteFacts is a route and its policy in plain values, so the decision needs no apix type.
type RouteFacts struct {
	Method, Pattern           string
	HasHandler, HasVerifier   bool
	OptionalFirebaseAudience  bool
	Auth                      []AuthFact
	Gate                      string
	GateKnown                 bool
	RateName                  string
	RateSubject, RateOutage   string
	RouteLocalOutage          bool
	RateSubjectKnown          bool
	RateOutageKnown           bool
	RateMax                   int
	RateWindow                time.Duration
	TimeoutKnown              bool
	TimeoutHasDuration        bool
	MaxBodyBytes              int64
	SurfaceKnown              bool
	DomainKnown, DomainIsAuth bool
	Headers                   []string
}

// RouteMethods returns the methods a route may declare. The preflight method belongs to the
// shell (CORS).
func RouteMethods() []string { return []string{"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"} }

// credentialHeaders may never be handed to a handler.
func credentialHeaders() []string {
	return []string{"authorization", "proxy-authorization", "cookie", "x-admin-key", "secret-key"}
}

// ValidateRoute returns every reason a route may not mount; empty means it may.
func ValidateRoute(f RouteFacts) []string {
	var problems []string
	if !slices.Contains(RouteMethods(), f.Method) {
		problems = append(problems, "method must be one of GET, POST, PUT, PATCH, DELETE, HEAD")
	}
	if !strings.HasPrefix(f.Pattern, "/") || strings.ContainsAny(f.Pattern, " \t") {
		problems = append(problems, "pattern must start with / and contain no space")
	}
	if !f.HasHandler {
		problems = append(problems, "a route needs a handler")
	}
	problems = append(problems, validateAuth(f)...)
	problems = append(problems, validateGate(f)...)
	problems = append(problems, validateRate(f)...)
	if !f.TimeoutKnown {
		problems = append(problems, "Policy.Timeout is unset or not a timeout class")
	} else if !f.TimeoutHasDuration {
		problems = append(problems, "Policy.Timeout names a class with no positive duration in Config.Timeouts")
	}
	if f.MaxBodyBytes == 0 {
		problems = append(problems, "Policy.MaxBodyBytes is zero: state the bound, or BodyNone for a route with no body")
	} else if f.MaxBodyBytes < -1 {
		problems = append(problems, "Policy.MaxBodyBytes is negative")
	}
	if !f.SurfaceKnown {
		problems = append(problems, "Policy.Surface is unset or not a surface")
	}
	if !f.DomainKnown {
		problems = append(problems, "Policy.DataDomain is unset or not a data domain")
	}
	return append(problems, validateHeaders(f.Headers)...)
}

func validateAuth(f RouteFacts) []string {
	if len(f.Auth) == 0 {
		return []string{"Policy.Auth is empty: name the accepted mechanisms, or AuthNone for a public route"}
	}
	var problems []string
	seen := map[string]bool{}
	signed := false
	if f.OptionalFirebaseAudience && (len(f.Auth) != 1 || !f.Auth[0].Public) {
		problems = append(problems, "OptionalFirebaseAudience requires AuthNone as the sole mechanism")
	}
	for _, class := range f.Auth {
		switch {
		case class.Kind == "":
			problems = append(problems, "Policy.Auth has a value that is not an auth class")
			continue
		case seen[class.Name]:
			problems = append(problems, "Policy.Auth lists "+class.Name+" twice")
		case class.Public && len(f.Auth) > 1:
			problems = append(problems, "AuthNone cannot be combined with another mechanism")
		case !class.Public && !class.Signed && !class.HasAuthenticator:
			problems = append(problems, "no authenticator was given for "+class.Name)
		}
		seen[class.Name] = true
		signed = signed || class.Signed
	}
	if signed && !f.HasVerifier {
		problems = append(problems, "AuthSignedToken needs Route.Verify")
	}
	if !signed && f.HasVerifier {
		problems = append(problems, "Route.Verify is set but Policy.Auth has no AuthSignedToken")
	}
	return problems
}

func kinds(auth []AuthFact) (tenant, service bool) {
	for _, class := range auth {
		switch class.Kind {
		case KindTenant:
			tenant = true
		case KindService:
			service = true
		}
	}
	return tenant, service
}

func validateGate(f RouteFacts) []string {
	if !f.GateKnown {
		return []string{"Policy.Deletion is unset or not a gate mode"}
	}
	tenant, _ := kinds(f.Auth)
	onlyService := len(f.Auth) > 0 && !slices.ContainsFunc(f.Auth, func(c AuthFact) bool { return c.Kind != KindService })
	var problems []string
	switch {
	case tenant && f.Gate == GateNone:
		problems = append(problems, "a route that accepts a tenant must declare GateEnforced or GateOpen")
	case onlyService && f.Gate != GateNone:
		problems = append(problems, "a route with no tenant must declare GateNone")
	}
	if f.Gate == GateOpen && !f.DomainIsAuth {
		problems = append(problems, "GateOpen is only for the account-deletion routes (DataDomain auth)")
	}
	return problems
}

func validateRate(f RouteFacts) []string {
	if f.RateName == "" {
		return []string{"Policy.RateLimit is unset: name the policy, or use NoRateLimit()"}
	}
	if !f.RateSubjectKnown || !f.RateOutageKnown {
		return []string{"Policy.RateLimit has a subject or outage outside the closed sets"}
	}
	if f.RateName == NoLimitName {
		if f.RouteLocalOutage || f.RateSubject != SubjectNone || f.RateOutage != OutageNone || f.RateMax != 0 || f.RateWindow != 0 {
			return []string{"a route with no rate limit must use NoRateLimit() unchanged"}
		}
		return nil
	}
	var problems []string
	if strings.ContainsAny(f.RateName, " \t\r\n") {
		problems = append(problems, "RateLimit.Name contains white space")
	}
	if f.RateSubject == SubjectNone || f.RateOutage == OutageNone {
		problems = append(problems, "a named rate limit needs a subject and an outage behaviour")
	}
	if f.RateMax < 1 {
		problems = append(problems, "RateLimit.Max must be at least 1")
	}
	if f.RateWindow < time.Second || f.RateWindow%time.Second != 0 {
		problems = append(problems, "RateLimit.Window must be a whole number of seconds, at least one")
	}
	tenant, service := kinds(f.Auth)
	if f.RateSubject == SubjectUID && (service || (!tenant && !hasEither(f.Auth))) {
		problems = append(problems, "SubjectUID needs every accepted mechanism to yield a tenant")
	}
	return problems
}

func hasEither(auth []AuthFact) bool {
	return slices.ContainsFunc(auth, func(c AuthFact) bool { return c.Kind == KindEither })
}

func validateHeaders(headers []string) []string {
	var problems []string
	seen := map[string]bool{}
	for _, header := range headers {
		name := strings.ToLower(header)
		switch {
		case name == "" || strings.ContainsAny(name, " \t\r\n:"):
			problems = append(problems, "Policy.Headers has an empty or malformed name")
		case slices.Contains(credentialHeaders(), name):
			problems = append(problems, "Policy.Headers may not list the credential header "+name)
		case seen[name]:
			problems = append(problems, "Policy.Headers lists "+name+" twice")
		}
		seen[name] = true
	}
	return problems
}

// ValidateReasons returns every reason a unit's reason set is malformed. shell is the set
// the shell reserves.
func ValidateReasons(unit, shell []string) []string {
	if len(unit) == 0 {
		return []string{"the unit declares no reasons: list every reason it can emit in Reasons()"}
	}
	var problems []string
	seen := map[string]bool{}
	for _, reason := range unit {
		switch {
		case !labelToken(reason):
			problems = append(problems, "reason "+strconvQuote(reason)+" is not a lower-case token of letters, digits and underscores")
		case slices.Contains(shell, reason):
			problems = append(problems, "reason "+reason+" is reserved by the shell")
		case seen[reason]:
			problems = append(problems, "reason "+reason+" is declared twice")
		}
		seen[reason] = true
	}
	return problems
}

// ValidUnitName reports whether a unit name is a metric-safe token: lower-case letters,
// digits and hyphens, starting with a letter.
func ValidUnitName(name string) bool {
	if name == "" || name[0] < 'a' || name[0] > 'z' {
		return false
	}
	for _, r := range name {
		if (r < 'a' || r > 'z') && (r < '0' || r > '9') && r != '-' {
			return false
		}
	}
	return true
}

func labelToken(s string) bool {
	if s == "" || len(s) > 64 || s[0] < 'a' || s[0] > 'z' {
		return false
	}
	for _, r := range s {
		if (r < 'a' || r > 'z') && (r < '0' || r > '9') && r != '_' {
			return false
		}
	}
	return true
}

func strconvQuote(s string) string { return `"` + strings.ReplaceAll(s, `"`, `'`) + `"` }

// Series is the upper bound of request-counter series a unit adds: each route can carry
// each of the unit's reasons and each of the shell's.
func Series(routes, unitReasons, shellReasons int) int {
	return routes * (unitReasons + shellReasons)
}

// SameLimit reports whether two declarations of one rate policy agree. They share one
// counter. Outage responses belong to individual routes only when the
// entire group opts in, so agreement is independent of registration order.
func SameLimit(a, b RouteFacts) bool {
	return a.RouteLocalOutage == b.RouteLocalOutage &&
		(a.RouteLocalOutage || a.RateOutage == b.RateOutage) &&
		a.RateSubject == b.RateSubject &&
		a.RateMax == b.RateMax && a.RateWindow == b.RateWindow
}
