package synchttp

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// PrecacheName selects Cloud Tasks playback preparation.
const PrecacheName = "synchttp-audio-precache"

// AudioPorts binds the conversation snapshot and the fixed audio queue.
type AudioPorts struct {
	RecordingCuts func(fields, string) ([][2]time.Time, bool)
	History       func(context.Context, apix.Call, fields, string, string) bool
	Artifacts     PlaybackArtifacts
	Encode        func(any) ([]byte, error)
	Row           func(context.Context, apix.Call, string, bool) (fields, error)
	Dispatch      func(context.Context, apix.Call, string, []byte, time.Time) (bool, error)
	Clock         clock.Clock
	Demand        bool
	CloseFastPath bool
}

// PrecacheUnit triggers the same per-file named tasks as playback polling.
func PrecacheUnit(p AudioPorts) apix.Unit {
	const path = audio + "precache"
	policy := routePolicy("POST", path)
	policy.Headers = append(policy.Headers, "X-App-Platform", "X-App-Version")
	policy.AuthActivity = apix.AuthWithActivityHooks
	handle := apix.Typed(playbackRequest,
		func(ctx context.Context, c apix.Call, r PlaybackRequest) (output, error) {
			row, o, err := p.owner(ctx, c, r, false)
			if err != nil || o.Status != 0 {
				return o, err
			}
			return p.precache(ctx, c, r.Conversation, row)
		}, func(o output) output { return o })
	return apix.Unit{Name: PrecacheName, Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "POST", Pattern: path, Policy: policy, Handle: handle}}}
}

func playbackRequest(in apix.Input) (PlaybackRequest, *apix.Error) {
	return PlaybackRequest{Conversation: in.Path("conversation_id"), Platform: in.Header("X-App-Platform"), Version: in.Header("X-App-Version")}, nil
}

func (p AudioPorts) owner(ctx context.Context, c apix.Call, r PlaybackRequest, urls bool) (fields, output, error) {
	row, err := p.Row(ctx, c, r.Conversation, false)
	if err != nil {
		return nil, output{}, err
	}
	if row == nil {
		return nil, detail(404, "Conversation not found"), nil
	}
	locked := detail(402, "A paid plan is required to access this conversation.")
	if heldOrigin(row["is_locked"]) {
		return nil, locked, nil
	}
	if p.History != nil && p.History(ctx, c, row, r.Platform, r.Version) {
		locked.Header = headers{"X-Omi-Lock-Reason": "history"}
		return nil, locked, nil
	}
	if raw, has := row["audio_files"]; has && (!urls || raw != nil || row["recording_pieces"] == nil) {
		if _, ok := raw.([]any); !ok || len(audioFiles(row)) != len(items(raw)) {
			o, err := internalFailure()
			return nil, o, err
		}
	}
	return row, output{}, nil
}

func audioFiles(row fields) []fields {
	var files []fields
	if list, ok := row["audio_files"].([]any); ok {
		for _, item := range list {
			if file, ok := item.(fields); ok {
				files = append(files, file)
			}
		}
	}
	return files
}

// PlaybackRow expands every valid packed list. A remaining string is unreadable.
func damaged(file fields) bool {
	_, bad := file["chunk_spans"].(string)
	return bad
}

func (p AudioPorts) precache(ctx context.Context, c apix.Call, id string, row fields) (output, error) {
	files := audioFiles(row)
	if len(files) == 0 {
		return playback(PlaybackRequest{Action: "precache"}, Playback{State: "no_audio", Message: "No audio files in conversation"}), nil
	}
	aliases := false
	for _, file := range files {
		if plain(file["recording_id"]) != "" {
			aliases = true
		}
	}
	n := 0
	for _, file := range files {
		if damaged(file) {
			continue
		}
		rid, source, record := id, file, row
		if aliases {
			owner, o, err := p.refresh(ctx, c, id)
			if err != nil || o.Status != 0 {
				return o, err
			}
			rid, source, record, o, err = p.resolve(ctx, c, owner, file, false)
			if err != nil || o.Status != 0 {
				return o, err
			}
		}
		if damaged(source) {
			continue
		}
		n++
		p.enqueue(ctx, c, rid, source, "precache_endpoint", plain(record["playback_eager_epoch"]), "")
	}
	if n == 0 {
		return playback(PlaybackRequest{Action: "precache"}, Playback{State: "unavailable", Message: "sound unavailable"}), nil
	}
	return playback(PlaybackRequest{Action: "precache"}, Playback{State: "started", Count: &n}), nil
}

func (p AudioPorts) refresh(ctx context.Context, c apix.Call, id string) (fields, output, error) {
	owner, err := p.Row(ctx, c, id, false)
	if err != nil || owner == nil || heldOrigin(owner["is_locked"]) {
		return nil, detail(404, "Conversation not found"), err
	}
	return owner, output{}, nil
}

func (p AudioPorts) resolve(ctx context.Context, c apix.Call, owner, file fields, trim bool) (string, fields, fields, output, error) {
	id := plain(owner["id"])
	rid := plain(file["recording_id"])
	if rid == "" {
		return id, file, owner, output{}, nil
	}
	// A source read checks every claimant, including for whole-file precache.
	record, err := p.Row(ctx, c, rid, true)
	if err != nil || heldOrigin(record["is_locked"]) || !claimedBy(record, id) ||
		(record["v3_audio_erased"] != nil && record["v3_audio_erased"] != false) ||
		(record["v3_audio_purge_pending"] != nil && record["v3_audio_purge_pending"] != false) {
		return "", nil, nil, detail(404, "Audio file not found in conversation"), err
	}
	if !trim {
		if cuts, valid := p.recordingCuts(record, ""); !valid || len(cuts) != 0 {
			return "", nil, nil, detail(404, "Audio file not found in conversation"), nil
		}
	}
	source := plain(file["recording_file_id"])
	if source == "" {
		source = plain(file["id"])
	}
	for _, original := range audioFiles(record) {
		if original["id"] == source {
			return rid, original, record, output{}, nil
		}
	}
	return "", nil, nil, detail(404, "Audio file not found in recording"), nil
}

func claimedBy(record fields, id string) bool {
	if claims, ok := record["claims"].([]any); ok {
		for _, claim := range claims {
			if item, ok := claim.(fields); ok && item["conversation_id"] == id {
				return true
			}
		}
	}
	return false
}

func (p AudioPorts) enqueue(ctx context.Context, c apix.Call, id string, file fields, caller, epoch, retry string) {
	key := plain(file["id"])
	stamps, ok := file["chunk_timestamps"].([]any)
	if key == "" || !ok || len(stamps) == 0 {
		return
	}
	times := make([]any, len(stamps))
	for i, v := range stamps {
		times[i] = v
		if n, isFloat := v.(float64); isFloat {
			times[i] = apix.Float(n)
		}
	}
	payload := fields{"schema_version": 1, "uid": c.Tenant(), "conversation_id": id, "audio_file_id": key, "caller": caller, "timestamps": times}
	if hash := plain(file["source_fingerprint"]); hash != "" {
		payload["source_fingerprint"] = hash
	}
	p.task(ctx, c, "am-"+id+"-"+key, payload, epoch, retry)
}

func (p AudioPorts) task(ctx context.Context, c apix.Call, name string, payload fields, epoch, retry string) {
	suffix := ""
	if p.Demand {
		now := p.Clock.Now()
		payload["on_demand"] = true
		payload["requested_at"] = apix.Float(float64(now.UnixMicro()) / 1e6)
		suffix = fmt.Sprintf("-d%d", now.Unix()/3600)
	} else if epoch != "" {
		payload["playback_epoch"] = epoch
		suffix = "-r" + epoch
	}
	if retry != "" {
		payload["recovery_epoch"] = retry
		suffix = "-r" + retry
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return
	}
	// A later poll retries an unsuccessful enqueue under this same task name.
	if _, err = p.Dispatch(ctx, c, name+suffix, body, time.Time{}); err != nil {
		return
	}
}

func internalFailure() (output, error) {
	return output{}, &apix.Error{Status: 500, Raw: []byte("Internal Server Error"), Header: headers{"Content-Type": "text/plain; charset=utf-8"}, Reason: "sync_response"}
}
