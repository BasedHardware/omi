package listenlive

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	jsonv2 "encoding/json/v2"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// An allowlist keeps finalized projections, edits, batch, V3, shared rows,
// migration, and sync/recovery state outside this deliberately narrow writer.
func (b Binding) supported(d row) bool {
	origin, ok := d["started_at"].(time.Time)
	if !ok || !origin.Equal(b.Origin) || d["id"] != b.Conversation || d["status"] != "in_progress" || d["data_protection_level"] != "enhanced" {
		return false
	}
	for key, value := range d {
		if !b.accepts(key, value) {
			return false
		}
	}
	if d["transcript_segments"] == nil {
		return d["transcript_segments_compressed"] == nil && d["live_transcript_replay_receipt"] == nil && d["has_content"] == nil && d["recording_speaker_scopes"] == nil
	}
	return d["transcript_segments_compressed"] == true && d["audio_timeline"] != nil && d["external_data"] != nil && d["has_content"] == true && d["recording_speaker_scopes"] != nil
}

func (b Binding) accepts(key string, value any) bool {
	switch key {
	case "id", "status", "started_at", "data_protection_level", "client_processing":
		return true
	case "external_data":
		marker, ok := value.(row)
		return ok && len(marker) == 1 && marker["recording_session_id"] == b.Recording
	case "audio_timeline":
		timeline, ok := value.(row)
		return ok && len(timeline) == 1 && timeline["version"] == int64(2)
	case "visibility":
		return value == "private"
	case "deleted", "is_locked":
		return value == false
	case "private_cloud_sync_enabled", "has_content", "home_content_invalidated", "home_append_only", "transcript_segments_compressed":
		return value == true
	case "recording_speaker_scopes":
		scopes, ok := value.([]any)
		return ok && len(scopes) == 1 && scopes[0] == b.Connection+":0"
	case "recorded_start", "recorded_end", "arrival_at":
		_, ok := value.(time.Time)
		return ok
	case "clock":
		return value == "frame"
	case "home_source_version", "transcript_segments", "live_transcript_replay_receipt":
		text, ok := value.(string)
		return ok && text != ""
	}
	return false
}

const maxInline = 256 << 10

func (r *Replay) decode(d row) (*transcript, error) {
	t := &transcript{seen: map[string]bool{}, speakers: map[string]int{}}
	encrypted, ok := d["transcript_segments"].(string)
	if !ok {
		return t, nil
	}
	raw, err := r.codec.OpenProtectedJSON(r.b.Owner, encrypted)
	var rows []row
	if err != nil || len(raw) > maxInline || jsonv2.Unmarshal(raw, &rows) != nil || len(rows) == 0 ||
		json.Unmarshal(raw, &t.lines) != nil {
		return nil, ErrFenced
	}
	for i, line := range t.lines {
		if t.seen[line.ID] || !line.valid(r.b, rows[i]) || (i > 0 && line.Start <= t.lines[i-1].Start) {
			return nil, ErrFenced
		}
		assigned, known := t.speakers[line.Speaker]
		if !known {
			assigned = len(t.speakers)
		}
		if line.SpeakerID != assigned || assigned >= 99 {
			return nil, ErrFenced
		}
		t.seen[line.ID], t.speakers[line.Speaker] = true, assigned
	}
	if blob, present := d["live_transcript_replay_receipt"].(string); present {
		if err = r.hydrateReceipt(t, blob); err != nil {
			return nil, err
		}
	}
	return t, nil
}

func (r *Replay) hydrateReceipt(t *transcript, blob string) error {
	payload, openErr := r.codec.OpenProtectedJSON(r.b.Owner, blob)
	if openErr != nil || len(payload) > maxInline || jsonv2.Unmarshal(payload, &t.prior, jsonv2.RejectUnknownMembers(true)) != nil ||
		len(t.prior.Commits) == 0 || len(t.prior.Commits) > 2 {
		return ErrFenced
	}
	for _, commit := range t.prior.Commits {
		if len(commit) == 0 || len(commit) > 128 {
			return ErrFenced
		}
		for _, id := range commit {
			if id == "" || t.seen[id] {
				return ErrFenced
			}
			t.seen[id] = true
		}
	}
	return nil
}

func (r *Replay) protect(value any) (any, error) {
	raw, err := json.Marshal(value)
	if err != nil || len(raw) > maxInline {
		return nil, ErrFenced
	}
	return r.codec.ProtectJSON(r.b.Owner, raw, true)
}

func (r *Replay) patch(d row, t *transcript, absorbed bool) (row, error) {
	stored := make([]row, len(t.lines))
	var end float64
	for i, line := range t.lines {
		stored[i] = line.stored()
		end = max(end, line.End)
	}
	sealed, err := r.protect(stored)
	if err != nil {
		return nil, err
	}
	at := func(seconds float64) time.Time {
		return r.b.Origin.Add(time.Duration(math.RoundToEven(seconds*1e6)) * time.Microsecond)
	}
	start := at(t.lines[0].Start)
	update := row{"transcript_segments": sealed, "transcript_segments_compressed": true, "has_content": true,
		"recording_speaker_scopes": []string{r.b.Connection + ":0"}, "recorded_start": start, "recorded_end": at(end), "clock": "frame",
		"client_processing": docstore.DeleteField}
	if d["audio_timeline"] == nil {
		update["audio_timeline"] = row{"version": 2}
	}
	if d["arrival_at"] == nil {
		update["arrival_at"] = r.wall.Now().UTC()
	}
	if prev, ok := d["recorded_start"].(time.Time); ok && prev.Equal(start) && !absorbed {
		update["home_append_only"] = true
	} else {
		var version [16]byte
		if _, err = rand.Read(version[:]); err != nil {
			return nil, err
		}
		update["home_source_version"] = hex.EncodeToString(version[:])
		update["home_content_invalidated"] = true
	}
	if absorbed {
		update["live_transcript_replay_receipt"], err = r.protect(t.prior)
		if err != nil {
			return nil, err
		}
	}
	return update, nil
}

// Append re-reads the binding, lease, privacy and full encrypted state on
// every attempt. No watched lifecycle field changes, so no Redis epoch bump.
func (r *Replay) Append(ctx context.Context, id string, word soniox.Segment) (Delta, error) {
	fresh, err := r.word(id, word)
	if err != nil {
		return Delta{}, err
	}
	var delta Delta
	var next proof
	err = r.transact(ctx, func(tx *docstore.Tx, ref docstore.Ref, d row, t *transcript) error {
		var mergeErr error
		delta, next, mergeErr = t.merge(fresh, r.tail)
		if mergeErr != nil || len(delta.Segments) == 0 {
			return mergeErr
		}
		patch, patchErr := r.patch(d, t, len(delta.Removed) > 0)
		if patchErr != nil {
			return patchErr
		}
		return tx.Update(ref, patch)
	})
	if err != nil {
		return Delta{}, err
	}
	r.tail = next
	return delta, nil
}

// Client is the text-frame writer of a single serial WebSocket.
type Client interface{ WriteJSON(any) error }

// Deliver never emits speculative text. A failed send does not undo a commit.
func (r *Replay) Deliver(ctx context.Context, client Client, id string, word soniox.Segment) (Delta, error) {
	if client == nil {
		return Delta{}, ErrFenced
	}
	d, err := r.Append(ctx, id, word)
	if err != nil || len(d.Segments) == 0 {
		return d, err
	}
	if r.Err() != nil || ctx.Err() != nil {
		return d, ErrFenced
	}
	return d, client.WriteJSON(d.Segments)
}
