package chatsessions

import (
	"encoding/json"
	"math"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Rating distinguishes a cleared vote from an explicit mobile zero.
type Rating struct {
	ID, Reason, Comment, Surface, Platform, Version, Build string
	Value                                                  *int64
	Desktop                                                bool
}

func ratingRoute(store MobileStore, desktop bool) apix.Route {
	path := "/v2/messages/{message_id}/rating"
	if desktop {
		path = "/v2/desktop/messages/{message_id}/rating"
	}
	r := route(apix.EffectMutation, "PATCH", path, true, func(in apix.Input) (Rating, *apix.Error) { return decodeRating(in, desktop) }, store.Rate)
	if !desktop {
		r.Policy.Headers = []string{"X-App-Version", "X-App-Build", "X-App-Platform"}
	}
	return r
}

func decodeRating(in apix.Input, desktop bool) (Rating, *apix.Error) {
	f, err := bodyObject(in)
	if err != nil {
		return Rating{}, err
	}
	var v validation
	r := Rating{ID: in.Path("message_id"), Desktop: desktop, Platform: "desktop", Surface: "chat_text"}
	if desktop {
		r.Value = v.bodyInt(f["rating"], "rating", -1, 1)
		if version := v.optionalString(f, "app_version", len(in.Body)); version != nil {
			r.Version = *version
		}
	} else {
		r.Value = v.bodyInt(f["rating"], "rating", math.MinInt64, math.MaxInt64)
		if strings.EqualFold(strings.TrimSpace(in.Header("X-App-Platform")), "mobile") {
			r.Platform = "mobile"
		}
		r.Version = in.Header("X-App-Version")
		r.Build = in.Header("X-App-Build")
	}
	if raw := f["reason"]; raw != nil && string(raw) != "null" {
		reasons := []string{"too_verbose", "incorrect_or_hallucination", "not_helpful_or_irrelevant", "didnt_follow_instructions", "other", "not_about_me", "already_done", "wrong_facts", "bad_timing", "not_useful"}
		if json.Unmarshal(raw, &r.Reason) != nil || !slices.Contains(reasons, r.Reason) {
			expected := "'" + strings.Join(reasons[:len(reasons)-1], "', '") + "' or 'not_useful'"
			v.issue("enum", "body", "reason", "Input should be "+expected, raw)
			v.issues[len(v.issues)-1].Context = map[string]any{"expected": expected}
		}
	}
	if comment := v.optionalString(f, "comment", 1000); comment != nil {
		r.Comment = strings.TrimSpace(*comment)
	}
	if desktop && f["surface"] != nil {
		if surface := v.required(f, "surface", len(in.Body)); surface != nil {
			v.pattern("surface", *surface, "^(text|voice|notification)$")
			r.Surface = "chat_" + *surface
		}
	}
	if err := v.err(); err != nil {
		return Rating{}, err
	}
	if desktop && r.Value != nil && *r.Value == 0 {
		return Rating{}, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Rating must be 1, -1, or null"}
	}
	return r, nil
}
