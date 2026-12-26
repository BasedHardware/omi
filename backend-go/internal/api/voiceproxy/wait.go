package voiceproxy

import (
	"context"
	"errors"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// InboxWake blocks on the admitted key's stream and rechecks its authority before returning IDs.
type InboxWake interface {
	Wait(context.Context, apix.Call, string, time.Duration) (string, []string, error)
}

const cursorPattern = "^[0-9]{1,19}-[0-9]{1,19}$"

var validCursor = regexp.MustCompile(cursorPattern)

func waitQuery(in apix.Input) (string, time.Duration, *apix.Error) {
	after, seconds := "0-1", 20
	var issues []apix.Issue
	if q := in.Query("after"); len(q) > 0 {
		after = q[len(q)-1]
		if !validCursor.MatchString(after) {
			issues = append(issues, apix.Issue{Loc: []any{"query", "after"}, Input: after, Type: "string_pattern_mismatch", Msg: "String should match pattern '" + cursorPattern + "'", Context: map[string]any{"pattern": cursorPattern}})
		}
	}
	if q := in.Query("wait_seconds"); len(q) > 0 {
		n, errs := apix.QueryInt(in, "wait_seconds")
		seconds = n
		if len(errs) > 0 {
			issues = append(issues, errs...)
		} else if n < 1 || n > 50 {
			issue := apix.Issue{Loc: []any{"query", "wait_seconds"}, Input: q[len(q)-1]}
			if n < 1 {
				issue.Type, issue.Msg, issue.Context = "greater_than_equal", "Input should be greater than or equal to 1", map[string]any{"ge": 1}
			} else {
				issue.Type, issue.Msg, issue.Context = "less_than_equal", "Input should be less than or equal to 50", map[string]any{"le": 50}
			}
			issues = append(issues, issue)
		}
	}
	if len(issues) > 0 {
		return "", 0, apix.Invalid(issues...)
	}
	return after, time.Duration(seconds) * time.Second, nil
}

func cursor(t time.Time) string { return strconv.FormatInt(t.UnixMilli(), 10) + "-0" }

func wait(ctx context.Context, c apix.Call, in apix.Input, key string, store AgentInbox, wake InboxWake) (map[string]any, error) {
	after, d, invalid := waitQuery(in)
	if invalid != nil {
		return nil, invalid
	}
	raw, _, _ := strings.Cut(after, "-")
	// The validated decimal can exceed int64. ParseInt saturates to a
	// future timestamp which the scan clamps to its start time.
	ms, err := strconv.ParseInt(raw, 10, 64)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return nil, err
	}
	started, latest, ids, err := store.Pending(ctx, c, key, ms)
	if err != nil {
		return nil, err
	}
	if len(ids) > 0 {
		return map[string]any{"cursor": cursor(latest.Add(time.Millisecond)), "message_ids": ids, "pending_count": len(ids)}, nil
	}
	next, ids, err := wake.Wait(ctx, c, after, d)
	if err != nil {
		return nil, err
	}
	if len(ids) == 0 {
		ids = []string{}
		overlap := started.Add(-time.Minute)
		if ms < int64(overlap.UnixMilli()) {
			next = cursor(overlap)
		}
	}
	return map[string]any{"cursor": next, "message_ids": ids}, nil
}
