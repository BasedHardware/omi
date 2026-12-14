package rules

import (
	"strings"
	"unicode/utf8"
)

const (
	upperHex = "0123456789ABCDEF"
	// locationSafe is the safe set Starlette's RedirectResponse quotes the Location with.
	locationSafe = ":/%#?=@[]!$&'()*+,;"
	flowIDRunes  = 64
	flowMissing  = "missing"
)

// Quote is Python's urllib.parse.quote: every byte of s outside the unreserved set and safe
// becomes %XX with upper-case hex.
func Quote(s, safe string) string {
	var b strings.Builder
	for i := range len(s) {
		c := s[i]
		alnum := (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
		if alnum || c == '_' || c == '.' || c == '-' || c == '~' || strings.IndexByte(safe, c) >= 0 {
			b.WriteByte(c)
			continue
		}
		b.WriteByte('%')
		b.WriteByte(upperHex[c>>4])
		b.WriteByte(upperHex[c&0x0f])
	}
	return b.String()
}

// QuotePlus is Python's urllib.parse.quote_plus with no safe characters: a space is "+".
func QuotePlus(s string) string {
	return strings.ReplaceAll(Quote(s, " "), " ", "+")
}

// AuthorizeTarget is what a provider's consent URL is built from.
type AuthorizeTarget struct {
	ClientID  string
	BaseURL   string
	SessionID string
	// SelectAccount asks Google for its account chooser. Apple ignores it.
	SelectAccount bool
}

// AuthorizeLocation is the Location header of the 307 to the provider, byte for byte what
// Python sends (routers/auth.py:828-880 through Starlette's RedirectResponse).
func AuthorizeLocation(p Provider, t AuthorizeTarget) string {
	callback := t.BaseURL + p.CallbackPath()
	switch p {
	case ProviderGoogle:
		u := "https://accounts.google.com/o/oauth2/v2/auth?" +
			"client_id=" + Quote(t.ClientID, "/") + "&" +
			"redirect_uri=" + Quote(callback, "/") + "&" +
			"response_type=code&" +
			"scope=" + Quote("openid email profile", "/") + "&" +
			"state=" + Quote(t.SessionID, "/")
		if t.SelectAccount {
			u += "&prompt=select_account"
		}
		return Quote(u, locationSafe)
	case ProviderApple:
		// Python formats this URL without quoting its parts; Starlette quotes the whole.
		return Quote("https://appleid.apple.com/auth/authorize?"+
			"client_id="+t.ClientID+"&"+
			"redirect_uri="+callback+"&"+
			"response_type=code&"+
			"scope=name email&"+
			"response_mode=form_post&"+
			"state="+t.SessionID, locationSafe)
	}
	return ""
}

// CallbackURL appends the one-time code, and the client's state when it has one, to the
// redirect URI's query, keeping its fragment (Python's _build_callback_redirect_url,
// routers/auth.py:239). The scheme is lower-cased, as urlsplit does.
func CallbackURL(redirect RedirectURI, code, state string) string {
	raw := redirect.scheme + redirect.raw[len(redirect.scheme):]
	base, fragment, _ := strings.Cut(raw, "#")
	base, query, _ := strings.Cut(base, "?")
	added := "code=" + QuotePlus(code)
	if state != "" {
		added += "&state=" + QuotePlus(state)
	}
	if query != "" {
		added = query + "&" + added
	}
	out := base + "?" + added
	if fragment != "" {
		out += "#" + fragment
	}
	return out
}

// FlowID is Python's _auth_flow_id_from_state (routers/auth.py:227): the client state up to
// its first "|", cut to 64 characters, or "missing". present is false when the request had
// no state at all.
func FlowID(state string, present bool) string {
	if !present || state == "" {
		return flowMissing
	}
	head, _, _ := strings.Cut(state, "|")
	if utf8.RuneCountInString(head) > flowIDRunes {
		end := 0
		for range flowIDRunes {
			_, size := utf8.DecodeRuneInString(head[end:])
			end += size
		}
		head = head[:end]
	}
	if head == "" {
		return flowMissing
	}
	return head
}

// Denial is how a provider's error on the callback is counted. The set is closed.
type Denial uint8

// The denials.
const (
	// DenialCancelled: the user refused consent (RFC 6749 access_denied).
	DenialCancelled Denial = iota + 1
	// DenialProvider: any other RFC 6749 §4.1.2.1 code, a fault on the provider's side.
	DenialProvider
	// DenialOther: text that is not one of the RFC codes.
	DenialOther
)

// ClassifyDenial bounds the provider's error parameter, which is free text from the
// network, to a closed set (Python's _bounded_provider_error, routers/auth.py:277).
func ClassifyDenial(errorParam string) Denial {
	normalized := strings.ReplaceAll(strings.ToLower(strings.TrimSpace(errorParam)), " ", "_")
	switch normalized {
	case "access_denied":
		return DenialCancelled
	case "invalid_request", "invalid_scope", "unauthorized_client", "unsupported_response_type",
		"server_error", "temporarily_unavailable":
		return DenialProvider
	}
	return DenialOther
}
