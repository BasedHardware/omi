package apitest

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Paths of the two Python files the policy check reads, relative to the repository root.
const (
	manifestPath   = "backend/route_policy_manifest.yaml"
	ratePolicyPath = "backend/utils/rate_limit_config.py"
)

// manifestPolicy is one manifest entry in the fields a Go Policy restates. A field the
// manifest leaves "unknown" (or absent) is empty here and makes no claim.
type manifestPolicy struct {
	mechanisms  []string
	rateName    string
	rateSubject string
	enforcement string
	timeout     string
	surface     string
	dataDomain  string
	deprecation string
}

const noClaim = "unknown"

// repoRoot walks up from the test's directory to the directory that holds the manifest.
func repoRoot() (string, error) {
	dir, err := os.Getwd()
	if err != nil {
		return "", err
	}
	for {
		if _, statErr := os.Stat(filepath.Join(dir, manifestPath)); statErr == nil {
			return dir, nil
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return "", errors.New("apitest: " + manifestPath + " is not above the test's directory")
		}
		dir = parent
	}
}

// loadManifest reads the manifest into entries keyed "METHOD path".
func loadManifest(root string) (map[string]manifestPolicy, error) {
	src, err := fs.ReadFile(os.DirFS(root), manifestPath)
	if err != nil {
		return nil, err
	}
	doc, err := parseYAMLSubset(src)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", manifestPath, err)
	}
	routes, isList := mapping(doc)["routes"].([]any)
	if !isList {
		return nil, errors.New(manifestPath + ": no routes list")
	}
	entries := make(map[string]manifestPolicy, len(routes))
	for _, raw := range routes {
		route := mapping(raw)
		if text(route["route_type"]) != "http" {
			continue
		}
		policy := mapping(route["policy"])
		auth, rate, deprecation := mapping(policy["auth"]), mapping(policy["rate_limit"]), mapping(policy["deprecation"])
		entry := manifestPolicy{
			rateName: text(rate["policy_name"]), rateSubject: text(rate["key_subject"]),
			enforcement: text(rate["enforcement"]), timeout: text(policy["timeout_class"]),
			surface: text(policy["surface"]), dataDomain: text(policy["data_domain"]),
			deprecation: text(deprecation["state"]),
		}
		if mechanisms, isList := auth["mechanisms"].([]any); isList {
			for _, mechanism := range mechanisms {
				entry.mechanisms = append(entry.mechanisms, text(mechanism))
			}
		}
		entries[text(route["method"])+" "+text(route["path"])] = entry
	}
	return entries, nil
}

// mapping returns value as a mapping, or an empty one: a missing or misshapen field then
// reads as "no claim", which CheckPolicies reports as nothing to compare.
func mapping(value any) map[string]any {
	if m, isMap := value.(map[string]any); isMap {
		return m
	}
	return nil
}

func text(value any) string {
	if s, isText := value.(string); isText {
		return s
	}
	return ""
}

// authClassOf maps a manifest mechanism to the Go class that verifies it. ok is false for
// a mechanism with no HTTP class (a websocket's first message, "unknown").
func authClassOf(mechanism string) (class apix.AuthClass, ok bool) {
	switch mechanism {
	case "public":
		return apix.AuthNone, true
	case "firebase_id_token":
		return apix.AuthFirebaseUser, true
	case "admin_key_uid_prefix":
		return apix.AuthAdminKeyUID, true
	case "admin_key":
		return apix.AuthAdminKey, true
	case "developer_api_key":
		return apix.AuthDevAPIKey, true
	case "mcp_api_key":
		return apix.AuthMCPKey, true
	case "mcp_oauth":
		return apix.AuthMCPOAuth, true
	case "service_oidc", "google_compute_identity_token":
		return apix.AuthInternalOIDC, true
	case "lifecycle_email_token", "webhook_signature", "plugin_capability", "beta_promotion_token", "codemagic_submission_token",
		"desktop_preview_publish_key":
		return apix.AuthSignedToken, true
	}
	return "", false
}

// differences lists how a route's Policy disagrees with its manifest entry.
func differences(policy apix.Policy, entry manifestPolicy) []string {
	var out []string
	if want, claimed := manifestAuth(entry.mechanisms); claimed && !slices.Equal(want, policy.Auth) {
		out = append(out, fmt.Sprintf("Auth is %s, the manifest says %s (%s)",
			classNames(policy.Auth), classNames(want), strings.Join(entry.mechanisms, ", ")))
	}
	compare := func(field, got, want string) {
		if want != "" && want != noClaim && got != want {
			out = append(out, fmt.Sprintf("%s is %q, the manifest says %q", field, got, want))
		}
	}
	compare("RateLimit.Name", policy.RateLimit.Name, entry.rateName)
	compare("RateLimit.Subject", string(policy.RateLimit.Subject), entry.rateSubject)
	if entry.enforcement == string(apix.OutageAllow) || entry.enforcement == string(apix.OutageRefuse) || entry.enforcement == string(apix.OutageNone) {
		compare("RateLimit.Outage", string(policy.RateLimit.Outage), entry.enforcement)
	}
	compare("Timeout", string(policy.Timeout), entry.timeout)
	compare("Surface", string(policy.Surface), entry.surface)
	compare("DataDomain", string(policy.DataDomain), entry.dataDomain)
	if entry.deprecation != "" {
		if deprecated := entry.deprecation != "active"; deprecated != policy.Deprecated {
			out = append(out, fmt.Sprintf("Deprecated is %v, the manifest's deprecation state is %q", policy.Deprecated, entry.deprecation))
		}
	}
	return out
}

// manifestAuth maps the manifest's mechanisms to classes, in order, without repeats.
// claimed is false when the manifest makes no usable claim.
func manifestAuth(mechanisms []string) (classes []apix.AuthClass, claimed bool) {
	for _, mechanism := range mechanisms {
		class, ok := authClassOf(mechanism)
		if !ok {
			return nil, false
		}
		if !slices.Contains(classes, class) {
			classes = append(classes, class)
		}
	}
	return classes, len(classes) > 0
}

func classNames(classes []apix.AuthClass) string {
	names := make([]string, len(classes))
	for i, class := range classes {
		names[i] = class.String()
	}
	return "[" + strings.Join(names, ", ") + "]"
}

// pythonLimit is one literal entry of RATE_POLICIES.
type pythonLimit struct {
	max    int
	window time.Duration
}

// loadRatePolicies reads the literal entries of RATE_POLICIES in
// backend/utils/rate_limit_config.py: lines of the form `"name": (max, window),`. An entry
// whose numbers are an expression is not returned; TestRatePoliciesParseLikePython names them.
func loadRatePolicies(root string) (map[string]pythonLimit, error) {
	src, err := fs.ReadFile(os.DirFS(root), ratePolicyPath)
	if err != nil {
		return nil, err
	}
	_, table, found := strings.Cut(string(src), "RATE_POLICIES: dict[str, tuple[int, int]] = {")
	if !found {
		return nil, errors.New(ratePolicyPath + ": RATE_POLICIES is no longer declared as expected")
	}
	entry := regexp.MustCompile(`^\s+"([^"]+)":\s*\((\d+),\s*(\d+)\),`)
	limits := map[string]pythonLimit{}
	for line := range strings.SplitSeq(table, "\n") {
		if strings.HasPrefix(line, "}") {
			break
		}
		match := entry.FindStringSubmatch(line)
		if match == nil {
			continue
		}
		maximum, maxErr := strconv.Atoi(match[2])
		window, windowErr := strconv.Atoi(match[3])
		if maxErr != nil || windowErr != nil {
			return nil, errors.New(ratePolicyPath + ": a limit does not fit an int")
		}
		limits[match[1]] = pythonLimit{max: maximum, window: time.Duration(window) * time.Second}
	}
	if len(limits) == 0 {
		return nil, errors.New(ratePolicyPath + ": no literal rate policies found")
	}
	return limits, nil
}

// CheckPolicies compares each route's Policy with its entry in
// backend/route_policy_manifest.yaml, and each named rate limit's numbers with
// backend/utils/rate_limit_config.py, and fails the test on a difference. A route with no
// manifest entry is logged as "policy first stated in Go": the unit lists it in its DESIGN
// note, which is how the port pays down the manifest's baseline.
func CheckPolicies(tb testing.TB, unit apix.Unit) {
	tb.Helper()
	manifest, limits := policySources(tb)
	for _, problem := range policyProblems(unit, manifest, limits, tb.Logf) {
		tb.Error(problem)
	}
}

func policySources(tb testing.TB) (map[string]manifestPolicy, map[string]pythonLimit) {
	tb.Helper()
	root, err := repoRoot()
	if err != nil {
		tb.Fatal(err)
	}
	manifest, err := loadManifest(root)
	if err != nil {
		tb.Fatal(err)
	}
	limits, err := loadRatePolicies(root)
	if err != nil {
		tb.Fatal(err)
	}
	return manifest, limits
}

// policyProblems is CheckPolicies without the test: it returns the differences and reports
// what it could not compare through note.
func policyProblems(unit apix.Unit, manifest map[string]manifestPolicy, limits map[string]pythonLimit, note func(string, ...any)) []string {
	var problems []string
	for _, route := range unit.Routes {
		key := route.Method + " " + route.Pattern
		entry, listed := manifest[key]
		if listed {
			problems = append(problems, departures(key, route, &entry)...)
		} else {
			// A departure is from the manifest: a route it does not list (a graduated one
			// included) has nothing to depart from.
			note("%s: policy first stated in Go (no entry in %s)", key, manifestPath)
		}
		for _, difference := range differences(route.Policy, entry) {
			problems = append(problems, key+": "+difference)
		}
		limit := route.Policy.RateLimit
		if limit.Name == "" || limit.Name == apix.NoRateLimit().Name {
			continue
		}
		python, literal := limits[limit.Name]
		switch {
		case !literal:
			note("%s: rate policy %q has no literal entry in %s; its numbers are not compared", key, limit.Name, ratePolicyPath)
		case python.max != limit.Max || python.window != limit.Window:
			problems = append(problems, fmt.Sprintf("%s: rate policy %q is %d per %s, Python's is %d per %s",
				key, limit.Name, limit.Max, limit.Window, python.max, python.window))
		}
	}
	return problems
}

// departures checks the routes whose Go policy deliberately departs from the manifest and
// rewrites entry to the Go representation, so differences compares the rest.
func departures(key string, route apix.Route, entry *manifestPolicy) []string {
	var problems []string
	// Python describes the HTTP entry point. Go verifies the unsubscribe
	// token before admission and charges telemetry, the sync receipt wait
	// (after its flag check, as Python does) and the sync status poll (after
	// its handle check), and Spaces snapshots (after verifying the page token)
	// by UID inside the unit.
	// Require both representations on these routes, including the stricter
	// Go auth class and the unit-owned limiter (no second shell charge).
	switch key {
	case "POST /email/unsubscribe":
		if !slices.Equal(entry.mechanisms, []string{"public"}) || !slices.Equal(route.Policy.Auth, []apix.AuthClass{apix.AuthSignedToken}) {
			problems = append(problems, key+": expected a public link with signed-token admission")
		}
		entry.mechanisms = []string{"lifecycle_email_token"}
	case "GET /v1/users/deletion-status":
		// apix opens the deletion gate only on DataDomain auth; Python files this
		// recovery route under user_profile. Require both, and only with the open gate.
		if entry.dataDomain != string(apix.DomainUserProfile) || route.Policy.Deletion != apix.GateOpen {
			problems = append(problems, key+": expected user_profile in Python and GateOpen in Go")
		}
		entry.dataDomain = string(apix.DomainAuth)
	case "POST /v1/telemetry/client/batches", "POST /v1/telemetry/fleet", "POST /v2/sync-local-files/receipts/wait",
		"GET /v2/sync-local-files/{job_id}", "GET /v1/spaces/{sid}/snapshot":
		if entry.rateSubject != "uid" {
			problems = append(problems, key+": expected UID accounting")
		}
		entry.rateSubject = string(apix.SubjectCustom)
	}
	return problems
}

// Declaration pairs a dependency-free unit with its read-only eligibility.
type Declaration struct {
	Unit         apix.Unit
	ReadOnly     bool
	ApproveCache func(method, pattern string) bool
}

// CheckDeclarations compares the entire inventory against one manifest snapshot.
// The budget is shared by all units, just as it is on a single apix.Server.
func CheckDeclarations(tb testing.TB, declarations []Declaration, budget int) {
	tb.Helper()
	if len(declarations) == 0 {
		return
	}
	manifest, limits := policySources(tb)
	owners := map[string]string{}
	names := map[string]bool{}
	total := 0
	for _, d := range declarations {
		u := d.Unit
		if names[u.Name] || u.Name == "" || len(u.Routes) == 0 {
			tb.Errorf("duplicate or incomplete unit %q", u.Name)
		}
		names[u.Name] = true
		total += u.Series()
		for _, problem := range policyProblems(u, manifest, limits, tb.Logf) {
			tb.Errorf("%s: %s", u.Name, problem)
		}
		for _, r := range u.Routes {
			key := r.Method + " " + r.Pattern
			if owner, found := owners[key]; found {
				tb.Errorf("duplicate route %s in %s and %s", key, owner, u.Name)
			}
			owners[key] = u.Name
			checkEffects(tb, u.Name, key, r, d)
		}
	}
	if total > budget {
		tb.Errorf("registry needs %d series, budget is %d", total, budget)
	}
}

func checkEffects(tb testing.TB, unit, key string, r apix.Route, d Declaration) {
	tb.Helper()
	p, readOnly := r.Policy, d.ReadOnly
	if mode := p.AuthActivity; mode != apix.AuthReadOnly && (readOnly || mode != apix.AuthWithActivityHooks) {
		tb.Errorf("%s: %s has invalid AuthActivity %d (read-only=%t)", unit, key, mode, readOnly)
	}
	effect := p.Effect
	if !effect.Valid() || (readOnly && !r.AllowsReadOnly(d.ApproveCache)) {
		tb.Errorf("%s: %s has invalid Effect %d (read-only=%t)", unit, key, effect, readOnly)
	}
}
