package synchttp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// LocalTranscript carries the normalized on-device segments in request order.
type LocalTranscript struct {
	IDs                       []string
	Session, Target, Language string
	Segments                  []map[string]any
	Start, Finish             time.Time
}

// ReplayReceipt distinguishes a durable retry from a newly settled hold.
type ReplayReceipt struct {
	ID              string
	Existing, Retry bool
	Count           int
}

// ReplayError carries the bounded detail of a rejected settlement.
type ReplayError struct {
	Code, Conversation string
}

func (e ReplayError) Error() string { return e.Code }

// HeldCommit admits transcripts under the same budget as the held audio reads.
func HeldCommit(stage string, commit func(context.Context, apix.Call, LocalTranscript) (ReplayReceipt, error)) apix.Unit {
	p := heldPolicy()
	p.Effect = apix.EffectMutation
	p.AuthActivity = apix.AuthWithActivityHooks
	p.MaxBodyBytes = 8 << 20
	p.JSONBody = true
	r := apix.Route{Method: "POST", Pattern: HeldPath + "/commit", Policy: p}
	if commit != nil {
		r.Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil }, func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			q, o := localTranscript(in.Body)
			if o.Status == 422 {
				return o, nil
			}
			if stage != "dev" && stage != "prod" {
				return detail(503, "held_replay_stage_unavailable"), nil
			}
			if o.Status != 0 {
				return o, nil
			}
			rec, err := commit(ctx, c, q)
			if err != nil {
				return replayFailure(err)
			}
			body := fields{"status": "committed", "committed_segment_ids": q.IDs, "conversation_id": rec.ID, "rejoined_existing": rec.Existing, "home_visible": true, "segment_count": rec.Count}
			if rec.Retry {
				body["status"] = "already_committed"
				body["segment_count"] = nil
			}
			return reply(200, body), nil
		}, func(o output) output { return o })
	}
	return apix.Unit{Name: "synchttp-held-commit", Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{r}}
}

func replayFailure(err error) (output, error) {
	e, ok := errors.AsType[ReplayError](err)
	if !ok {
		return internalFailure()
	}
	switch e.Code {
	case "held_unit_not_found", "target_conversation_not_found":
		return detail(404, e.Code), nil
	case "invalid_target_conversation_id", "mixed_target_conversations", "target_conversation_mismatch":
		return detail(400, e.Code), nil
	}
	d := fields{"code": e.Code}
	if e.Conversation != "" {
		d["conversation_id"] = e.Conversation
	}
	return reply(409, fields{"detail": d}), nil
}

func replayPath(id string) bool {
	return id != "" && id != "." && id != ".." && !strings.ContainsAny(id, "/\\\x00")
}

// ReplayTarget checks both the stored binding and the optional request ID.
func ReplayTarget(id string) bool {
	return replayPath(id) && strings.TrimSpace(id) != "" && len(id) <= 256 && (!strings.HasPrefix(id, "__") || !strings.HasSuffix(id, "__"))
}

func localTranscript(data []byte) (LocalTranscript, output) {
	var q LocalTranscript
	m, o := bodyModel(data)
	if o.Status != 0 {
		return q, o
	}
	seen := map[string]bool{}
	invalid := false
	for i, item := range m.list("segment_ids", 100) {
		id, ok := item.(string)
		if !ok {
			m.problem([]any{"body", "segment_ids", i}, "string_type", "Input should be a valid string", item, nil)
		}
		if id != "" && !seen[id] {
			seen[id] = true
			q.IDs = append(q.IDs, id)
			invalid = invalid || !replayPath(id)
		}
	}
	for i, item := range m.list("segments", 500) {
		if seg := m.localSegment(i, item); seg != nil {
			q.Segments = append(q.Segments, seg)
		}
	}
	q.Session = m.text(m.data, "client_session_id", 128, "", "body")
	if m.data["target_conversation_id"] != nil {
		q.Target = m.text(m.data, "target_conversation_id", 0, "", "body")
	}
	q.Start = m.replayTime("started_at")
	q.Finish = m.replayTime("finished_at")
	q.Language = "en"
	if _, ok := m.data["language"]; ok {
		q.Language = m.text(m.data, "language", 0, "", "body")
	}
	extras := fields{}
	for k, v := range m.data {
		switch k {
		case "segment_ids", "segments", "client_session_id", "target_conversation_id", "started_at", "finished_at", "language":
		default:
			extras[k] = v
		}
	}
	if len(extras) > 0 {
		m.extraFields(data, extras)
	}
	switch {
	case len(m.issues) > 0:
		return q, m.result()
	case len(q.IDs) == 0 || invalid:
		return q, detail(400, "invalid_segment_ids")
	case m.data["target_conversation_id"] != nil && !ReplayTarget(q.Target):
		return q, detail(400, "invalid_target_conversation_id")
	case len(q.Segments) == 0:
		return q, detail(400, "invalid_segments")
	}
	return q, output{}
}

func (m *model) replayTime(key string) time.Time {
	value := m.data[key]
	if value == nil {
		return time.Time{}
	}
	raw := fmt.Sprint(value)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05", time.DateOnly} {
		if v, err := time.Parse(layout, raw); err == nil {
			return v.UTC()
		}
	}
	if n, err := strconv.ParseFloat(raw, 64); err == nil && math.Abs(n) < 253402300800000 {
		if math.Abs(n) > 2e10 {
			n /= 1000
		}
		sec, frac := math.Modf(n)
		return time.Unix(int64(sec), int64(math.Round(frac*1e6))*1000).UTC()
	}
	reason := "input is too short"
	m.problem([]any{"body", key}, "datetime_from_date_parsing", "Input should be a valid datetime or date, "+reason, value, fields{"error": reason})
	return time.Time{}
}

func (m *model) localSegment(i int, item any) fields {
	row, ok := item.(fields)
	path := []any{"body", "segments", i}
	if !ok {
		m.problem(path, "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", item, nil)
		return nil
	}
	out := fields{"id": "local-" + strconv.Itoa(i), "speaker": "SPEAKER_00", "speaker_id": 0, "is_user": false, "person_id": nil, "translations": []any{}, "stt_provider": "on_device:local"}
	for _, key := range []string{"id", "text", "speaker", "speaker_id", "is_user", "person_id", "start", "end", "stt_provider"} {
		v, exists := row[key]
		switch key {
		case "text":
			out[key] = strings.TrimSpace(m.text(row, key, math.MaxInt, "", path...))
		case "start", "end", "speaker_id":
			out[key] = m.segmentNumber(row, key, append(path, key))
		case "is_user":
			if exists {
				out[key] = m.replayBool(v, append(path, key))
			}
		default:
			if !exists || v == nil && (key == "id" || key == "person_id") {
				continue
			}
			s := m.text(row, key, 0, "", path...)
			if s != "" || key == "person_id" {
				out[key] = s
			}
		}
	}
	if out["text"] == "" {
		return nil
	}
	if provider := heldText(out["stt_provider"]); !strings.HasPrefix(provider, "on_device:") {
		out["stt_provider"] = "on_device:" + provider
	}
	return out
}

func (m *model) segmentNumber(row fields, key string, path []any) any {
	v, exists := row[key]
	integer := key == "speaker_id"
	if !exists {
		if !integer {
			m.problem(path, "missing", "Field required", row, nil)
		}
		return 0
	}
	raw := strings.TrimSpace(fmt.Sprint(v))
	switch v {
	case true:
		raw = "1"
	case false:
		raw = "0"
	}
	n, err := strconv.ParseFloat(raw, 64)
	switch {
	case err != nil || math.IsNaN(n) || math.IsInf(n, 0):
		typ, word, article := "float", "number", "a "
		if integer {
			typ, word, article = "int", "integer", "an "
		}
		if _, str := v.(string); str {
			m.problem(path, typ+"_parsing", "Input should be a valid "+word+", unable to parse string as "+article+word, v, nil)
		} else {
			m.problem(path, typ+"_type", "Input should be a valid "+word, v, nil)
		}
	case integer:
		if n != float64(int64(n)) {
			m.problem(path, "int_from_float", "Input should be a valid integer, got a number with a fractional part", v, nil)
		}
		return int64(n)
	case n < 0:
		m.problem(path, "greater_than_equal", "Input should be greater than or equal to 0", v, fields{"ge": apix.Float(0)})
	}
	return n
}

func (m *model) replayBool(v any, path []any) bool {
	switch strings.ToLower(fmt.Sprint(v)) {
	case "1", "t", "true", "yes", "y", "on":
		return true
	case "0", "f", "false", "no", "n", "off":
	default:
		m.problem(path, "bool_parsing", "Input should be a valid boolean, unable to interpret input", v, nil)
	}
	return false
}

func (m *model) extraFields(data []byte, extras fields) {
	d := json.NewDecoder(bytes.NewReader(data))
	if _, err := d.Token(); err != nil {
		return
	}
	for d.More() {
		name, err := d.Token()
		k, ok := name.(string)
		if err != nil || !ok {
			return
		}
		if v, ok := extras[k]; ok {
			m.problem([]any{"body", k}, "extra_forbidden", "Extra inputs are not permitted", v, nil)
			delete(extras, k)
		}
		var raw json.RawMessage
		if err := d.Decode(&raw); err != nil {
			return
		}
	}
}
