package synchttp

import (
	"context"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// CaptureReceiptsName selects the read probe independently of sparse upload.
const CaptureReceiptsName = "synchttp-capture-receipts"

const coveragePolicy = "capture_coverage:query"

// InlineCoverage delegates the coverage counter to the handler, which charges
// it after request validation. Other UID counters run at shell admission.
type InlineCoverage struct{ apix.Limiter }

// Take defers only the counter charged by coverageLimit.
func (l InlineCoverage) Take(ctx context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	if limit.Name == coveragePolicy {
		return apix.Count{Max: int64(limit.Max)}, nil
	}
	return l.Limiter.Take(ctx, limit, key)
}

// CaptureRanges reads only committed frame intervals. Bounds are half open.
type CaptureRanges interface {
	Ranges(context.Context, apix.Call, Sparse) ([][2]int64, error)
}

// CaptureReceiptsUnit charges coverage only after validating the query.
func CaptureReceiptsUnit(cache Cache, storage CaptureRanges, stageValid bool) apix.Unit {
	const path = "/v2/capture-receipts"
	policy := routePolicy("POST", manifest)
	policy.RateLimit = apix.RateLimit{Name: coveragePolicy, Subject: apix.SubjectUID, Max: 60, Window: time.Minute, Outage: apix.OutageRefuse}
	policy.AuthActivity = apix.AuthWithActivityHooks
	policy.JSONBody = true
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			if !stageValid {
				return captureUnavailable("Sync runtime stage is unavailable"), nil
			}
			q, o := receiptFields(in.Body)
			if o.Status != 0 {
				return o, nil
			}
			if o = coverageLimit(ctx, c, cache); o.Status != 0 {
				return o, nil
			}
			ranges, err := storage.Ranges(ctx, c, q)
			return receiptResponse(ranges, err), nil
		}, func(o output) output { return o })
	return apix.Unit{Name: CaptureReceiptsName, Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "POST", Pattern: path, Policy: policy, Handle: handle}}}
}

func coverageLimit(ctx context.Context, c apix.Call, cache Cache) output {
	retry, err := cache.Coverage(ctx, c)
	if err != nil {
		return detail(503, "Coverage rate limiter unavailable")
	}
	if retry >= 0 {
		return retryAfter(detail(429, "Coverage query rate exceeded"), retry)
	}
	return output{}
}

func receiptFields(data []byte) (Sparse, output) {
	m, o := bodyModel(data)
	if o.Status != 0 {
		return Sparse{}, o
	}
	q := Sparse{Conversation: m.text(m.data, "conversation", 0, "^[a-zA-Z0-9_-]{1,128}$", "body")}
	q.Hour = m.receiptNumber("hour", 0, 100000000)
	q.Root = m.text(m.data, "root", 0, "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", "body")
	q.Epoch = m.receiptNumber("epoch", 0, 1<<53-1)
	q.First = m.receiptNumber("first", 0, 1<<53-1)
	q.Count = int(*m.receiptNumber("count", 1, 16384))
	if value, ok := m.data["name"].(string); ok {
		q.Name = value
	}
	if value, ok := m.data["sha256"].(string); ok {
		q.SHA256 = value
	}
	return q, m.result()
}

func (m *model) receiptNumber(key string, lo, hi int64) *int64 {
	raw, exists := m.data[key]
	loc := []any{"body", key}
	v, ok := captureNumber(raw)
	text, isText := raw.(string)
	if isText {
		text = strings.TrimSpace(text)
		ok = matches(`^[+-]?[0-9](_?[0-9])*(\.0+)?$`, text)
		if ok {
			var err error
			v, err = strconv.ParseFloat(strings.ReplaceAll(text, "_", ""), 64)
			ok = err == nil
		}
	}
	switch {
	case !exists:
		m.problem(loc, "missing", "Field required", m.data, nil)
	case !ok && isText:
		m.problem(loc, "int_parsing", "Input should be a valid integer, unable to parse string as an integer", raw, nil)
	case !ok:
		m.problem(loc, "int_type", "Input should be a valid integer", raw, nil)
	case math.Trunc(v) != v:
		m.problem(loc, "int_from_float", "Input should be a valid integer, got a number with a fractional part", raw, nil)
	case v < float64(lo):
		m.problem(loc, "greater_than_equal", fmt.Sprintf("Input should be greater than or equal to %d", lo), raw, fields{"ge": lo})
	case v > float64(hi):
		m.problem(loc, "less_than_equal", fmt.Sprintf("Input should be less than or equal to %d", hi), raw, fields{"le": hi})
	}
	n := int64(v)
	return &n
}

func receiptResponse(ranges [][2]int64, err error) output {
	if errors.Is(err, ErrPrivacyBlocked) {
		return detail(403, "Capture unavailable")
	}
	if err != nil {
		return output{Status: 500, Raw: []byte("Internal Server Error"), Header: headers{"Content-Type": "text/plain; charset=utf-8"}, Reason: "sync_response"}
	}
	if ranges == nil {
		ranges = [][2]int64{}
	}
	return reply(200, fields{"version": 1, "ranges": ranges})
}
