package adminopstail

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	bundleLimit  = 4 << 20
	encodedLimit = (bundleLimit + 2) / 3 * 4
	retentionMS  = 30 * 86400000
)

func (q *request) device(body []byte) *apix.Error {
	var wire any
	if len(body) == 0 || json.Unmarshal(body, &wire) != nil || wire == nil {
		return apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	obj, ok := wire.(map[string]any)
	if !ok {
		return apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: wire})
	}
	value, present := obj["bundle_base64"]
	loc := []any{"body", "bundle_base64"}
	if !present {
		return apix.Invalid(apix.Issue{Type: "missing", Loc: loc, Msg: "Field required", Input: wire})
	}
	encoded, ok := value.(string)
	if !ok {
		return apix.Invalid(apix.Issue{Type: "string_type", Loc: loc, Msg: "Input should be a valid string", Input: value})
	}
	if len(encoded) > encodedLimit {
		return fault(413, "Diagnostics bundle is too large")
	}
	data, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil || strings.ContainsAny(encoded, "\r\n") {
		return fault(400, "Invalid base64 diagnostics bundle")
	}
	if len(data) > bundleLimit {
		return fault(413, "Diagnostics bundle is too large")
	}
	var doc any
	if !utf8.Valid(data) || json.Unmarshal(data, &doc) != nil {
		return fault(400, "Diagnostics bundle must be JSON")
	}
	version := object(doc)["schema_version"]
	if version != float64(2) && version != float64(3) {
		return fault(400, "Unsupported diagnostics schema")
	}
	q.payload = data
	return nil
}

func (p Ports) upload(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
	if q.name == "bundle" {
		ticket, err := p.Storage.Upload(ctx, c, q.payload)
		if err != nil {
			return apix.Output{}, err
		}
		return apix.Output{Status: 201, Body: Object{"ticket": ticket}}, nil
	}
	if !p.Config.ChunkEnabled {
		return apix.Output{}, fault(503, "Technical reports are disabled")
	}
	ok, err := p.Diagnostics.Enrolled(ctx, c, q.platform)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok {
		return apix.Output{}, fault(403, "Account is not enrolled in recording diagnostics")
	}
	now := p.Clock.Now().UnixMilli()
	if q.observed <= now-retentionMS || q.observed > now+5*time.Minute.Milliseconds() {
		return apix.Output{}, fault(422, "Invalid observation time")
	}
	if err = p.Diagnostics.RetentionReady(ctx, c); err != nil {
		return apix.Output{}, fault(503, "Recording diagnostics retention is unavailable")
	}
	if err = p.Store.Chunk(ctx, c, p.Clock.Now(), q.observed, q.payload); err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Status: 201, Body: Object{"accepted": true}}, nil
}

// The technical upload is a closed wire schema. Validate every nested key before persistence.
type check func(any) bool

func bounded(low, high int64) check {
	return func(v any) bool {
		n, ok := v.(json.Number)
		if !ok {
			return false
		}
		x, err := n.Int64()
		return err == nil && x >= low && x <= high
	}
}
func pattern(expr string) check {
	re := regexp.MustCompile("^(" + expr + ")$")
	return func(v any) bool { s, ok := v.(string); return ok && re.MatchString(s) }
}
func boolean(v any) bool { _, ok := v.(bool); return ok }
func value(m Object, k string) int64 {
	n, ok := m[k].(json.Number)
	if !ok {
		return 0
	}
	i, err := n.Int64()
	if err != nil {
		return 0
	}
	return i
}

type schema map[string]check

func valid(m Object, required, optional schema) bool {
	if m == nil {
		return false
	}
	for key, verify := range required {
		if !verify(m[key]) {
			return false
		}
	}
	for key, v := range m {
		if required[key] != nil {
			continue
		}
		verify := optional[key]
		if verify == nil {
			return false
		}
		if v == nil {
			delete(m, key)
		} else if !verify(v) {
			return false
		}
	}
	return true
}

func list(maxRows int, row check) check {
	return func(v any) bool {
		a, ok := v.([]any)
		if !ok || len(a) > maxRows {
			return false
		}
		for _, item := range a {
			if !row(item) {
				return false
			}
		}
		return true
	}
}

func health(v any) bool {
	count, pct := bounded(0, 2147483647), bounded(0, 100)
	return valid(object(v), nil, schema{"reconnects": count, "failed_connects": count, "battery_min": pct, "battery_max": pct, "packets_received": count, "packets_expected": count, "pending_audio_ms": bounded(0, 1<<53-1), "weakest_disconnect_rssi": bounded(-127, -1)})
}

func chunk(stamp check) check {
	receipt := pattern(`bp_(wh_)?[0-9a-f]{64}|(bp_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}`)
	state := pattern("empty_local|miss|uploaded|synced|corrupted|outsideRecoveryWindow|unsupportedAudio|uploadRejected")
	digest := pattern("[0-9a-f]{64}")
	return func(v any) bool {
		m := object(v)
		return valid(m, schema{"key": digest, "start_ms": stamp, "end_ms": stamp, "estimated": boolean, "state": state},
			schema{"sealed_ms": stamp, "phone_accepted_ms": stamp, "phone_confirmed_ms": stamp, "receipt": receipt}) && value(m, "start_ms") <= value(m, "end_ms")
	}
}

func intervals(since, observed int64) check {
	size := bounded(0, 1<<53-1)
	stamp := bounded(since, observed)
	required := schema{"interval_id": pattern("[0-9a-f]{64}"), "start_ms": stamp, "end_ms": stamp,
		"mode":    pattern("phone_live|phone_batch|pendant_live|pendant_batch|upload"),
		"network": pattern("wifi|cellular|offline|other|mixed|unknown"), "app_state": pattern("resumed|inactive|hidden|paused|detached|mixed|unknown"),
		"rss_start_bytes": size, "rss_end_bytes": size, "wal_written_bytes": size, "batch_body_attempted_bytes": size, "ble_bytes": size, "websocket_bytes": size}
	return list(128, func(v any) bool {
		m := object(v)
		if !valid(m, required, schema{"cpu_ms": size, "unplugged_endpoint_drop_pp": bounded(0, 100), "thermal_elevated": boolean}) {
			return false
		}
		start, end := value(m, "start_ms"), value(m, "end_ms")
		if start < since || end <= start || end-start > 1200000 {
			return false
		}
		since = end
		return true
	})
}

func captureIntervals(since, observed int64, count check) check {
	stamp := bounded(since, observed)
	required := schema{"start_ms": stamp, "end_ms": stamp, "persisted_frames": count, "upload_attempts": count, "receipts": count}
	optional := schema{"ble_frames": count, "pending_ranges": count, "pending_wals": count}
	return list(192, func(v any) bool {
		row := object(v)
		if !valid(row, required, optional) {
			return false
		}
		start, end := value(row, "start_ms"), value(row, "end_ms")
		if start < since || end <= start || end-start > 600000 {
			return false
		}
		since = end
		return true
	})
}

func storage(stamp check) check {
	size := bounded(0, 1<<53-1)
	return func(v any) bool {
		return valid(object(v), schema{"observed_ms": stamp, "audio_bytes": size, "database_bytes": size, "model_bytes": size, "cache_bytes": size, "other_bytes": size}, nil)
	}
}

func validPage(m Object) bool {
	count := bounded(0, 2147483647)
	obs, since := value(m, "observed_ms"), value(m, "since_ms")
	stamp := bounded(max(1, obs-retentionMS), obs)
	if !valid(m, schema{"version": bounded(1, 1), "window": count, "observed_ms": bounded(1, 4102444799999), "since_ms": stamp,
		"platform": pattern("ios|android"), "report_id": pattern("[0-9a-f]{64}"), "page": bounded(0, 63), "pages": bounded(1, 64), "omitted": count,
		"health": health, "chunks": list(200, chunk(stamp))},
		schema{"firmware": pattern(`[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}`), "build": count, "phone_intervals": intervals(since, obs), "capture_intervals": captureIntervals(since, obs, count), "phone_storage": storage(stamp)}) {
		return false
	}
	page := value(m, "page")
	return page < value(m, "pages") && value(m, "window") == obs/43200000 && (page == 0 || m["capture_intervals"] == nil && m["phone_intervals"] == nil && m["phone_storage"] == nil)
}

func (q *request) chunkInput(body []byte) *apix.Error {
	var m Object
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	if !json.Valid(body) || decoder.Decode(&m) != nil || !validPage(m) {
		return fault(422, "Invalid technical report")
	}
	q.observed = value(m, "observed_ms")
	q.platform = text(m["platform"])
	data, err := json.Marshal(m)
	if err != nil {
		return invalid()
	}
	q.payload = data
	return nil
}
