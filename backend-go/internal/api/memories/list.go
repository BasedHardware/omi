package memories

import (
	"context"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ListQuery retains the device scope and archive choice for signed continuations.
type ListQuery struct {
	Limit, Offset         int
	Cursor, Scope         string
	Device                *string
	Archive, OwnSensitive bool
}

// ListReader merges released canonical and historical memories.
type ListReader interface {
	List(context.Context, apix.Call, ListQuery) (HistoryPage, error)
}

// ListUnit serves the released user memory view.
func ListUnit(reader ListReader) apix.Unit {
	r := apix.Route{Method: "GET", Pattern: "/v3/memories", Policy: apix.Policy{
		Effect: apix.EffectPureRead, AuthActivity: apix.AuthWithActivityHooks,
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		RateLimit: apix.NoRateLimit(), Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories, Headers: []string{"X-App-Platform", "X-Device-Id-Hash"},
	}, Handle: apix.Typed(listQuery, reader.List, listResponse)}
	return apix.Unit{Name: "memory-list", Reasons: Reasons(), Routes: []apix.Route{r}}
}

func listQuery(in apix.Input) (ListQuery, *apix.Error) {
	q := ListQuery{Limit: 100}
	var issues []apix.Issue
	if len(in.Query("limit")) > 0 {
		n, bad := apix.QueryInt(in, "limit")
		issues = append(issues, bad...)
		q.Limit = min(500, max(1, n))
	}
	if len(in.Query("offset")) > 0 {
		n, bad := apix.QueryInt(in, "offset")
		issues = append(issues, bad...)
		q.Offset = max(0, n)
	}
	if len(in.Query("include_archive")) > 0 {
		a, bad := apix.QueryBool(in, "include_archive")
		issues = append(issues, bad...)
		q.Archive = a
	}
	_, issues = queryAnchor(in, issues)
	if len(in.Query("include_own_sensitive")) > 0 {
		own, bad := apix.QueryBool(in, "include_own_sensitive")
		issues = append(issues, bad...)
		q.OwnSensitive = own
	}
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	cursor, _ := apix.QueryString(in, "cursor")
	q.Cursor = strings.TrimSpace(cursor)
	bad := q.deviceScope(in)
	return q, bad
}

func (q *ListQuery) deviceScope(in apix.Input) *apix.Error {
	raw, _ := apix.QueryString(in, "device_scope")
	if raw == "" {
		raw = "all"
	}
	q.Scope = strings.ToLower(strings.TrimSpace(raw))
	if id, bad := apix.QueryString(in, "client_device_id"); bad == nil {
		q.Device = &id
	}
	reject := func(d string) *apix.Error {
		return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: d}
	}
	switch q.Scope {
	case "all":
	case "explicit":
		if q.Device == nil || strings.TrimSpace(*q.Device) == "" {
			return reject("device_scope=explicit requires client_device_id query parameter")
		}
	case "current":
		os := strings.ToLower(strings.TrimSpace(in.Header("X-App-Platform")))
		hash := strings.ToLower(strings.TrimSpace(in.Header("X-Device-Id-Hash")))
		switch os {
		case "android", "ios", "linux", "macos", "web", "windows":
		default:
			os = ""
		}
		if os == "" || len(hash) != 8 || strings.Trim(hash, "0123456789abcdef") != "" {
			return reject("device_scope=current requires X-App-Platform and X-Device-Id-Hash headers")
		}
		device := os + "_" + hash
		q.Device = &device
	default:
		return reject("device_scope must be one of: all, current, explicit")
	}
	return nil
}

func listResponse(page HistoryPage) apix.Output {
	out := historyResponse(page)
	for _, k := range []string{"Device-Scope-Supported", "Canonical-Lifecycle-Exposed", "Default-Delete-Supported"} {
		out.Header["X-Omi-Memory-"+k] = "true"
	}
	return out
}

// The released list ignores the parsed time. Search distinguishes a
// timezone-free value after authorization.
func queryAnchor(in apix.Input, issues []apix.Issue) (bool, []apix.Issue) {
	v, bad := apix.QueryString(in, "as_of")
	if bad != nil {
		return false, issues
	}
	naive, detail := anchorTime(v)
	if detail == "" {
		return naive, issues
	}
	kind, message := "datetime_from_date_parsing", "Input should be a valid datetime or date, "
	if detail == "year 0 is out of range" {
		kind, message = "datetime_parsing", "Input should be a valid datetime, "
	}
	return false, append(issues, apix.Issue{Type: kind, Loc: []any{"query", "as_of"}, Input: v, Msg: message + detail, Context: map[string]any{"error": detail}})
}

func anchorTime(v string) (bool, string) {
	if stamp, err := strconv.ParseFloat(v, 64); err == nil && strings.Trim(v, "0123456789+-.") == "" {
		return false, epochError(stamp)
	}
	if len(v) < 10 {
		return false, "input is too short"
	}
	if len(v) > 10 && strings.ContainsAny(v[10:11], " t_") {
		v = v[:10] + "T" + v[11:]
	}
	v = strings.ToUpper(v)
	for _, layout := range []string{time.DateOnly, time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z0700", "2006-01-02T15:04:05", "2006-01-02T15:04"} {
		if stamp, err := time.Parse(layout, v); err == nil {
			if stamp.Year() == 0 {
				return false, "year 0 is out of range"
			}
			_, offset := stamp.Zone()
			if offset <= -86400 || offset >= 86400 || len(v) > 12 && v[12] == ':' {
				break
			}
			return !strings.Contains(layout, "Z"), ""
		}
	}
	return false, anchorDateError(v)
}

func anchorDateError(v string) string {
	switch {
	case strings.Trim(v[:4], "0123456789") != "":
		return "invalid character in year"
	case v[4] != '-' || v[7] != '-':
		return "invalid date separator, expected `-`"
	case strings.Trim(v[5:7], "0123456789") != "":
		return "invalid character in month"
	case strings.Trim(v[8:10], "0123456789") != "":
		return "invalid character in day"
	case v[5:7] < "01" || v[5:7] > "12":
		return "month value is outside expected range of 1-12"
	}
	if _, err := time.Parse(time.DateOnly, v[:10]); err != nil {
		return "day value is outside expected range"
	}
	return "unexpected extra characters at the end of the input"
}

func epochError(stamp float64) string {
	if math.Abs(stamp) > 20_000_000_000 {
		stamp /= 1000
	}
	if stamp >= 253402300800 {
		return "dates after 9999 are not supported as unix timestamps"
	}
	if stamp < -62167219200 {
		return "dates before 0000 are not supported as unix timestamps"
	}
	if stamp < -62135596800 {
		return "year 0 is out of range"
	}
	return ""
}
