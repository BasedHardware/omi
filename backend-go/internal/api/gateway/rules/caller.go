package rules

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

// Caller is what service authentication established: which internal service is calling and
// which end user it says it is acting for. The gateway does not authenticate the end user;
// it trusts an authenticated service's assertion.
type Caller struct {
	Name           string
	UserUID        string
	TenantID       string
	HasTenant      bool
	UsageFeature   string
	AppPlatform    string
	ProductLane    string
	HasProductLane bool
	ClientPlatform string
	HasClient      bool
}

// Denial is why service authentication refused a request. The set is closed.
type Denial uint8

// The denials, in the order the checks run.
const (
	Admitted Denial = iota
	DenyNotConfigured
	DenyInvalidToken
	DenyMissingCaller
	DenyInvalidCaller
	DenyCallerNotAllowed
)

// Header is one optional request header.
type Header struct {
	Value   string
	Present bool
}

// Admission is everything the auth decision reads.
type Admission struct {
	// TokenConfigured is false when the deployment has no service token.
	TokenConfigured bool
	// TokenMatches is the constant-time comparison of the bearer token, done by the caller
	// of this rule because comparing secrets is not a pure-library operation.
	TokenMatches bool
	Allowed      []string

	Caller, UserUID, TenantID, UsageFeature  Header
	AppPlatform, ProductLane, ClientPlatform Header

	// Lanes and Platforms are the closed desktop attribution vocabularies.
	Lanes, Platforms []string
}

// Admit decides who is calling. The order of checks is the order Python reports them in.
func Admit(in Admission) (Caller, Denial) {
	if !in.TokenConfigured {
		return Caller{}, DenyNotConfigured
	}
	if !in.TokenMatches {
		return Caller{}, DenyInvalidToken
	}
	if !in.Caller.Present || PyStrip(in.Caller.Value) == "" {
		return Caller{}, DenyMissingCaller
	}
	name := strings.ToLower(PyStrip(in.Caller.Value))
	uid, uidOK := optional(in.UserUID, 256)
	tenant, tenantOK := optional(in.TenantID, 128)
	feature, featureOK := optional(in.UsageFeature, 128)
	if !validName(name) || !uidOK || !tenantOK || !featureOK || !validFeature(feature) || !OwnerID(uid, true) {
		return Caller{}, DenyInvalidCaller
	}
	if !contains(in.Allowed, name) {
		return Caller{}, DenyCallerNotAllowed
	}
	caller := Caller{Name: name, UserUID: uid, TenantID: tenant, HasTenant: tenant != "", UsageFeature: feature}
	caller.AppPlatform = closedOr(in.AppPlatform, []string{"desktop", "mobile", "web"}, "")
	caller.ProductLane, caller.HasProductLane = closedOr(in.ProductLane, in.Lanes, "unknown"), in.ProductLane.Present
	caller.ClientPlatform, caller.HasClient = closedOr(in.ClientPlatform, in.Platforms, "unknown"), in.ClientPlatform.Present
	return caller, Admitted
}

// Bearer extracts the token from an Authorization header. The scheme is case-insensitive
// and must be followed by exactly one space before a non-blank token.
func Bearer(header string, present bool) (string, bool) {
	if !present {
		return "", false
	}
	scheme, token, found := strings.Cut(PyStrip(header), " ")
	if !found || !strings.EqualFold(scheme, "bearer") {
		return "", false
	}
	token = PyStrip(token)
	return token, token != ""
}

// AllowedCallers parses LLM_GATEWAY_ALLOWED_CALLERS. An unset, blank or empty list means the
// default callers: a typo can not lock every caller out or let everyone in.
func AllowedCallers(configured string) []string {
	var out []string
	for item := range strings.SplitSeq(configured, ",") {
		if name := strings.ToLower(PyStrip(item)); name != "" && !contains(out, name) {
			out = append(out, name)
		}
	}
	if len(out) == 0 {
		return []string{"backend", "pusher"}
	}
	return out
}

// OwnerID reports whether uid can name a Firestore document under users/. An empty uid is
// accepted only when allowEmpty: an unattributed call is legal, a keyed one is not.
func OwnerID(uid string, allowEmpty bool) bool {
	if uid == "" {
		return allowEmpty
	}
	if uid == "." || uid == ".." || strings.ContainsAny(uid, `/\`) {
		return false
	}
	return !strings.HasPrefix(uid, "__") || !strings.HasSuffix(uid, "__")
}

func optional(h Header, limit int) (string, bool) {
	if !h.Present {
		return "", true
	}
	value := PyStrip(h.Value)
	return value, utf8.RuneCountInString(value) <= limit
}

func validName(name string) bool {
	if name == "" || utf8.RuneCountInString(name) > 64 || name[0] < 'a' || name[0] > 'z' {
		return false
	}
	for _, r := range name {
		if (r < 'a' || r > 'z') && (r < '0' || r > '9') && r != '_' && r != '-' {
			return false
		}
	}
	return true
}

func validFeature(feature string) bool {
	for _, r := range feature {
		letter := (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z')
		if !letter && (r < '0' || r > '9') && r != '_' && r != '.' && r != '-' {
			return false
		}
	}
	return true
}

func closedOr(h Header, allowed []string, otherwise string) string {
	if !h.Present {
		return ""
	}
	value := strings.ToLower(PyStrip(h.Value))
	if contains(allowed, value) {
		return value
	}
	return otherwise
}

func contains(list []string, want string) bool {
	for _, item := range list {
		if item == want {
			return true
		}
	}
	return false
}

// PyStrip is Python's str.strip(): Unicode whitespace plus the four ASCII separator
// controls that str.isspace accepts and Go's unicode.IsSpace does not.
func PyStrip(s string) string {
	return strings.TrimFunc(s, func(r rune) bool {
		return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
	})
}
