package adminopstail

import (
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"slices"
	"strings"
)

// number reads a Firestore integer, truncating a double as Python's int() does.
func number(v any, fallback int64) int64 {
	switch n := v.(type) {
	case int64:
		return n
	case float64:
		return int64(n)
	}
	return fallback
}

func matches(doc Object, uid, channel string, build int) bool {
	a := object(doc["audience"])
	channels := array(a["channels"])
	if len(channels) > 0 && !slices.Contains(channels, any(channel)) {
		return false
	}
	// Python compares min_build without int(), so a double keeps its fraction.
	minBuild, ok := a["min_build"].(float64)
	if !ok {
		minBuild = float64(number(a["min_build"], 0))
	}
	if build != 0 && minBuild != 0 && float64(build) < minBuild {
		return false
	}
	digest := sha256.Sum256([]byte(fmt.Sprint(doc["id"]) + ":" + uid))
	return int64(binary.BigEndian.Uint32(digest[:4])%100) < number(a["rollout_pct"], 100)
}

func prompts(docs []Object, uid, channel string, build int) []Object {
	out := []Object{}
	for _, doc := range docs {
		id := text(doc["id"])
		kind := text(doc["type"])
		question := text(doc["question"])
		if id == "" || question == "" || !slices.Contains([]string{"stars", "nps", "choice", "banner"}, kind) || !matches(doc, uid, channel, build) {
			continue
		}
		cta, trigger := object(doc["cta"]), object(doc["trigger"])
		k := text(trigger["kind"])
		if k == "" {
			k = "app_launch"
		}
		daily := number(doc["max_per_day"], 1)
		if daily == 0 {
			daily = 1
		}
		opts := []string{}
		for _, o := range array(doc["options"]) {
			if len(opts) == 6 {
				break
			}
			opts = append(opts, fmt.Sprint(o))
		}
		out = append(out, Object{"id": id, "type": kind, "question": question, "options": opts, "cta_label": cta["label"], "cta_url": cta["url"],
			"trigger_kind": k, "trigger_count": number(trigger["count"], 0), "max_per_day": daily})
	}
	slices.SortFunc(out, func(a, b Object) int { return strings.Compare(fmt.Sprint(a["id"]), fmt.Sprint(b["id"])) })
	return out
}
