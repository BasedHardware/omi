package batchconv

import (
	"bytes"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
)

func firestoreFields(fields map[string]json.RawMessage) (map[string]any, error) {
	result := make(map[string]any, len(fields))
	for name, wire := range fields {
		dec := json.NewDecoder(bytes.NewReader(wire))
		dec.UseNumber()
		var parsed any
		if !json.Valid(wire) || dec.Decode(&parsed) != nil {
			return nil, ErrPlan
		}
		value, err := firestoreValue(name, parsed)
		if err != nil {
			return nil, err
		}
		result[name] = value
	}
	return result, nil
}

func firestoreValue(name string, raw any) (any, error) {
	switch v := raw.(type) {
	case json.Number:
		if !strings.ContainsAny(string(v), ".eE") {
			return v.Int64()
		}
		return v.Float64()
	case string:
		if timestampField(name) {
			stamp, err := time.Parse(time.RFC3339Nano, v)
			if err != nil {
				return nil, ErrPlan
			}
			return stamp, nil
		}
	case []any:
		for i, item := range v {
			converted, err := firestoreValue(name, item)
			if err != nil {
				return nil, err
			}
			v[i] = converted
		}
	case map[string]any:
		for key, item := range v {
			converted, err := firestoreValue(key, item)
			if err != nil {
				return nil, err
			}
			v[key] = converted
		}
	}
	return raw, nil
}

func timestampField(name string) bool {
	switch name {
	case "created_at", "started_at", "finished_at", "updated_at", "recorded_start", "recorded_end", "arrival_at",
		"first_week_outcome_at", "speech_landed_at", "manual_end", "summary_covers_through", "deleted_at",
		"v3_finalized_at", "expires_at", "capture_received_at", "sync_recorded_end_at", "home_sort_at", "home_started_at":
		return true
	default:
		return false
	}
}

func wireFields(fields map[string]any) (map[string]json.RawMessage, error) {
	result := make(map[string]json.RawMessage, len(fields))
	for key, val := range fields {
		raw, err := json.Marshal(val)
		if err != nil {
			return nil, ErrPlan
		}
		result[key] = raw
	}
	return result, nil
}

func (r *Reader) point(row batch.ConversationRow) (batch.ConversationDocument, error) {
	snap, err := r.readRow(row)
	result := batch.ConversationDocument{Row: row}
	if err != nil || snap.fields == nil {
		return result, err
	}
	fields := snap.fields
	if row.Collection == "conversations" {
		fields, err = decode(r.codec, r.owner, fields)
		if err != nil {
			return result, err
		}
	}
	if row.Collection == "deleted_conversations" {
		fields = map[string]any{"exists": true}
	}
	result.Revision = snap.version.UTC().Format(time.RFC3339Nano)
	result.Fields, err = wireFields(fields)
	return result, err
}

func copyFields(fields map[string]any, keys ...string) map[string]any {
	result := make(map[string]any, len(keys))
	for _, name := range keys {
		if raw, ok := fields[name]; ok {
			result[name] = raw
		}
	}
	return result
}

func effectiveField(fields, current map[string]any, key string) any {
	if raw, ok := fields[key]; ok {
		return raw
	}
	return current[key]
}
