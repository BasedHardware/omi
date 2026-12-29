package syncintake

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
)

func sha(data string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(data))) }

// Python's json.dumps(sort_keys=True, default=str) keeps float/integer
// distinctions and ASCII escapes. Never reuse a memo for an unknown type.
func pythonValue(v any) (any, error) {
	switch x := v.(type) {
	case nil, string, bool, int, int64:
		return v, nil
	case float64:
		if math.IsNaN(x) || math.IsInf(x, 0) {
			return nil, api.ErrUnavailable
		}
		if a := math.Abs(x); a >= 1e16 || a > 0 && a < 1e-4 {
			return json.Number(strconv.FormatFloat(x, 'e', -1, 64)), nil
		}
		return apixFloat(x), nil
	case time.Time:
		return pythonTime(x, " "), nil
	case row:
		out := row{}
		for k, val := range x {
			a, err := pythonValue(val)
			if err != nil {
				return nil, err
			}
			out[k] = a
		}
		return out, nil
	case []any:
		out := make([]any, len(x))
		for i, val := range x {
			a, err := pythonValue(val)
			if err != nil {
				return nil, err
			}
			out[i] = a
		}
		return out, nil
	default:
		return nil, api.ErrUnavailable
	}
}

func pythonTime(t time.Time, sep string) string {
	layout := "2006-01-02" + sep + "15:04:05"
	if t.Nanosecond() != 0 {
		layout += ".000000"
	}
	return t.UTC().Format(layout + "-07:00")
}

func apixFloat(v float64) json.Number {
	s := strconv.FormatFloat(v, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return json.Number(s)
}

func pythonJSON(v any, spaces bool) (string, error) {
	normalized, err := pythonValue(v)
	if err != nil {
		return "", err
	}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err = enc.Encode(normalized); err != nil {
		return "", err
	}
	var out strings.Builder
	quoted, escape := false, false
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		if r >= 127 {
			for _, u := range utf16.Encode([]rune{r}) {
				fmt.Fprintf(&out, "\\u%04x", u)
			}
		} else {
			out.WriteRune(r)
		}
		if !escape && r == '"' {
			quoted = !quoted
		}
		if spaces && !quoted && (r == ',' || r == ':') {
			out.WriteByte(' ')
		}
		escape = !escape && r == '\\'
	}
	return out.String(), nil
}

func (r *recordView) key(b api.Batch, envelope, packet bool) string {
	size := 0
	for _, f := range b.Files {
		size += f.Size
	}
	jobs := make([]any, len(r.jobs))
	for i, j := range r.jobs {
		jobs[i] = j
	}
	data, err := pythonJSON([]any{r.uid, r.cid, b.ContentID, []any{len(b.Files), size}, jobs}, true)
	if err != nil {
		return ""
	}
	key := sha(data)
	if envelope {
		return "envelope_v2:" + key
	}
	if packet {
		return sha("packet_diff_v1:" + key)
	}
	return key
}

const coveragePrefix = "sync:record_coverage_wait:v2:"

func (w WaitPolicy) remember(ctx context.Context, key string) {
	if key == "" || w.redis == nil {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
	defer cancel()
	if _, err := w.redis.SetNX(ctx, coveragePrefix+key, "1", w.ttl); err != nil {
		return
	}
}

func (w WaitPolicy) pending(ctx context.Context, r *recordView, key, memo string, packet bool) api.RecordAnswer {
	a := api.RecordAnswer{Wait: unproven, Path: "coverage", Memo: memo, Key: key, Owner: r.content, Packet: packet, Seconds: w.seconds}
	if key != "" && w.redis != nil && inWaitCohort(r.uid, "sync-record-coverage-precheck", w.precheck) {
		ttlCtx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
		defer cancel()
		if ttl, err := w.redis.Do(ttlCtx, "PTTL", coveragePrefix+key); err == nil {
			a.Remaining = int(ttl.Int / 1000)
		}
	}
	return a
}
