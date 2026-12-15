package synchttp

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func fileID(files []map[string]any, id string) (string, bool) {
	for _, file := range files {
		name, ok := file["id"].(string)
		if !ok {
			continue
		}
		legacy, hasLegacy := file["legacy_ids"].([]any)
		if name == id || hasLegacy && slices.Contains(legacy, any(id)) {
			chunks, ok := file["chunk_timestamps"].([]any)
			return name, file["recording_id"] != nil || ok && len(chunks) > 0
		}
	}
	return "", false
}

func (p Ports) play(ctx context.Context, c apix.Call, in apix.Input, path string) output {
	return (audioHandler{p.Store, p.Aux}).play(ctx, c, in, path)
}

func (p audioHandler) play(ctx context.Context, c apix.Call, in apix.Input, path string) output {
	r := PlaybackRequest{Action: strings.TrimPrefix(path, audio), Conversation: in.Path("conversation_id"), Range: in.Header("Range"), Format: "wav"}
	if r.Action == "{audio_file_id}" && len(in.Query("format")) != 0 {
		r.Format = query(in, "format")
		if r.Format != "wav" && r.Format != "pcm" {
			return reply(422, fields{"detail": []fields{{"loc": []string{"query", "format"}, "type": "string_pattern_mismatch", "msg": "String should match pattern '^(wav|pcm)$'", "input": r.Format, "ctx": fields{"pattern": "^(wav|pcm)$"}}}})
		}
	}
	var row AudioConversation
	ok, err := p.Store.Load(ctx, c, "conversations", r.Conversation, &row)
	if err != nil {
		return retryAfter(detail(503, "Audio playback temporarily unavailable"), 10)
	}
	if !ok || row.Deleted {
		return detail(404, "Conversation not found")
	}
	if row.Locked {
		return detail(402, "A paid plan is required to access this conversation.")
	}
	r.Files, r.Epoch = row.Files, row.Epoch
	r.Snapshot = row
	if r.Action == "{audio_file_id}" {
		r.Action = "download"
		var ready bool
		r.FileID, ready = fileID(row.Files, in.Path("audio_file_id"))
		if r.FileID == "" {
			return detail(404, "Audio file not found in conversation")
		}
		if !ready {
			return detail(500, "Audio file has no chunk timestamps")
		}
	}
	return p.resolvePlayback(ctx, c, r)
}

func (p audioHandler) resolvePlayback(ctx context.Context, c apix.Call, r PlaybackRequest) output {
	if r.Action == "precache" && len(r.Files) == 0 {
		return playback(r, Playback{State: "no_audio", Message: "No audio files in conversation"})
	}
	result, err := p.Aux.Play(ctx, c, r)
	if errors.Is(err, ErrUnavailable) || errors.Is(err, ErrDeleting) {
		return retryAfter(detail(503, "Audio playback temporarily unavailable"), 10)
	}
	if err != nil && r.Action == "download" {
		return detail(500, "Failed to download audio file")
	}
	if err != nil {
		return retryAfter(detail(503, "Audio playback temporarily unavailable"), 10)
	}
	return playback(r, result)
}

func playback(req PlaybackRequest, r Playback) output {
	switch req.Action {
	case "precache":
		var message any
		if r.Message != "" {
			message = r.Message
		}
		return reply(200, fields{"status": r.State, "message": message, "audio_file_count": r.Count})
	case "urls":
		if r.Files == nil {
			r.Files = []AudioURL{}
		}
		return reply(200, fields{"audio_files": r.Files, "conversation_audio": r.Conversation, "poll_after_ms": r.Poll})
	}
	return download(req, r)
}

func (p Ports) task(ctx context.Context, c apix.Call, in apix.Input, path string) output {
	t := Task{Action: path}
	if n, err := strconv.Atoi(in.Header("X-CloudTasks-TaskRetryCount")); err == nil {
		t.Retry = n
	}
	if path == census && len(in.Query("age_distribution")) > 0 {
		v, issues := apix.QueryBool(in, "age_distribution")
		if issues != nil {
			return reply(422, fields{"detail": apix.Invalid(issues...).Detail})
		}
		t.Ages = v
	}
	if path == jobs || path == merge {
		if o := taskPayload(in.Body, &t); o.Status != 0 {
			return o
		}
	}
	result, err := p.Aux.Run(ctx, c, t)
	if err != nil {
		return reply(503, fields{"status": "retry"})
	}
	if result.Report != nil {
		return reply(200, result.Report)
	}
	status := 200
	switch result.State {
	case "locked":
		status = 409
	case "account_pending_deletion", "cutover_standby":
		status = 503
	case "retry":
		status = 500
		if string(t.Payload["schema_version"]) == "2" {
			status = 503
		}
	}
	body := fields{"status": result.State}
	if result.Reason != "" {
		body["reason"] = result.Reason
	}
	return reply(status, body)
}

func taskPayload(body []byte, t *Task) output {
	if json.Unmarshal(body, &t.Payload) != nil {
		t.Payload = nil
	}
	str := func(key string) string {
		var v string
		if json.Unmarshal(t.Payload[key], &v) != nil {
			return ""
		}
		return v
	}
	t.Kind, t.UID, t.Conversation, t.FileID = str("kind"), str("uid"), str("conversation_id"), str("audio_file_id")
	if t.Action == jobs {
		switch t.Kind {
		case "batch_final_pass":
			if len(t.Payload) != 3 || !matches(`^[0-9a-f]{64}$`, str("key")) || !matches(`^[0-9a-f]{32}$`, str("task_token")) {
				return reply(400, fields{"status": "invalid_speaker_task"})
			}
		case "sync_reprocess":
		default:
			return reply(200, fields{"status": "dropped", "reason": "legacy_retired"})
		}
	} else {
		var stamps []json.RawMessage
		if t.UID == "" || t.Conversation == "" || string(t.Payload["schema_version"]) != "2" && (t.FileID == "" || json.Unmarshal(t.Payload["timestamps"], &stamps) != nil || stamps == nil) {
			return reply(200, fields{"status": "dropped", "reason": "invalid_payload"})
		}
	}
	return output{}
}
