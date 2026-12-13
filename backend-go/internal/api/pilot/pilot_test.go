package pilot

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func query(pairs ...string) func(string) []string {
	return func(name string) []string {
		var values []string
		for i := 0; i+1 < len(pairs); i += 2 {
			if pairs[i] == name {
				values = append(values, pairs[i+1])
			}
		}
		return values
	}
}

func detail(t *testing.T, reply *Reply) any {
	t.Helper()
	var body errorWire
	if err := json.Unmarshal(reply.Body, &body); err != nil {
		t.Fatal(err)
	}
	return body.Detail
}

func TestGateBlocksEveryMarkerUnlessItsStatusRestoresAccess(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		exists bool
		status any
		code   string
		shown  string
	}{
		{name: "no marker lets the request through"},
		{name: "cancelled restores access", exists: true, status: "cancelled"},
		{name: "billing_failed restores access", exists: true, status: " billing_failed "},
		{name: "pending deletion has its own code", exists: true, status: "pending_deletion", code: "account_pending_deletion", shown: "pending_deletion"},
		{name: "any other status is in progress", exists: true, status: "processing", code: "account_deletion_in_progress", shown: "processing"},
		{name: "a missing status is never read as no deletion", exists: true, code: "account_deletion_in_progress", shown: invalidDeletionStatus},
		{name: "a non-string status is invalid", exists: true, status: 7, code: "account_deletion_in_progress", shown: invalidDeletionStatus},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			reply := Gate(c.exists, c.status)
			if c.code == "" {
				if reply != nil {
					t.Fatalf("blocked with %s", reply.Body)
				}
				return
			}
			if reply == nil || reply.Status != 403 {
				t.Fatalf("reply = %+v, want 403", reply)
			}
			got, ok := detail(t, reply).(map[string]any)
			if !ok || got["code"] != c.code || got["status"] != c.shown || got["retryable"] != false {
				t.Errorf("detail = %v", got)
			}
		})
	}
}

func TestDecodeListBoundsLimitAndOffsetAndRefusesWhatPythonRefuses(t *testing.T) {
	t.Parallel()
	known := Device{Platform: "macOS", Hash: "0A1B2C3D"}
	cases := []struct {
		name   string
		query  func(string) []string
		device Device
		want   ListRequest
		status int
		detail string
	}{
		{name: "decimal and separators", query: query("limit", "2_0.00", "offset", "1.0"), want: ListRequest{Limit: 20, Offset: 1}},
		{name: "defaults", query: query(), want: ListRequest{Limit: 100}},
		{name: "limit zero is raised to one", query: query("limit", "0"), want: ListRequest{Limit: 1}},
		{name: "limit is capped at 500", query: query("limit", "9000"), want: ListRequest{Limit: 500}},
		{name: "negative offset is zero", query: query("offset", "-3"), want: ListRequest{Limit: 100}},
		{name: "a limit that is not a number is a validation error", query: query("limit", "many"), status: 422},
		{name: "unknown scope", query: query("device_scope", "nearby"), status: 400, detail: "device_scope must be one of: all, current, explicit"},
		{name: "current scope needs a device", query: query("device_scope", "current"), status: 400, detail: "device_scope=current requires X-App-Platform and X-Device-Id-Hash headers"},
		{name: "current scope with a device is outside the fixture", query: query("device_scope", "current"), device: known, status: 501},
		{name: "cursor with offset", query: query("cursor", "c", "offset", "2"), status: 400, detail: "Memory cursor pagination cannot be combined with offset"},
		{name: "no cursor can be verified", query: query("cursor", "c"), status: 400, detail: "invalid_or_stale_cursor:malformed_cursor"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			got, reply := DecodeList(c.query, c.device)
			if c.status == 0 {
				if reply != nil || got != c.want {
					t.Fatalf("got %+v reply %+v, want %+v", got, reply, c.want)
				}
				return
			}
			if reply == nil || reply.Status != c.status {
				t.Fatalf("reply = %+v, want status %d", reply, c.status)
			}
			if c.detail != "" && detail(t, reply) != c.detail {
				t.Errorf("detail = %v, want %q", detail(t, reply), c.detail)
			}
		})
	}
}

func TestPageAppliesOffsetThenLimit(t *testing.T) {
	t.Parallel()
	rows := []Memory{{ID: "a"}, {ID: "b"}, {ID: "c"}}
	if got := (ListRequest{Limit: 1, Offset: 1}).Page(rows); len(got) != 1 || got[0].ID != "b" {
		t.Errorf("offset 1 limit 1 = %+v", got)
	}
	if got := (ListRequest{Limit: 5, Offset: 3}).Page(rows); len(got) != 0 {
		t.Errorf("offset past the end = %+v", got)
	}
}

func TestListReplyIsABareArrayWithCapabilityHeadersAndPythonTimestamps(t *testing.T) {
	t.Parallel()
	review := true
	at := time.Date(2025, 12, 30, 10, 0, 0, 0, time.UTC)
	reply, err := ListReply([]Memory{{ID: "m1", UID: "u", Content: "c", CreatedAt: at, UpdatedAt: at.Add(1500 * time.Microsecond), UserReview: &review}})
	if err != nil {
		t.Fatal(err)
	}
	var rows []map[string]any
	if err = json.Unmarshal(reply.Body, &rows); err != nil {
		t.Fatal(err)
	}
	row := rows[0]
	if row["created_at"] != "2025-12-30T10:00:00+00:00" || row["updated_at"] != "2025-12-30T10:00:00.001500+00:00" {
		t.Errorf("timestamps = %v, %v", row["created_at"], row["updated_at"])
	}
	if row["memory_tier"] != "long_term" || row["memory_id"] != "m1" || row["user_review"] != true {
		t.Errorf("row = %v", row)
	}
	if tags, ok := row["tags"].([]any); !ok || len(tags) != 0 {
		t.Errorf("a row without tags must list none, not null: %v", row["tags"])
	}
	if reply.Header["Cache-Control"] != "no-store" || reply.Header["X-Omi-Memory-Device-Scope-Supported"] != "true" {
		t.Errorf("headers = %v", reply.Header)
	}
	empty, err := ListReply(nil)
	if err != nil || string(empty.Body) != "[]" {
		t.Errorf("no rows = %s, %v", empty.Body, err)
	}
}

func TestDecodeCreateRefusesABodyWithoutContentAndPersistsNothingItself(t *testing.T) {
	t.Parallel()
	reply := DecodeCreate([]byte(`{"category":"manual"}`))
	if reply.Status != 422 || !strings.Contains(string(reply.Body), `"loc":["body","content"]`) || !strings.Contains(string(reply.Body), `"type":"missing"`) {
		t.Errorf("missing content = %d %s", reply.Status, reply.Body)
	}
	if reply := DecodeCreate([]byte(`{"content":"x"}`)); reply.Status != 501 {
		t.Errorf("a persisting create is outside the fixture, got %d", reply.Status)
	}
}

func TestDeviceIdentityNeedsAKnownPlatformAndAnEightDigitHexHash(t *testing.T) {
	t.Parallel()
	cases := []struct {
		device Device
		id     string
	}{
		{Device{Platform: " macOS ", Hash: "0A1B2C3D"}, "macos_0a1b2c3d"},
		{Device{Platform: "linux", Hash: "00000000"}, "linux_00000000"},
		{Device{Platform: "desktop", Hash: "0a1b2c3d"}, ""},
		{Device{Platform: "macos", Hash: "0a1b2c3"}, ""},
		{Device{Platform: "macos", Hash: "0a1b2c3z"}, ""},
		{Device{}, ""},
	}
	for _, c := range cases {
		if got := c.device.ClientDeviceID(); got != c.id {
			t.Errorf("%+v id = %q, want %q", c.device, got, c.id)
		}
	}
	if write, ok := (Device{Platform: "linux", Hash: "00000000"}).Registration(); !ok || write.Class != "" {
		t.Errorf("linux registers with no device class: %+v %v", write, ok)
	}
	if _, ok := (Device{Platform: "plan9"}).PlatformWrite(); ok {
		t.Error("an unknown platform records nothing")
	}
}

func TestPlatformFieldsSetSignupOnceAndUnionThePlatformsUsed(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	created := time.Date(2025, 11, 1, 0, 0, 0, 0, time.UTC)
	write := PlatformWrite{Coarse: "desktop", OS: "macos"}
	first := write.Fields(now, nil, created, nil)
	if first["signup_platform"] != "desktop" || first["signup_platform_at"] != created || first["last_active_at_desktop"] != now {
		t.Errorf("first request of an existing user = %v", first)
	}
	later := write.Fields(now, "mobile", created, []any{"mobile"})
	if _, set := later["signup_platform"]; set {
		t.Errorf("signup platform is set once: %v", later)
	}
	if used, ok := later["platforms_used"].([]any); !ok || len(used) != 2 {
		t.Errorf("platforms_used = %v", later["platforms_used"])
	}
	if again, ok := write.Fields(now, "desktop", created, []any{"desktop"})["platforms_used"].([]any); !ok || len(again) != 1 {
		t.Errorf("a platform already used is not added twice: %v", again)
	}
	if undated := write.Fields(now, nil, nil, nil); undated["signup_platform_at"] != now {
		t.Errorf("a user document with no created_at signs up now: %v", undated)
	}
	device := DeviceWrite{ID: "macos_0a1b2c3d", Platform: "macos", Class: "desktop", Version: "1.2"}
	if fields := device.Fields(now, true); fields["first_seen_at"] != now || fields["app_version"] != "1.2" {
		t.Errorf("first device write = %v", fields)
	}
	if _, set := device.Fields(now, false)["first_seen_at"]; set {
		t.Error("first_seen_at is written once")
	}
}

// Every pilot case authenticates with the shell's test admin key; the Python recorder must
// accept the same one, or a case's headers would mean different users on the two runtimes.
func TestThePythonRecorderUsesTheShellsTestAdminKey(t *testing.T) {
	t.Parallel()
	source, err := os.ReadFile("../../../parity/port_goldens/app.py")
	if os.IsNotExist(err) {
		// The D4 slice omits parity/. Pin the recorder value from integration 4eea163ae9.
		if apitest.TestAdminKey != "apitest-admin-key-0123456789abcdef" {
			t.Fatal("shell test key differs from the pilot recorder")
		}
		return
	}
	if err != nil {
		t.Fatal(err)
	}
	if want := "TEST_ADMIN_KEY = '" + apitest.TestAdminKey + "'"; !strings.Contains(string(source), want) {
		t.Errorf("backend-go/parity/port_goldens/app.py does not hold %q", want)
	}
}

func TestCreateContentMustBeAString(t *testing.T) {
	t.Parallel()
	for _, body := range []string{`{"content":null}`, `{"content":42}`, `{"content":false}`} {
		reply := DecodeCreate([]byte(body))
		if reply.Status != 422 || !strings.Contains(string(reply.Body), `"type":"string_type","loc":["body","content"]`) {
			t.Errorf("%s: %d %s", body, reply.Status, reply.Body)
		}
	}
}
