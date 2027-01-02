package synchttp

import (
	"context"
	"math"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AudioURLsName selects polling with dispatch to the existing artifact worker.
const AudioURLsName = "synchttp-audio-urls"

// PlaybackArtifacts resolves a current artifact or a generation-bound retry.
type PlaybackArtifacts interface {
	ForOwner(context.Context, apix.Call) PlaybackArtifacts
	Signed(context.Context, apix.Call, string, string, bool) (string, error)
	Failure(context.Context, apix.Call, string, string, string) (bool, string, error)
}

// AudioURLsUnit may create merge tasks, so it requires write selection.
func AudioURLsUnit(p AudioPorts) apix.Unit {
	const path = audio + "urls"
	policy := routePolicy("GET", path)
	policy.Headers = append(policy.Headers, "X-App-Platform", "X-App-Version")
	policy.AuthActivity = apix.AuthWithActivityHooks
	handle := apix.Typed(playbackRequest,
		func(ctx context.Context, c apix.Call, r PlaybackRequest) (output, error) {
			row, o, err := p.owner(ctx, c, r, true)
			if err != nil || o.Status != 0 {
				return o, err
			}
			return p.urls(ctx, c, r.Conversation, row)
		}, func(o output) output { return o })
	return apix.Unit{Name: AudioURLsName, Reasons: []apix.Reason{"sync_response", "playback_repair"}, Routes: []apix.Route{{Method: "GET", Pattern: path, Policy: policy, Handle: handle}}}
}

func (p AudioPorts) urls(ctx context.Context, c apix.Call, id string, row fields) (output, error) {
	originals := originalIDs(row)
	files := audioFiles(row)
	list := []AudioURL{}
	var entry fields
	var poll any
	pieces := row["recording_pieces"] != nil || slices.ContainsFunc(files, func(file fields) bool { return plain(file["recording_id"]) != "" })
	if len(files) == 0 && !pieces {
		return p.emptyURLs(row)
	}
	p.Artifacts = p.Artifacts.ForOwner(ctx, c)
	var err error
	if pieces {
		var o output
		row, o, err = p.refresh(ctx, c, id)
		if err != nil || o.Status != 0 {
			return o, err
		}
		files = audioFiles(row)
	} else {
		var pending bool
		list, pending, err = p.partURLs(ctx, c, id, files, plain(row["playback_eager_epoch"]))
		if err != nil {
			return output{}, err
		}
		if pending {
			poll = 3000
		}
	}
	var windows playbackWindows
	entry, err = p.conversationURL(ctx, c, id, row, &windows)
	if err != nil {
		return output{}, err
	}
	if entry["status"] == "pending" {
		poll = 3000
	}
	list, ok := windows.fileURLs(files, list, pieces, entry)
	if !ok {
		return internalFailure()
	}
	return reply(200, fields{"audio_files": list, "conversation_audio": entry, "poll_after_ms": poll, "original_file_ids": originals}), nil
}

func (windows *playbackWindows) fileURLs(files []fields, list []AudioURL, pieces bool, entry fields) ([]AudioURL, bool) {
	if pieces && (windows.damaged || entry["status"] != "cached") {
		// Only the conversation artifact has the trimmed timeline. Never repeat its URL per alias.
		for _, file := range files {
			key := plain(file["id"])
			status := plain(entry["status"])
			if windows.damaged && !windows.usable[key] {
				status = "unavailable"
			}
			list = append(list, AudioURL{ID: key, Status: status})
		}
	}
	if len(list) > 0 && !setDurations(files, list, pieces) {
		return nil, false
	}
	if windows.damaged && entry["status"] == "cached" {
		list = slices.DeleteFunc(list, func(item AudioURL) bool { return windows.usable[item.ID] })
	}
	return list, true
}

func (p AudioPorts) emptyURLs(row fields) (output, error) {
	// Only this legacy branch calls refresh_on_open. Never claim that
	// batch audio is absent while Python can still rebuild its index.
	if p.CloseFastPath && (row["record_lane_owner"] == "batch_live_v1" || row["record_lane_owner"] == "batch_sync_v1") {
		return output{}, &apix.Error{Status: 503, Reason: "playback_repair", Detail: "Playback metadata repair is unavailable", Header: headers{"Retry-After": "30"}}
	}
	return reply(200, fields{"audio_files": []AudioURL{}, "conversation_audio": nil, "poll_after_ms": nil, "original_file_ids": originalIDs(row)}), nil
}

func (p AudioPorts) partURLs(ctx context.Context, c apix.Call, id string, files []fields, epoch string) ([]AudioURL, bool, error) {
	list := []AudioURL{}
	var queue []fields
	var retries []string
	for _, file := range files {
		key := plain(file["id"])
		if key == "" {
			continue
		}
		if damaged(file) {
			list = append(list, AudioURL{ID: key, Status: "unavailable"})
			continue
		}
		item, retry, err := p.partURL(ctx, c, id, key)
		if err != nil {
			return nil, false, err
		}
		list = append(list, item)
		if item.Status == "pending" {
			queue = append(queue, file)
			retries = append(retries, retry)
		}
	}
	for i, file := range queue {
		p.enqueue(ctx, c, id, file, "sync_urls", epoch, retries[i])
	}
	return list, len(queue) > 0, nil
}

func (p AudioPorts) partURL(ctx context.Context, c apix.Call, id, key string) (AudioURL, string, error) {
	item := AudioURL{ID: key, Status: "cached"}
	for i, kind := range []string{"audio/mpeg", "audio/wav"} {
		value, err := p.Artifacts.Signed(ctx, c, id, key, i == 1)
		if err != nil {
			return item, "", err
		}
		if value != "" {
			item.ContentType = &kind
			item.URL = &value
			return item, "", nil
		}
	}
	failed, retry, err := p.Artifacts.Failure(ctx, c, id, key, "")
	item.Status = "pending"
	if failed && retry == "" {
		item.Status = "unavailable"
	}
	return item, retry, err
}

func (p AudioPorts) conversationURL(ctx context.Context, c apix.Call, id string, row fields, windows *playbackWindows) (fields, error) {
	pieces := row["recording_pieces"] != nil
	var fingerprint string
	var err error
	switch {
	case pieces:
		if len(items(row["recording_pieces"])) == 0 && slices.ContainsFunc(audioFiles(row), damaged) {
			return fields{"status": "unavailable"}, nil
		}
		fingerprint, err = p.pieceFingerprint(ctx, c, id, row, windows)
		if err == nil && windows.damaged && len(windows.usable) == 0 {
			return fields{"status": "unavailable"}, nil
		}
	case slices.ContainsFunc(audioFiles(row), damaged):
		return fields{"status": "unavailable"}, nil
	default:
		fingerprint, err = p.fingerprint(row, p.Demand)
	}
	if err != nil {
		return nil, err
	}
	return p.resolveConversationURL(ctx, c, id, row, pieces, fingerprint)
}

func (p AudioPorts) resolveConversationURL(ctx context.Context, c apix.Call, id string, row fields, pieces bool, fingerprint string) (fields, error) {
	stamp := heldMap(row["conversation_audio"])
	stamped := plain(stamp["audio_files_fingerprint"])
	key, immutable, err := p.artifactKey(row, pieces, fingerprint, stamped)
	if err != nil {
		return nil, err
	}
	entry := fields{"status": "pending", "signed_url": nil, "content_type": nil, "duration": nil, "captured_duration": nil, "spans": []any{}}
	if key != "" {
		url, e := p.Artifacts.Signed(ctx, c, id, key, false)
		if e != nil {
			return nil, e
		}
		if url != "" {
			entry["status"], entry["signed_url"], entry["content_type"] = "cached", url, "audio/mpeg"
			if !cachedMetadata(entry, stamp) {
				_, err = internalFailure()
				return nil, err
			}
			return entry, nil
		}
	}
	failed, retry, err := p.Artifacts.Failure(ctx, c, id, "conversation", fingerprint)
	if err != nil {
		return nil, err
	}
	if failed && retry == "" {
		entry["status"] = "unavailable"
		return entry, nil
	}
	epoch := plain(row["playback_eager_epoch"])
	if epoch == "" && immutable {
		epoch = stamped
	}
	p.task(ctx, c, "amc-"+id+"-"+fingerprint, fields{"schema_version": 2, "uid": c.Tenant(), "conversation_id": id, "fingerprint": fingerprint, "caller": "sync_urls"}, epoch, retry)
	return entry, nil
}

func ruleDiscard(row fields) bool {
	decision := heldMap(row["relevance_decision"])
	if row["status"] != "completed" || decision["verdict"] != "discard" || decision["decided_by"] != "rule" {
		return false
	}
	for _, k := range []string{"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set"} {
		if heldOrigin(row[k]) {
			return false
		}
	}
	switch decision["reason"] {
	case "no_content_words", "filler_only", "mic_check", "empty_transcript":
		return true
	}
	return false
}

func originalIDs(row fields) []string {
	empty := []string{}
	if mixedAudio(row) || row["status"] == "failed" || row["status"] == "merging" || heldOrigin(row["merge_job_id"]) || ruleDiscard(row) {
		return empty
	}
	for _, key := range []string{"recording", "home_hidden", "v3_backfill_deleted_copies", "discarded", "v3_claims_transferred_to", "sync_merged_into", "dream_duplicate_of"} {
		if heldOrigin(row[key]) {
			return empty
		}
	}
	ids := items(row["record_wal_original_ids_v1"])
	count, valid := row["record_wal_original_v1"].(int64)
	if heldOrigin(row["v3_derived"]) {
		ids = items(row["record_wal_projected_original_ids_v1"])
		count, valid = 128, true
	}
	if !valid || int64(len(ids)) > count || count > 128 {
		return empty
	}
	result := []string{}
	for _, value := range ids {
		key := plain(value)
		if !matches(`^bp_wh_[0-9a-f]{64}$`, key) || slices.Contains(result, key) {
			return empty
		}
		result = append(result, key)
	}
	return result
}

func (p AudioPorts) artifactKey(row fields, pieces bool, fingerprint, stamped string) (string, bool, error) {
	immutable := pieces || p.Demand
	key := "conversation"
	if immutable {
		key += "-" + fingerprint
	}
	current := plain(row["conversation_audio_artifact_fingerprint"])
	expected := ""
	if pieces {
		expected = fingerprint
	}
	cached := fingerprint
	if !pieces && (current != "" || !immutable && len(stamped) == 64) {
		source, e := p.fingerprint(row, true)
		if e != nil {
			return "", false, e
		}
		if current != "" {
			expected = source
			key = "conversation-" + source
		}
		if !immutable && stamped == source {
			cached = source
			immutable = true
			key = "conversation-" + source
		}
	}

	if stamped != cached || current != expected {
		return "", immutable, nil
	}
	return key, immutable, nil
}

// FastAPI validates response metadata after any signing and enqueue work.
func playbackNumber(raw any) (float64, bool) {
	switch v := raw.(type) {
	case int64:
		return float64(v), true
	case float64:
		return v, !math.IsInf(v, 0) && !math.IsNaN(v)
	default:
		n, ok := captureNumber(raw)
		return n, ok && !math.IsInf(n, 0) && !math.IsNaN(n)
	}
}

func setDurations(files []fields, list []AudioURL, pieces bool) bool {
	i := 0
	for _, file := range files {
		if plain(file["id"]) == "" && !pieces {
			continue
		}
		if v, ok := file["duration"]; ok {
			n, valid := playbackNumber(v)
			if !valid {
				return false
			}
			list[i].Duration = apix.Float(n)
		}
		i++
	}
	return true
}

func cachedMetadata(entry, stamp fields) bool {
	for _, key := range []string{"duration", "captured_duration"} {
		if v := stamp[key]; v != nil {
			n, ok := playbackNumber(v)
			if !ok {
				return false
			}
			entry[key] = apix.Float(n)
		}
	}
	raw, has := stamp["spans"]
	if !has {
		return true
	}
	spans, ok := raw.([]any)
	if !ok {
		return false
	}
	out := make([]fields, 0, len(spans))
	for _, src := range spans {
		span := heldMap(src)
		id, valid := span["file_id"].(string)
		if !valid {
			return false
		}
		item := fields{"file_id": id}
		for _, key := range []string{"wall_offset", "artifact_offset", "len"} {
			n, valid := playbackNumber(span[key])
			if !valid {
				return false
			}
			item[key] = apix.Float(n)
		}
		out = append(out, item)
	}
	entry["spans"] = out
	return true
}
