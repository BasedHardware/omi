package rules

import (
	"encoding/json"
	"testing"
	"time"
)

func at(t *testing.T, text string) time.Time {
	t.Helper()
	return mustTime(t, text)
}

func TestSealCheckRefusesUnsettledMalformedAndFreshDays(t *testing.T) {
	t.Parallel()
	now := at(t, "2026-12-10T00:10:00Z")
	fresh := &Day{LastAcceptedAt: "2026-12-09T23:58:00Z"}
	quiet := &Day{LastAcceptedAt: "2026-12-09T23:54:59Z"}
	cases := []struct {
		name    string
		day     string
		current *Day
		status  int
		message string
	}{
		{"a settled day with no document seals", "2026-12-09", nil, 0, ""},
		{"a settled day quiet for fifteen minutes seals", "2026-12-09", quiet, 0, ""},
		{"today is unsettled", "2026-12-10", nil, 422, "refuse to seal an unsettled day"},
		{"a future day is unsettled", "2026-12-11", nil, 422, "refuse to seal an unsettled day"},
		{"a short day string is malformed", "2026-12-9", nil, 422, "day must be YYYY-MM-DD"},
		{"an impossible date is malformed", "2026-02-30", nil, 422, "day must be YYYY-MM-DD"},
		{"an acceptance in the last fifteen minutes is a conflict", "2026-12-09", fresh, 409, "day has a recent acceptance; retry after writes settle"},
		{"an unreadable acceptance time does not block", "2026-12-09", &Day{LastAcceptedAt: "soon"}, 0, ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			fail := SealCheck(tc.day, now, tc.current)
			if tc.status == 0 {
				if fail != nil {
					t.Fatalf("refused: %+v", fail)
				}
				return
			}
			if fail == nil || fail.Status != tc.status || fail.Message != tc.message {
				t.Fatalf("got %+v, want %d %q", fail, tc.status, tc.message)
			}
		})
	}
}

func TestSealMarksTheDayAndKeepsItsCounters(t *testing.T) {
	t.Parallel()
	now := at(t, "2026-12-10T00:10:00.5Z")
	sealed := Seal("2026-12-09", now, &Day{Day: "2026-12-09", AcceptedObservations: 7})
	if !sealed.RollupSealed || sealed.SealedAt != "2026-12-10T00:10:00.500000Z" || sealed.AcceptedObservations != 7 {
		t.Fatalf("sealed %+v", sealed)
	}
	if blank := Seal("2026-12-08", now, nil); blank.Day != "2026-12-08" || !blank.RollupSealed || blank.Series == nil {
		t.Fatalf("blank %+v", blank)
	}
}

func TestEnrollRequestChecksBodyOwnerAndChannel(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		body    any
		status  int
		message string
	}{
		{"a production enrollment is accepted", map[string]any{"owner": "uid-test-a", "channel": "production"}, 0, ""},
		{"a body that is not an object is refused", []any{}, 422, "body must carry owner and channel"},
		{"a non-string channel is refused", map[string]any{"owner": "uid-test-a", "channel": true}, 422, "body must carry owner and channel"},
		{"a blank owner is unauthorized", map[string]any{"owner": "  ", "channel": "beta"}, 401, "owner is required"},
		{"the query-only channel all is refused", map[string]any{"owner": "uid-test-a", "channel": "all"}, 422, "channel must be production or beta"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, fail := EnrollRequest(tc.body)
			if tc.status == 0 && fail != nil {
				t.Fatalf("refused: %+v", fail)
			}
			if tc.status != 0 && (fail == nil || fail.Status != tc.status || fail.Message != tc.message) {
				t.Fatalf("got %+v, want %d %q", fail, tc.status, tc.message)
			}
		})
	}
	if _, fail := SealDayRequest(map[string]any{"day": json.Number("5")}); fail == nil || fail.Message != "body must carry day: YYYY-MM-DD" {
		t.Fatalf("seal body: %+v", fail)
	}
}

func TestExpiredDeletesOnlyAReadablePastExpiry(t *testing.T) {
	t.Parallel()
	now := at(t, "2026-12-10T12:00:00Z")
	cases := []struct {
		name  string
		value any
		want  bool
	}{
		{"an expiry in the past is expired", "2026-12-10T11:59:59Z", true},
		{"an expiry exactly now is expired", "2026-12-10T12:00:00Z", true},
		{"an expiry in the future is kept", "2026-12-10T12:00:00.000001Z", false},
		{"an expiry without an offset is read as UTC", "2026-12-10T11:00:00", true},
		{"a missing expiry is kept", nil, false},
		{"a non-text expiry is kept", int64(5), false},
		{"an unreadable expiry is kept", "tomorrow", false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := Expired(tc.value, now); got != tc.want {
				t.Fatalf("got %v", got)
			}
		})
	}
}

func TestHomeRowCountAcceptsOnlyAnIntegerFromZeroToFiveHundred(t *testing.T) {
	t.Parallel()
	body := func(value any) any { return map[string]any{"row_count": value} }
	for _, good := range []string{"0", "500", "37"} {
		if _, fail := HomeRowCount(body(json.Number(good))); fail != nil {
			t.Errorf("%s refused", good)
		}
	}
	for name, bad := range map[string]any{
		"negative": body(json.Number("-1")), "above the cap": body(json.Number("501")), "a float": body(json.Number("3.0")),
		"a bool": body(true), "a string": body("3"), "missing": map[string]any{}, "not an object": []any{},
	} {
		if _, fail := HomeRowCount(bad); fail == nil || fail.Message != "row_count must be an integer from 0 to 500" {
			t.Errorf("%s: %+v", name, fail)
		}
	}
}

func TestHomeRowsPeakAddsOnlyTheIncreaseOverTheDaysPeak(t *testing.T) {
	t.Parallel()
	if newDay, delta := HomeRowsPeak(0, false, 12); !newDay || delta != 12 {
		t.Fatalf("first report: %v %d", newDay, delta)
	}
	if newDay, delta := HomeRowsPeak(12, true, 20); newDay || delta != 8 {
		t.Fatalf("higher report: %v %d", newDay, delta)
	}
	if newDay, delta := HomeRowsPeak(20, true, 5); newDay || delta != 0 {
		t.Fatalf("lower report: %v %d", newDay, delta)
	}
	if newDay, delta := HomeRowsPeak(0, false, 0); !newDay || delta != 0 {
		t.Fatalf("first report of zero: %v %d", newDay, delta)
	}
}

func TestNextRateLimitsTheEleventhBatchOfAWindow(t *testing.T) {
	t.Parallel()
	now := at(t, "2026-12-10T12:00:42Z")
	window := RateWindow(now)
	if rate, fail := NextRate("uid-test-a", now, nil); fail != nil || rate.Count != 1 || rate.Window != window || rate.Owner != "uid-test-a" {
		t.Fatalf("first batch: %+v %+v", rate, fail)
	}
	if rate, fail := NextRate("uid-test-a", now, &Rate{Window: window, Count: 9}); fail != nil || rate.Count != 10 {
		t.Fatalf("tenth batch: %+v %+v", rate, fail)
	}
	_, fail := NextRate("uid-test-a", now, &Rate{Window: window, Count: 10})
	if fail == nil || fail.Status != 429 || fail.Code != "telemetry_rate_limited" || fail.RetryAfter != 18 {
		t.Fatalf("eleventh batch: %+v", fail)
	}
	if rate, fail := NextRate("uid-test-a", now, &Rate{Window: window - 1, Count: 10}); fail != nil || rate.Count != 1 {
		t.Fatalf("new window: %+v %+v", rate, fail)
	}
}

func feedback(kind, targetKind, reason string) FeedbackRequest {
	return FeedbackRequest{FeedbackID: "fb-1", Kind: kind, TargetKind: targetKind, TargetID: "target-1", Value: -1, Reason: reason}
}

func TestFeedbackSurfaceCheckKeepsReasonsWithTheirKind(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		req  FeedbackRequest
		want string
	}{
		{"summary feedback with a summary reason passes", feedback(FeedbackSummary, "", "summary_incomplete"), ""},
		{"recording feedback with no reason passes", feedback(FeedbackRecording, "recording", ""), ""},
		{"summary feedback may not target a recording", feedback(FeedbackSummary, "recording", ""), "summary feedback must target a conversation"},
		{"a recording reason does not belong to summary feedback", feedback(FeedbackSummary, "", "recording_other"), "reason 'recording_other' does not belong to summary_helpfulness"},
		{"a summary reason does not belong to recording feedback", feedback(FeedbackRecording, "", "summary_other"), "reason 'summary_other' does not belong to recording_quality"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := FeedbackSurfaceCheck(tc.req); got != tc.want {
				t.Fatalf("got %q", got)
			}
		})
	}
}

func TestResolveFeedbackTargetFollowsOwnershipNotTheClientsClaim(t *testing.T) {
	t.Parallel()
	live := ConversationFacts{Found: true, Provenance: Provenance{ModelName: "m"}}
	bound := BindingFacts{Found: true, ConversationID: "conv-9"}
	cases := []struct {
		name         string
		req          FeedbackRequest
		binding      BindingFacts
		conversation ConversationFacts
		kind         string
		related      string
		status       int
		detail       string
	}{
		{"summary feedback on a live conversation", feedback(FeedbackSummary, "", ""), BindingFacts{}, live, TargetConversation, "target-1", 0, ""},
		{"summary feedback on a missing conversation", feedback(FeedbackSummary, "", ""), BindingFacts{}, ConversationFacts{}, "", "", 404, "Conversation not found"},
		{"summary feedback on a tombstone", feedback(FeedbackSummary, "", ""), BindingFacts{}, ConversationFacts{Found: true, Deleted: true}, "", "", 404, "Conversation not found"},
		{"summary feedback on a recording-phase row", feedback(FeedbackSummary, "", ""), BindingFacts{}, ConversationFacts{Found: true, Recording: true}, "", "", 404, "Conversation not found"},
		{"recording feedback with an explicit conversation target", feedback(FeedbackRecording, "conversation", ""), BindingFacts{}, live, TargetConversation, "target-1", 0, ""},
		{"recording feedback on a bound session", feedback(FeedbackRecording, "recording", ""), bound, live, TargetRecording, "conv-9", 0, ""},
		{"a bound session whose conversation is gone still records", feedback(FeedbackRecording, "", ""), bound, ConversationFacts{}, TargetRecording, "conv-9", 0, ""},
		{"a legacy client's conversation id is accepted when no kind was named", feedback(FeedbackRecording, "", ""), BindingFacts{}, live, TargetConversation, "target-1", 0, ""},
		{"an explicit recording target with no binding is not found", feedback(FeedbackRecording, "recording", ""), BindingFacts{}, live, "", "", 404, "Recording not found"},
		{"no binding and no conversation is not found", feedback(FeedbackRecording, "", ""), BindingFacts{}, ConversationFacts{}, "", "", 404, "Recording not found"},
		{"a binding that names another owner is unavailable", feedback(FeedbackRecording, "", ""), BindingFacts{Mismatch: true}, live, "", "", 503, "Recording ownership is temporarily unavailable"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			target, refusal := ResolveFeedbackTarget(tc.req, tc.binding, tc.conversation)
			if tc.status != 0 {
				if refusal == nil || refusal.Status != tc.status || refusal.Detail != tc.detail {
					t.Fatalf("got %+v, want %d %q", refusal, tc.status, tc.detail)
				}
				return
			}
			if refusal != nil || target.Kind != tc.kind || target.RelatedConversationID != tc.related {
				t.Fatalf("got %+v %+v", target, refusal)
			}
		})
	}
	if id := FeedbackConversationID(feedback(FeedbackRecording, "", ""), bound); id != "conv-9" {
		t.Fatalf("conversation to read: %q", id)
	}
}

func TestBuildFeedbackRecordPrefersTheBodyAndBoundsEveryField(t *testing.T) {
	t.Parallel()
	req := feedback(FeedbackRecording, "", "recording_other")
	req.Comment, req.Platform, req.AppVersion = "  noisy  ", "", "1.0.522+240"
	record, productBuild := BuildFeedbackRecord("uid-test-a", req, FeedbackClientHeaders{Platform: " IOS ", Version: "9.9.9"}, FeedbackTarget{Kind: TargetRecording, RelatedConversationID: "conv-9"})
	if record.Surface != SurfaceRecordingQuality || record.Comment != "noisy" || record.Platform != "ios" ||
		record.AppVersion != "1.0.522+240" || record.AppBuild != "240" || productBuild != "240" || record.RelatedConversationID != "conv-9" {
		t.Fatalf("record %+v build %q", record, productBuild)
	}
	bare, productBuild := BuildFeedbackRecord("uid-test-a", feedback(FeedbackSummary, "", ""), FeedbackClientHeaders{}, FeedbackTarget{Kind: TargetConversation})
	if bare.AppBuild != "" || productBuild != "unknown" || bare.Surface != SurfaceConversationSummary {
		t.Fatalf("bare %+v build %q", bare, productBuild)
	}
}

func TestSameFeedbackIgnoresProvenanceButNotTheAnswer(t *testing.T) {
	t.Parallel()
	stored, _ := BuildFeedbackRecord("uid-test-a", feedback(FeedbackSummary, "", "summary_other"), FeedbackClientHeaders{}, FeedbackTarget{Kind: TargetConversation})
	retry := stored
	retry.Provenance.ModelName, retry.CorrelationID, retry.RelatedConversationID = "other", "c-2", "x"
	if !SameFeedback(stored, retry) {
		t.Fatal("a retry that differs only in provenance is a different event")
	}
	changed := stored
	changed.Value = 1
	if SameFeedback(stored, changed) {
		t.Fatal("a flipped value is the same event")
	}
	if id := FeedbackEventID("uid-test-a", "fb-1", sha256Hex); id != "mobile-feedback-"+sha256Hex([]byte("uid-test-a:fb-1")) {
		t.Fatalf("event id %q", id)
	}
}

func TestCSATRatingCheckAndBuild(t *testing.T) {
	t.Parallel()
	good := CSATRatingRequest{Platform: "macos", Score: 2, Comment: "  slow  ", AppVersion: " 0.12.365 "}
	cases := []struct {
		name string
		req  CSATRatingRequest
		want string
	}{
		{"a valid rating passes", good, ""},
		{"an unknown platform is refused", CSATRatingRequest{Platform: "linux", Score: 3}, "platform must be one of ['android', 'ios', 'macos', 'windows']"},
		{"a score of zero is refused", CSATRatingRequest{Platform: "ios", Score: 0}, "score must be between 1 and 5"},
		{"a score of six is refused", CSATRatingRequest{Platform: "ios", Score: 6}, "score must be between 1 and 5"},
		{"a negative revision is refused", CSATRatingRequest{Platform: "ios", Score: 5, Revision: -1}, "revision must be >= 0"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := CSATRatingCheck(tc.req); got != tc.want {
				t.Fatalf("got %q", got)
			}
		})
	}
	rating := BuildCSATRating("uid-test-a", good, DefaultCSATConfig())
	if rating.DocID() != "macos_uid-test-a" || rating.Comment != "slow" || rating.AppVersion != "0.12.365" {
		t.Fatalf("rating %+v", rating)
	}
	high := good
	high.Score = 4
	if dropped := BuildCSATRating("uid-test-a", high, DefaultCSATConfig()); dropped.Comment != "" {
		t.Fatalf("a comment above the configured score was kept: %q", dropped.Comment)
	}
}

func TestUUIDIsTheCanonicalLowerCaseForm(t *testing.T) {
	t.Parallel()
	for input, want := range map[string]string{
		"00000000-0000-4000-8000-0000000000AB":          "00000000-0000-4000-8000-0000000000ab",
		"{0000000000004000800000000000abcd}":            "00000000-0000-4000-8000-00000000abcd",
		"urn:uuid:00000000-0000-4000-8000-0000000000ef": "00000000-0000-4000-8000-0000000000ef",
	} {
		if got, ok := UUID(input); !ok || got != want {
			t.Errorf("UUID(%q) = %q %v", input, got, ok)
		}
	}
	for _, bad := range []string{"", "123", "zzzzzzzz-0000-4000-8000-0000000000ab", "00000000-0000-4000-8000-0000000000abc"} {
		if _, ok := UUID(bad); ok {
			t.Errorf("UUID(%q) accepted", bad)
		}
	}
}
