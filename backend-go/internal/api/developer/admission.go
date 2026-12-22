package developer

import (
	"context"
	"errors"
	"maps"
	"slices"
	"strconv"
	"strings"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func admit(ctx context.Context, call apix.Call, p Ports, policy routePolicy, in apix.Input) (map[string]string, *apix.Error) {
	headers := make(map[string]string)
	fences := []Fence{p.Fences.Cutover, p.Fences.Directory}
	if policy.auth == apix.AuthDevAPIKey {
		fences = append(fences, p.Fences.DailyCap)
	}
	for _, fence := range fences {
		add, refusal := fence(ctx, call, in)
		maps.Copy(headers, add)
		if refusal != nil {
			return headers, refusal
		}
	}
	principal := call.Principal()
	if policy.scope != "" && !rules.HasScope(principal.Scopes, policy.scope) {
		return headers, &apix.Error{
			Status: 403, Reason: apix.ReasonForbidden, Detail: "Insufficient permissions. Required scope: " + policy.scope,
		}
	}
	for _, limit := range policy.buckets {
		if refusal := take(ctx, call, p.Limits, limit); refusal != nil {
			return headers, refusal
		}
	}
	return headers, nil
}

func take(ctx context.Context, call apix.Call, limiter RateBucket, limit apix.RateLimit) *apix.Error {
	principal := call.Principal()
	id := KeyID(principal)
	if id == "" {
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Missing API key identity"}
	}
	key := principal.RateKey
	if limit.Name == "dev:key_read" {
		key = "app:developer_api:key:" + id
	}
	count, err := limiter(ctx, call, limit, key)
	if err != nil || count.Current < 1 || count.Max < 1 {
		return &apix.Error{Status: 503, Reason: apix.ReasonLimiterUnavailable, Detail: "Rate limiter unavailable"}
	}
	if count.Current <= count.Max || count.Shadow {
		return nil
	}
	retry := strconv.FormatInt(max(0, count.TTLSeconds), 10)
	return &apix.Error{
		Status: 429, Reason: apix.ReasonRateLimited, Detail: "Rate limit exceeded. Try again in " + retry + "s.",
		Header: map[string]string{
			"X-RateLimit-Limit": strconv.FormatInt(count.Max, 10), "X-RateLimit-Remaining": "0", "Retry-After": retry,
		},
	}
}

func withHeaders(err error, headers map[string]string) error {
	var refused *apix.Error
	if !errors.As(err, &refused) || len(headers) == 0 {
		return err
	}
	copyRefusal := *refused
	maps.Copy(headers, refused.Header)
	copyRefusal.Header = headers
	return &copyRefusal
}

// checkQueryNames mirrors external_read_contract. Compatibility routes still
// reject search terms in noSearch, even without a name enumerator.
func checkQueryNames(path string, names []string) (int, *apix.Error) {
	var allowed []string
	strict := false
	switch path {
	case userPath + "profile", userPath + "people":
		strict = true
	case userPath + "screen-activity":
		strict = true
		allowed = []string{"start_date", "end_date", "app", "limit", "cursor"}
	case userPath + "memories":
		allowed = []string{"limit", "offset", "categories"}
	case userPath + "conversations":
		allowed = []string{"start_date", "end_date", "categories", "limit", "offset", "include_transcript", "folder_id", "starred", "cursor"}
	case userPath + "conversations/{conversation_id}":
		allowed = []string{"include_transcript"}
	default:
		return 0, nil
	}
	ignored := make(map[string]struct{})
	for _, name := range names {
		if slices.Contains(allowed, name) || cacheBuster(name) {
			continue
		}
		if strict {
			return 0, badRequest("Unknown query parameter. Check the documented parameters.")
		}
		ignored[name] = struct{}{}
	}
	return len(ignored), nil
}

func cacheBuster(name string) bool {
	if name == "_" {
		return true
	}
	normalized := strings.Map(func(r rune) rune {
		if unicode.IsLetter(r) || unicode.IsNumber(r) {
			return unicode.ToLower(r)
		}
		return -1
	}, name)
	switch normalized {
	case "t", "ts", "timestamp", "cb", "cachebust", "cachebuster":
		return true
	}
	return false
}
