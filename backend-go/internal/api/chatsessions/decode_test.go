package chatsessions

import (
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func input(path string, params map[string][]string, body string) apix.Input {
	return apix.Input{
		Path: func(string) string { return path }, Query: func(key string) []string { return params[key] }, Body: []byte(body),
	}
}

func TestDecodeSessionPatchUsesExplicitFalseAndEmptyTitle(t *testing.T) {
	t.Parallel()
	got, err := decodePatch(input("session", nil, `{"title":"","starred":"off","unknown":1}`))
	if err != nil || got.ID != "session" || got.Starred == nil || *got.Starred || got.Title == nil || *got.Title != "" {
		t.Fatalf("patch = %+v, %v", got, err)
	}
	got, err = decodePatch(input("session", nil, `{"title":null,"starred":null}`))
	if err != nil || got.Title != nil || got.Starred != nil {
		t.Fatalf("null patch = %+v, %v", got, err)
	}
}

func TestDecodeSessionValidation(t *testing.T) {
	t.Parallel()
	_, err := decodeCreate(input("", nil, `{"title":"`+strings.Repeat("日", 501)+`","app_id":2}`))
	if err == nil || err.Status != 422 {
		t.Fatalf("overlong title and invalid app = %v", err)
	}
	_, err = decodeCreate(input("", nil, `{"title":`))
	if err == nil || err.Reason != apix.ReasonBadJSON {
		t.Fatalf("bad JSON = %v", err)
	}
	_, err = decodeSessionList(input("", map[string][]string{"limit": {"501"}, "offset": {"-1"}}, ""))
	if err == nil || err.Status != 422 {
		t.Fatalf("invalid page = %v", err)
	}
}

func TestDecodeHistoryValidation(t *testing.T) {
	t.Parallel()
	params := map[string][]string{"limit": {"1", "1000"}, "offset": {"501"}, "app_id": {""}, "session_id": {"s1"}}
	got, err := decodeMessages(input("", params, ""))
	if err != nil || got.Limit != 1000 || got.Offset != 501 || got.AppID == nil || *got.AppID != "" || got.SessionID != "s1" {
		t.Fatalf("messages = %+v, %v", got, err)
	}
	_, err = decodeReconcile(input("", map[string][]string{"cursor": {""}}, ""))
	if err == nil || err.Status != 422 {
		t.Fatalf("empty cursor = %v", err)
	}
	_, err = decodeReconcile(input("", map[string][]string{"cursor": {"other/path"}}, ""))
	if err == nil || err.Status != 400 {
		t.Fatalf("non-document cursor = %v", err)
	}
}

func TestReconcileValidatesLimitBeforeCursorLookup(t *testing.T) {
	t.Parallel()
	_, err := decodeReconcile(input("", map[string][]string{"limit": {"101"}, "cursor": {"other/path"}}, ""))
	if err == nil || err.Status != 422 {
		t.Fatalf("invalid limit with non-document cursor = %v", err)
	}
}

func TestTimestampUsesPythonMicroseconds(t *testing.T) {
	t.Parallel()
	ts := Timestamp{Time: time.Date(2026, 1, 2, 3, 4, 5, 2000, time.UTC)}
	b, err := ts.MarshalJSON()
	if err != nil || string(b) != `"2026-01-02T03:04:05.000002Z"` {
		t.Fatalf("timestamp = %s, %v", b, err)
	}
}
