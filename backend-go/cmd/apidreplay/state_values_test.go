package apidreplay

import (
	"context"
	"slices"
	"strconv"
	"strings"
	"testing"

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
