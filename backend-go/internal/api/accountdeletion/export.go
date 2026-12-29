package accountdeletion

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Record is a portable JSON object.
type Record = map[string]any

// Snapshot contains the portable profile and rows.
type Snapshot struct {
	Profile Record
	Rows    map[string][]Record
}

// Source supplies owner-scoped portable records and retained image bytes.
type Source interface {
	DisplayAudio(Record) Record
	Snapshot(context.Context, apix.Call) (Snapshot, error)
	Pixels(context.Context, apix.Call, string) ([]byte, error)
}

// Export assembles the in-app JSON document. Only the streaming variant has
// the final completion field. Missing required bytes invalidate the whole file.
func Export(ctx context.Context, c apix.Call, src Source, stream bool) ([]byte, error) {
	snap, err := src.Snapshot(ctx, c)
	if err != nil {
		return nil, err
	}
	if snap.Profile == nil {
		snap.Profile = Record{}
	}
	doc := Record{"profile": snap.Profile}
	groups := map[string]Record{}
	for _, t := range Inventory() {
		if t.Key == "" {
			continue
		}
		rows := visible(t.Key, snap.Rows[t.Key], src.DisplayAudio)
		var include bool
		rows, include, err = optional(ctx, c, src, t.Key, rows)
		if err != nil {
			return nil, err
		}
		if !include {
			continue
		}
		if t.Section == "" {
			doc[t.Key] = rows
			continue
		}
		if groups[t.Section] == nil {
			groups[t.Section] = Record{}
			doc[t.Section] = groups[t.Section]
		}
		groups[t.Section][t.Key] = rows
	}
	if err = c.Err(); err != nil {
		return nil, err
	}
	data, err := json.Marshal(doc)
	if err != nil {
		return nil, err
	}
	if stream {
		data = append(data[:len(data)-1], []byte(`,"export_complete": true}`)...)
	}
	return data, nil
}

func images(ctx context.Context, c apix.Call, src Source, rows []Record, frames bool) ([]Record, error) {
	var out []Record
	for _, row := range rows {
		if frames {
			state, ok := row["state"].(string)
			if !ok {
				continue
			}
			clean := row["cleanup_state"] == "deleted" || row["cleanup_state"] == "not_required"
			if state != "uploaded" && state != "attached" && (clean || row["storage_id"] == nil) {
				out = append(out, row)
				continue
			}
		}
		m, err := manifest(ctx, c, src, row, frames)
		if err != nil {
			return nil, err
		}
		if frames {
			row["image_manifest"] = m
			out = append(out, row)
		} else {
			out = append(out, m)
		}
	}
	return out, nil
}

func manifest(ctx context.Context, c apix.Call, src Source, r Record, frame bool) (Record, error) {
	id := r["id"]
	conv := textField(r["parent_id"])
	if frame {
		conv = textField(r["conversation_id"])
		if request, ok := r["request_id"].(string); ok && request != "" {
			id = request
		}
	}
	m := Record{"conversation_id": conv, "photo_id": id, "content_type": r["content_type"], "created_at": r["created_at"], "storage_id": r["storage_id"], "bytes_available": false}
	storage := textField(r["storage_id"])
	var data []byte
	var err error
	switch {
	case !frame && r["base64"] != nil && r["base64"] != "":
		encoded := textField(r["base64"])
		data, err = base64.StdEncoding.Strict().DecodeString(encoded)
	case storage != "":
		data, err = src.Pixels(ctx, c, storage)
	case !frame:
		m["bytes_unavailable_reason"] = "no_retained_bytes_reference"
		return m, nil
	}
	if err != nil || len(data) == 0 {
		return nil, errors.New("incomplete retained image")
	}
	m["bytes_available"] = true
	m["bytes_base64"] = base64.StdEncoding.EncodeToString(data)
	return m, nil
}

func textField(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func optional(ctx context.Context, c apix.Call, src Source, key string, rows []Record) ([]Record, bool, error) {
	switch key {
	case "conversation_photo_manifest", "frame_requests":
		converted, err := images(ctx, c, src, rows, key == "frame_requests")
		return converted, len(converted) > 0, err
	case "frame_vision_receipts", "conversation_keyframe_jobs":
		return rows, len(rows) > 0, nil
	default:
		return rows, true, nil
	}
}

// visible drops the rows Python's export readers drop: soft-deleted rows from
// iter_all_conversations (is_soft_deleted) and iter_all_action_items, and failed
// conversations (is_visible_conversation). Every other section, including
// dismissed people, is exported whole.
func visible(key string, rows []Record, displayAudio func(Record) Record) []Record {
	filter := key == "conversations" || key == "action_items"
	out := make([]Record, 0, len(rows))
	for _, row := range rows {
		if filter && truthy(row["deleted"]) {
			continue
		}
		if key == "conversations" {
			if row["status"] == "failed" {
				continue
			}
			row = displayAudio(row)
		}
		out = append(out, row)
	}
	return out
}

// truthy matches Python's bool() for the Firestore scalar types.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case int64:
		return x != 0
	case float64:
		return x != 0
	default:
		return true
	}
}
