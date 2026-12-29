package rules

import (
	"errors"
	"slices"
	"strings"
)

const (
	detailRedirectRequired  = "redirect_uri is required"
	detailRedirectNoScheme  = "redirect_uri must include a scheme"
	detailRedirectLoopback  = "HTTP redirect_uri must point at loopback (localhost, 127.0.0.1, or ::1)"
	detailRedirectMalformed = "redirect_uri is malformed"
	schemeHTTP              = "http"
	maxPort                 = 65535
)

// Schemes is the allow-list of custom URL schemes that may receive a code.
type Schemes struct {
	names []string
	// named also allows each name followed by "-" and a build name.
	named bool
}

// DefaultSchemes is what the Omi apps register: omi, or omi-<name> for the desktop, beta,
// development and named test builds.
func DefaultSchemes() Schemes { return Schemes{names: []string{"omi"}, named: true} }

// NewSchemes builds an allow-list. A name must be a well-formed scheme, and may not be http
// (which has its own loopback rule) or a scheme a browser fetches or executes.
func NewSchemes(names []string) (Schemes, error) {
	out := make([]string, 0, len(names))
	for _, name := range names {
		lower := strings.ToLower(name)
		if !validScheme(lower) || lower == schemeHTTP || browserScheme(lower) {
			return Schemes{}, errors.New("rules: a redirect scheme must be a custom app scheme")
		}
		if !slices.Contains(out, lower) {
			out = append(out, lower)
		}
	}
	if len(out) == 0 {
		return Schemes{}, errors.New("rules: the redirect scheme allow-list is empty")
	}
	return Schemes{names: out}, nil
}

func (s Schemes) has(scheme string) bool {
	return slices.ContainsFunc(s.names, func(name string) bool {
		return scheme == name || s.named && strings.HasPrefix(scheme, name+"-")
	})
}

// Names returns the allowed schemes.
func (s Schemes) Names() []string { return slices.Clone(s.names) }

// RedirectURI is a redirect URI that passed ParseRedirectURI. The zero value is not one.
type RedirectURI struct {
	raw    string
	scheme string
}

// String is the value exactly as the client sent it.
func (r RedirectURI) String() string { return r.raw }

// Scheme is the lower-cased scheme.
func (r RedirectURI) Scheme() string { return r.scheme }

// Valid reports whether r came from ParseRedirectURI.
func (r RedirectURI) Valid() bool { return r.scheme != "" }

// ParseRedirectURI accepts exactly two shapes: an http URI whose origin is a loopback host
// written as localhost, 127.0.0.1 or [::1], and a URI whose scheme is in allowed. The whole
// value must be printable ASCII, so what is checked here is what a browser later navigates
// to. Everything else is refused, with Python's detail where Python refuses too.
func ParseRedirectURI(raw string, allowed Schemes) (RedirectURI, *Refusal) {
	if raw == "" {
		return RedirectURI{}, &Refusal{Cause: CauseRedirectMissing, Detail: detailRedirectRequired}
	}
	if !printableASCII(raw) {
		return RedirectURI{}, &Refusal{Cause: CauseRedirectMalformed, Detail: detailRedirectMalformed}
	}
	colon := strings.IndexByte(raw, ':')
	if colon <= 0 || !validScheme(strings.ToLower(raw[:colon])) {
		return RedirectURI{}, &Refusal{Cause: CauseRedirectMalformed, Detail: detailRedirectNoScheme}
	}
	scheme, rest := strings.ToLower(raw[:colon]), raw[colon+1:]
	if scheme == schemeHTTP {
		if !loopbackOrigin(rest) {
			return RedirectURI{}, &Refusal{Cause: CauseRedirectNotLoopback, Detail: detailRedirectLoopback}
		}
		return RedirectURI{raw: raw, scheme: scheme}, nil
	}
	if browserScheme(scheme) || !allowed.has(scheme) {
		return RedirectURI{}, &Refusal{
			Cause:  CauseRedirectScheme,
			Detail: "redirect_uri scheme '" + scheme + "' is not permitted",
		}
	}
	if after, ok := strings.CutPrefix(rest, "//"); ok && authority(after) == "" {
		// scheme:///path has no authority; Python's urlunsplit rewrites it when it appends the
		// code, so the value that would be navigated to is not the value that was checked.
		return RedirectURI{}, &Refusal{Cause: CauseRedirectMalformed, Detail: detailRedirectMalformed}
	}
	return RedirectURI{raw: raw, scheme: scheme}, nil
}

// printableASCII reports whether s is only 0x21 to 0x7E without a backslash: no space, no
// control character, nothing a URL parser might drop or read as a separator.
func printableASCII(s string) bool {
	for i := range len(s) {
		if c := s[i]; c < 0x21 || c > 0x7e || c == '\\' {
			return false
		}
	}
	return true
}

// validScheme is RFC 3986: an ASCII letter, then ASCII letters, digits, "+", "-" or ".".
func validScheme(lower string) bool {
	if lower == "" || lower[0] < 'a' || lower[0] > 'z' {
		return false
	}
	for i := range len(lower) {
		c := lower[i]
		letter, digit := c >= 'a' && c <= 'z', c >= '0' && c <= '9'
		if !letter && !digit && c != '+' && c != '-' && c != '.' {
			return false
		}
	}
	return true
}

// browserScheme is Python's _FORBIDDEN_REDIRECT_SCHEMES (routers/auth.py:53): schemes a
// browser fetches from a remote host or executes.
func browserScheme(scheme string) bool {
	switch scheme {
	case "https", "javascript", "data", "vbscript", "file", "blob", "filesystem", "about":
		return true
	}
	return false
}

// authority is the part of a "//"-prefixed remainder before the path, query or fragment.
func authority(afterSlashes string) string {
	if end := strings.IndexAny(afterSlashes, "/?#"); end >= 0 {
		return afterSlashes[:end]
	}
	return afterSlashes
}

// loopbackOrigin reports whether the remainder of an http URI after "http:" is
// "//" host [":" port] followed by nothing or a path, query or fragment, where host is one of
// the three loopback spellings and there is no userinfo.
func loopbackOrigin(rest string) bool {
	after, ok := strings.CutPrefix(rest, "//")
	if !ok {
		return false
	}
	auth := authority(after)
	host, port := auth, ""
	switch {
	case strings.HasPrefix(auth, "["):
		end := strings.IndexByte(auth, ']')
		if end < 0 {
			return false
		}
		host, port = auth[:end+1], auth[end+1:]
	case strings.Contains(auth, ":"):
		at := strings.IndexByte(auth, ':')
		host, port = auth[:at], auth[at:]
	}
	switch strings.ToLower(host) {
	case "localhost", "127.0.0.1", "[::1]":
	default:
		return false
	}
	return port == "" || validPort(port)
}

// validPort accepts ":" followed by 1 to 5 digits naming a port up to 65535.
func validPort(port string) bool {
	digits := port[1:]
	if port[0] != ':' || digits == "" || len(digits) > 5 {
		return false
	}
	n := 0
	for i := range len(digits) {
		if digits[i] < '0' || digits[i] > '9' {
			return false
		}
		n = n*10 + int(digits[i]-'0')
	}
	return n <= maxPort
}
