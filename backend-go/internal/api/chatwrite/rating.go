package chatwrite

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// deviceJSON uses json.dumps spacing and ASCII escaping for the byte budget.
func deviceJSON(raw []byte) (string, error) {
	var compact bytes.Buffer
	if err := json.Compact(&compact, raw); err != nil {
		return "", err
	}
	var out strings.Builder
	quoted, escape := false, false
	for _, r := range compact.String() {
		if r > 126 {
			for _, unit := range utf16.Encode([]rune{r}) {
				fmt.Fprintf(&out, "\\u%04x", unit)
			}
		} else {
			out.WriteRune(r)
		}
		if !quoted && (r == ':' || r == ',') {
			out.WriteByte(' ')
		}
		if !escape && r == '"' {
			quoted = !quoted
		}
		escape = !escape && r == '\\'
	}
	return out.String(), nil
}

func ratingInput(in apix.Input) (Fields, error) {
	body, err := decode(in)
	if err != nil {
		return nil, err
	}
	rating, err := optional[int64](body, "rating", "int_parsing")
	if err != nil {
		var numeric string
		if json.Unmarshal(body["rating"], &numeric) != nil {
			return nil, err
		}
		n, e := strconv.ParseInt(strings.TrimSpace(numeric), 10, 64)
		if e != nil {
			return nil, err
		}
		rating = &n
	}
	reason, err := optional[string](body, "reason", "enum")
	if err != nil {
		return nil, err
	}
	reasons := []string{"too_verbose", "incorrect_or_hallucination", "not_helpful_or_irrelevant", "didnt_follow_instructions", "other", "not_about_me", "already_done", "wrong_facts", "bad_timing", "not_useful"}
	if reason != nil && !slices.Contains(reasons, *reason) {
		return nil, invalid("enum", "reason")
	}
	comment, err := optional[string](body, "comment", "string_type")
	if err != nil {
		return nil, err
	}
	data := Fields{"value": int64(0), "platform": "desktop", "rating": nil}
	if rating != nil {
		data["value"], data["rating"] = *rating, *rating
	}
	if reason != nil {
		data["reason"] = *reason
	}
	if comment != nil {
		if utf8.RuneCountInString(*comment) > 1000 {
			return nil, invalid("string_too_long", "comment")
		}
		if s := strings.TrimSpace(*comment); s != "" {
			data["comment"] = s
		}
	}
	if strings.EqualFold(strings.TrimSpace(in.Header("X-App-Platform")), "mobile") {
		data["platform"] = "mobile"
	}
	version := []rune(strings.TrimSpace(in.Header("X-App-Version")))
	if len(version) > 0 {
		data["app_version"] = string(version[:min(len(version), 64)])
	}
	if build := appBuild(in.Header("X-App-Build"), string(version)); build != "" {
		data["app_build"] = build
	}
	return data, nil
}

func appBuild(values ...string) string {
	var fallback string
	pattern := regexp.MustCompile(`^[0-9]+(\.[0-9]+){1,3}$`)
	for _, raw := range values {
		s := strings.TrimSpace(raw)
		if len(s) > 64 {
			continue
		}
		if _, part, ok := strings.Cut(s, "+"); ok {
			s = part
		}
		if n, err := strconv.ParseUint(s, 10, 63); err == nil {
			return strconv.FormatUint(n, 10)
		}
		if pattern.MatchString(s) && fallback == "" {
			fallback = s
		}
	}
	return fallback
}

func (p Ports) rate(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	data, err := ratingInput(in)
	if err != nil {
		return apix.Output{}, err
	}
	id := in.Path("message_id")
	data["created_at"] = p.Clock.Now().UTC()
	data["id"] = uuid(c.Operation("feedback:" + id))
	run, err := p.Messages.Rate(ctx, c, id, data)
	if err != nil {
		return apix.Output{}, err
	}
	if run != "" {
		score := 0.5
		if data["rating"] == int64(1) {
			score = 1
		} else if data["rating"] == int64(-1) {
			score = 0
		}
		p.Services.Feedback(ctx, c, run, score)
	}
	return apix.Output{Body: Fields{"status": "ok"}}, nil
}
