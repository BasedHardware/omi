package apidreplay

import (
	"context"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func (w window) maskEpochNanos(x string) string {
	return epochNanos.ReplaceAllStringFunc(x, func(m string) string {
		digits := strings.TrimFunc(m, func(r rune) bool { return r < '0' || r > '9' })
		n, err := strconv.ParseInt(digits, 10, 64)
		if err != nil || !w.inside(float64(n)/1e9) {
			return m
		}
		return strings.Replace(m, digits, serverTime, 1)
	})
}

func replayRedisValue(ctx context.Context, t *testing.T, rdb *redisx.Client, key, kind string) any {
	t.Helper()
	var value any
	switch kind {
	case "string":
		text, _, getErr := rdb.Get(ctx, key)
		if getErr != nil {
			t.Fatal(getErr)
		}
		value = text
	case "zset":
		items, readErr := rdb.Do(ctx, "ZRANGE", key, "0", "-1", "WITHSCORES")
		if readErr != nil {
			t.Fatal(readErr)
		}
		var pairs [][]any
		for i := 0; i < len(items.Items); i += 2 {
			score, parseErr := strconv.ParseFloat(items.Items[i+1].Str, 64)
			if parseErr != nil {
				t.Fatal(parseErr)
			}
			pairs = append(pairs, []any{items.Items[i].Str, score})
		}
		value = pairs
	case "set":
		members, membersErr := rdb.SMembers(ctx, key)
		if membersErr != nil {
			t.Fatal(membersErr)
		}
		slices.Sort(members)
		value = members
	default:
		value = map[string]any{"$type": kind}
	}
	return value
}

func sameRedisEntry(t *testing.T, a, b any) bool {
	t.Helper()
	return sameRedisEntryAfter(t, a, b, 0)
}

// SCA-12118 (Release, 2027-01-02) allows a lower TTL to differ by ttlSlack
// plus the request-to-snapshot time. A key can age that long, though a slow
// replay can also mask a shorter initial TTL. Higher TTLs get only ttlSlack.
func sameRedisEntryAfter(t *testing.T, a, b any, elapsed time.Duration) bool {
	t.Helper()
	ga, gok := a.(map[string]any)
	wa, wok := b.(map[string]any)
	if !gok || !wok {
		return same(t, a, b)
	}
	gt, gNum := ga["ttl"].(float64)
	wt, wNum := wa["ttl"].(float64)
	if !gNum || !wNum || (gt < 0) != (wt < 0) {
		return false
	}
	if gt-wt > ttlSlack || wt-gt > ttlSlack+elapsed.Seconds() {
		return false
	}
	return same(t, ga["type"], wa["type"]) && same(t, ga["value"], wa["value"])
}

func TestRedisEntryTTL(t *testing.T) {
	t.Parallel()
	entry := func(ttl float64) map[string]any {
		return map[string]any{"type": "string", "value": "1", "ttl": ttl}
	}
	const slow = 2700 * time.Millisecond
	for _, tc := range []struct {
		ttl     float64
		elapsed time.Duration
		match   bool
	}{
		{598, 0, true},
		{597, 0, false},
		// A three-second shortfall needs one full second beyond the two-second slack.
		{597, 999 * time.Millisecond, false},
		{597, time.Second, true},
		{597, slow, true},
		{596, slow, true},
		{595, slow, false},
		{602, slow, true},
		{603, 0, false},
		{603, slow, false},
	} {
		if got := sameRedisEntryAfter(t, entry(tc.ttl), entry(600), tc.elapsed); got != tc.match {
			t.Errorf("TTL %v vs 600 after %v: got %t, want %t", tc.ttl, tc.elapsed, got, tc.match)
		}
	}
}
