package mcpoauth

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"html"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The API layer cannot import net/url. Form values use application/x-www-form-urlencoded.
func escape(s string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		c := s[i]
		switch {
		case safe(c):
			b.WriteByte(c)
		case c == ' ':
			b.WriteByte('+')
		default:
			b.WriteByte('%')
			b.WriteByte(hex[c>>4])
			b.WriteByte(hex[c&15])
		}
	}
	return b.String()
}
func safe(c byte) bool {
	return c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || strings.IndexByte("-._~", c) >= 0
}
func unescape(v string) string {
	var b strings.Builder
	for i := 0; i < len(v); i++ {
		if v[i] == '%' && i+2 < len(v) {
			n, err := strconv.ParseUint(v[i+1:i+3], 16, 8)
			if err == nil {
				b.WriteByte(byte(n))
				i += 2
				continue
			}
		}
		if v[i] == '+' {
			b.WriteByte(' ')
		} else {
			b.WriteByte(v[i])
		}
	}
	return b.String()
}
func form(raw string) map[string]string {
	d := map[string]string{}
	for part := range strings.SplitSeq(raw, "&") {
		k, v, ok := strings.Cut(part, "=")
		if ok {
			d[unescape(k)] = unescape(v)
		}
	}
	return d
}
func noStore() map[string]string {
	return map[string]string{"Cache-Control": "no-store", "Pragma": "no-cache"}
}
func oauthError(status int, kind, description string) output {
	o := output{Status: status, Body: object{"error": kind, "error_description": description}, Header: noStore(), Reason: rejected}
	if status == 503 {
		o.Header["Retry-After"] = "30"
	}
	return o
}
func pkce(s string) bool {
	if len(s) < 43 || len(s) > 128 {
		return false
	}
	for i := range len(s) {
		if !safe(s[i]) {
			return false
		}
	}
	return true
}
func (client Client) accepts(secret string) bool {
	if client.Disabled {
		return false
	}
	if client.Method == "none" {
		return secret == ""
	}
	return client.Method == "client_secret_post" && secret != "" && hmac.Equal([]byte(client.SecretHash), []byte(fmt.Sprintf("%x", sha256.Sum256([]byte(secret)))))
}
func (client Client) permits(r string) bool {
	for _, v := range client.Resources {
		if strings.TrimSuffix(v, "/sse") == strings.TrimSuffix(r, "/sse") {
			return true
		}
	}
	return false
}
func (p Ports) token(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	f := form(string(in.Body))
	if strings.HasPrefix(strings.ToLower(in.Header("Content-Type")), "application/json") {
		f = map[string]string{}
		if json.Unmarshal(in.Body, &f) != nil || f == nil {
			return oauthResponse(oauthError(400, "invalid_request", "Invalid request body"))
		}
	}
	client, ok := p.Clients[f["client_id"]]
	if !ok || !client.accepts(f["client_secret"]) {
		return oauthResponse(oauthError(401, "invalid_client", "Invalid client"))
	}
	description := "Invalid authorization code"
	switch f["grant_type"] {
	case "authorization_code":
		if f["code"] == "" || f["redirect_uri"] == "" || f["code_verifier"] == "" {
			return oauthResponse(oauthError(400, "invalid_request", "code, redirect_uri, and code_verifier are required"))
		}
	case "refresh_token":
		if f["refresh_token"] == "" {
			return oauthResponse(oauthError(400, "invalid_request", "refresh_token is required"))
		}
		description = "Invalid refresh token"
	default:
		return oauthResponse(oauthError(400, "unsupported_grant_type", "grant_type must be authorization_code or refresh_token"))
	}
	if v, ok := f["resource"]; ok && !client.permits(v) {
		return oauthResponse(oauthError(400, "invalid_target", "Invalid resource"))
	}
	if f["grant_type"] == "authorization_code" && !pkce(f["code_verifier"]) {
		return oauthResponse(oauthError(400, "invalid_grant", description))
	}
	tokens, err := p.Store(ctx, c, "").Exchange(f)
	if err != nil {
		return oauthResponse(oauthError(503, "temporarily_unavailable", "Token store is unavailable"))
	}
	if len(tokens) == 0 {
		return oauthResponse(oauthError(400, "invalid_grant", description))
	}
	return output{Body: tokens, Header: noStore()}, nil
}
func redirectURI(f map[string]string, issuer, code, kind, description string) string {
	raw, fragment, has := strings.Cut(f["redirect_uri"], "#")
	base, q, _ := strings.Cut(raw, "?")
	values := form(q)
	for _, k := range []string{"code", "error", "error_description", "error_uri", "iss", "state"} {
		delete(values, k)
	}
	parts := []string{}
	for k, v := range values {
		parts = append(parts, escape(k)+"="+escape(v))
	}
	slices.Sort(parts)
	for _, pair := range [][2]string{{"code", code}, {"error", kind}, {"error_description", description}, {"state", f["state"]}, {"iss", issuer}} {
		if pair[1] != "" {
			parts = append(parts, pair[0]+"="+escape(pair[1]))
		}
	}
	result := base + "?" + strings.Join(parts, "&")
	if has {
		result += "#" + fragment
	}
	return result
}
func consentScopes(client Client, id, scope string) []string {
	allowed := client.Scopes
	if len(allowed) == 0 {
		allowed = supported()
	}
	scopes := strings.Fields(scope)
	if len(scopes) == 0 {
		for _, v := range allowed {
			if strings.HasSuffix(v, ".read") {
				scopes = append(scopes, v)
			}
		}
	}
	for _, v := range scopes {
		if !slices.Contains(allowed, v) || !slices.Contains(supported(), v) {
			return nil
		}
	}
	if chatgpt := rules.Connectors()["chatgpt"]; slices.Contains(chatgpt.ClientIDs, id) {
		for _, s := range chatgpt.RequiredScopes {
			if slices.Contains(allowed, s) {
				scopes = append(scopes, s)
			}
		}
	}
	slices.Sort(scopes)
	return slices.Compact(scopes)
}
func (p Ports) authorize(post bool) handler {
	return func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
		f, bad := p.consentInput(in, post)
		if bad != nil {
			return output{}, bad
		}
		return p.consent(ctx, c, post, f)
	}
}
func (p Ports) consentInput(in apix.Input, post bool) (map[string]string, *apix.Error) {
	f := form(string(in.Body))
	where := "body"
	if !post {
		where = "query"
		for _, k := range []string{"response_type", "client_id", "redirect_uri", "resource", "state", "scope", "code_challenge", "code_challenge_method"} {
			if v := in.Query(k); len(v) > 0 {
				f[k] = last(v)
			}
		}
	}
	for _, k := range []string{"response_type", "client_id", "redirect_uri"} {
		if _, ok := f[k]; !ok {
			return nil, missing(where, k)
		}
	}
	if post && f["firebase_id_token"] == "" {
		return nil, missing("body", "firebase_id_token")
	}
	if f["resource"] == "" {
		f["resource"] = p.Resource
	}
	return f, nil
}
func (p Ports) consent(ctx context.Context, c apix.Call, post bool, f map[string]string) (output, error) {
	client, ok := p.Clients[f["client_id"]]
	trusted := ok && !client.Disabled && slices.Contains(client.Redirects, f["redirect_uri"])
	fail := func(kind, msg string) output {
		if !trusted {
			return oauthError(400, kind, "Invalid authorization request")
		}
		uri := redirectURI(f, p.Issuer, "", kind, msg)
		if post {
			return output{Body: object{"redirect_uri": uri}}
		}
		return output{Status: 302, Header: map[string]string{"Location": uri}}
	}
	if f["response_type"] != "code" {
		return fail("unsupported_response_type", "response_type must be code"), nil
	}
	if !trusted {
		return fail("invalid_request", ""), nil
	}
	if !client.permits(f["resource"]) {
		return fail("invalid_target", "Invalid resource"), nil
	}
	if !pkce(f["code_challenge"]) || f["code_challenge_method"] != "S256" {
		return fail("invalid_request", "PKCE S256 is required"), nil
	}
	scopes := consentScopes(client, f["client_id"], f["scope"])
	if len(scopes) == 0 {
		return fail("invalid_scope", "Unsupported scope requested"), nil
	}
	if !post {
		return page("<h1>Authorize " + html.EscapeString(f["client_id"]) + "</h1><p>" + strings.Join(scopes, " ") + "</p>"), nil
	}
	uid, err := p.Accounts.VerifyFirebase(ctx, c, f["firebase_id_token"])
	if err != nil || uid == "" {
		return oauthResponse(oauthError(401, "access_denied", "Invalid Omi sign-in token"))
	}
	code, err := p.Store(ctx, c, uid).Consent(f["client_id"], f["redirect_uri"], f["resource"], f["code_challenge"], scopes)
	if err != nil {
		return output{}, err
	}
	return output{Body: object{"redirect_uri": redirectURI(f, p.Issuer, code, "", "")}}, nil
}

func oauthResponse(o output) (output, error) { return o, nil }
