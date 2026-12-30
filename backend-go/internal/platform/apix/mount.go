package apix

import (
	"errors"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// MountError says why a unit does not mount. Nothing of the unit was mounted.
type MountError struct {
	Unit     string
	Problems []string
}

func (e *MountError) Error() string {
	return "apix: unit " + e.Unit + " does not mount:\n  - " + strings.Join(e.Problems, "\n  - ")
}

// mounted is one route as the pipeline serves it.
type mounted struct {
	unit     string
	route    Route
	identity routeIdentity
	reasons  map[Reason]bool
	timeout  time.Duration
	headers  map[string]bool
	fences   []Admit
	// records runs the activity hook on this read-only route (Config.RecordsActivity).
	records bool
	uploads chan struct{}
}

func (s *Server) routeTimeout(r Route) time.Duration {
	// Emergency evidence validation streams two installers plus the smoke report.
	if r.Method == http.MethodPost && r.Pattern == "/v2/desktop/beta/breakglass" {
		return 25 * time.Minute
	}
	p := r.Policy
	// A proxied transfer retains backend-sync's request timeout.
	// Go custody has its own shorter budget from request entry.
	if p.StreamUpload && s.cfg.UploadProxy != nil {
		return time.Hour
	}
	return s.cfg.Timeouts[p.Timeout]
}

// Mount adds a unit's routes. It refuses, and mounts nothing of the unit, on: a duplicate
// method and pattern, a zero or partial Policy, a body bound of zero, an auth class with no
// authenticator, a malformed reason set, a deadline class with no duration, two different
// limits under one rate policy, and a unit that would exceed the series budget. The error
// is a *MountError naming every problem.
func (s *Server) Mount(u Unit) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.started {
		return &MountError{Unit: u.Name, Problems: []string{"units are mounted before Serve"}}
	}
	u.Routes = slices.Clone(u.Routes)
	for i := range u.Routes {
		u.Routes[i].Policy.Auth = slices.Clone(u.Routes[i].Policy.Auth)
	}
	problems := s.unitProblems(u)
	facts := make([]rules.RouteFacts, len(u.Routes))
	for i, route := range u.Routes {
		facts[i] = s.facts(route)
		problems = append(problems, s.routeProblems(route, facts[i])...)
	}
	problems = append(problems, s.sharedProblems(u, facts)...)
	if len(problems) == 0 {
		problems = append(problems, s.patternProblems(u)...)
	}
	if len(problems) > 0 {
		return &MountError{Unit: u.Name, Problems: problems}
	}

	var fences [][]Admit
	if len(s.cfg.Fences) > 0 {
		fences, problems = s.bindFences(u.Routes)
		if len(problems) > 0 {
			return &MountError{Unit: u.Name, Problems: problems}
		}
	}

	reasons := make(map[Reason]bool, len(u.Reasons))
	for _, reason := range u.Reasons {
		reasons[reason] = true
	}
	for i, route := range u.Routes {
		m := &mounted{
			unit: u.Name, route: route, reasons: reasons,
			identity: routeIdentity{unit: u.Name, method: route.Method, pattern: route.Pattern},
			timeout:  s.routeTimeout(route), headers: map[string]bool{},
		}
		if route.Policy.StreamUpload {
			m.uploads = make(chan struct{}, 3)
		}
		if fences != nil {
			m.fences = fences[i]
		}
		m.records = route.Policy.AuthActivity == AuthReadOnly && s.cfg.ActivityHook != nil &&
			s.cfg.RecordsActivity != nil && s.cfg.RecordsActivity(route.Method, route.Pattern)
		for _, header := range route.Policy.Headers {
			m.headers[http.CanonicalHeaderKey(header)] = true
		}
		key := route.Method + " " + route.Pattern
		s.routes[key] = m
		s.mux.HandleFunc(key, func(w http.ResponseWriter, r *http.Request) { s.serveRoute(w, r, m) })
		if name := route.Policy.RateLimit.Name; name != rules.NoLimitName {
			s.policies[name] = facts[i]
		}
	}
	s.units[u.Name] = true
	s.series += u.Series()
	return nil
}

// bindFences prepares every route before any of the unit's routes are installed.
func (s *Server) bindFences(routes []Route) ([][]Admit, []string) {
	bound := make([][]Admit, len(routes))
	var problems []string
	for i, route := range routes {
		for _, fence := range s.cfg.Fences {
			policy := route.Policy
			policy.Auth = slices.Clone(policy.Auth)
			policy.Headers = slices.Clone(policy.Headers)
			admit, err := fence.For(route.Method, route.Pattern, policy)
			switch {
			case err != nil:
				problems = append(problems, route.Method+" "+route.Pattern+": fence "+fence.Name()+": "+err.Error())
			case admit != nil:
				bound[i] = append(bound[i], admit)
			}
		}
	}
	return bound, problems
}

// unitProblems checks what belongs to the unit as a whole: its name, its reasons, the
// series it adds.
func (s *Server) unitProblems(u Unit) []string {
	var problems []string
	switch {
	case !rules.ValidUnitName(u.Name):
		problems = append(problems, "the unit name must be lower-case letters, digits and hyphens, starting with a letter")
	case s.units[u.Name]:
		problems = append(problems, "a unit of this name is already mounted")
	}
	if len(u.Routes) == 0 {
		problems = append(problems, "the unit has no routes")
	}
	problems = append(problems, rules.ValidateReasons(reasonNames(u.Reasons), reasonNames(ShellReasons()))...)
	if s.series+u.Series() > s.cfg.MaxSeries {
		problems = append(problems, "the unit's request-counter series would exceed Config.MaxSeries: "+
			"fewer reasons or routes, or a larger budget argued in the unit's DESIGN note")
	}
	return problems
}

// sharedProblems checks what a route shares with other routes: its method and pattern, and
// the rate counter it names.
func (s *Server) sharedProblems(u Unit, facts []rules.RouteFacts) []string {
	var problems []string
	keys := map[string]bool{}
	policies := map[string]rules.RouteFacts{}
	for i, route := range u.Routes {
		key := route.Method + " " + route.Pattern
		if keys[key] || s.routes[key] != nil {
			problems = append(problems, key+": this method and pattern is already mounted")
		}
		keys[key] = true
		name := route.Policy.RateLimit.Name
		if name == "" || name == rules.NoLimitName {
			continue
		}
		first, declared := policies[name]
		if !declared {
			first, declared = s.policies[name]
		}
		if declared && !rules.SameLimit(first, facts[i]) {
			problems = append(problems, key+": rate policy "+name+" is declared elsewhere with a different limit, "+
				"subject or outage behaviour; routes that name one policy share one counter")
		}
		policies[name] = facts[i]
	}
	return problems
}

// patternProblems registers every mounted pattern and the unit's on a scratch mux, so a
// pattern the standard mux refuses (malformed, or overlapping another without being more
// specific) is a Mount error and not a panic at start-up.
func (s *Server) patternProblems(u Unit) []string {
	scratch := http.NewServeMux()
	nothing := func(http.ResponseWriter, *http.Request) {}
	scratch.HandleFunc("/", nothing)
	for key := range s.routes {
		scratch.HandleFunc(key, nothing)
	}
	var problems []string
	for _, route := range u.Routes {
		key := route.Method + " " + route.Pattern
		if err := tryPattern(scratch, key, nothing); err != nil {
			problems = append(problems, key+": the pattern is malformed or overlaps another route ambiguously")
		}
	}
	return problems
}

func tryPattern(mux *http.ServeMux, pattern string, handler func(http.ResponseWriter, *http.Request)) (err error) {
	defer func() {
		if recover() != nil {
			err = errors.New("pattern refused")
		}
	}()
	mux.HandleFunc(pattern, handler)
	return nil
}

func reasonNames(reasons []Reason) []string {
	names := make([]string, len(reasons))
	for i, reason := range reasons {
		names[i] = string(reason)
	}
	return names
}

// facts restates a route in the plain values the rules decide over.
func (s *Server) facts(r Route) rules.RouteFacts {
	p := r.Policy
	f := rules.RouteFacts{
		Method: r.Method, Pattern: r.Pattern, HasHandler: r.Handle != nil, HasVerifier: r.Verify != nil,
		OptionalFirebaseAudience: p.OptionalFirebaseAudience,
		Gate:                     string(p.Deletion), GateKnown: slices.Contains(DeletionGates(), p.Deletion),
		RateName: p.RateLimit.Name, RateSubject: string(p.RateLimit.Subject), RateOutage: string(p.RateLimit.Outage),
		RateSubjectKnown: slices.Contains(RateSubjects(), p.RateLimit.Subject),
		RateOutageKnown:  slices.Contains(RateOutages(), p.RateLimit.Outage),
		RateMax:          p.RateLimit.Max, RateWindow: p.RateLimit.Window,
		TimeoutKnown:       slices.Contains(TimeoutClasses(), p.Timeout),
		TimeoutHasDuration: s.cfg.Timeouts[p.Timeout] > 0,
		MaxBodyBytes:       p.MaxBodyBytes,
		SurfaceKnown:       slices.Contains(Surfaces(), p.Surface),
		DomainKnown:        slices.Contains(DataDomains(), p.DataDomain),
		DomainIsAuth:       p.DataDomain == DomainAuth,
		Headers:            p.Headers,
	}
	for _, class := range p.Auth {
		f.Auth = append(f.Auth, rules.AuthFact{
			Name: class.String(), Kind: string(class.Kind()),
			Public: class == AuthNone, Signed: class == AuthSignedToken,
			HasAuthenticator: s.auth[class] != nil,
		})
	}
	return f
}

func (s *Server) routeProblems(route Route, facts rules.RouteFacts) []string {
	prefix := route.Method + " " + route.Pattern + ": "
	var problems []string
	if route.Policy.StreamUpload && (route.Policy.JSONBody || route.Policy.MaxBodyBytes <= 0 || slices.Contains(route.Policy.Auth, AuthSignedToken)) {
		problems = append(problems, prefix+"streaming requires body-independent auth")
	}
	if err := route.Policy.validateActivity(s.cfg.ActivityHook); err != nil {
		problems = append(problems, prefix+err.Error())
	}
	if !route.Policy.Effect.Valid() {
		problems = append(problems, prefix+"invalid Policy.Effect")
	}
	if problem := admissionOnlyProblem(route); problem != "" {
		problems = append(problems, prefix+problem)
	}
	if route.Policy.BYOK != BYOKValidate && route.Policy.BYOK != BYOKRecovery {
		problems = append(problems, prefix+"invalid Policy.BYOK")
	}
	for _, problem := range rules.ValidateRoute(facts) {
		problems = append(problems, prefix+problem)
	}
	return problems
}
