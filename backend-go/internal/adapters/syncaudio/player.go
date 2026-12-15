package syncaudio

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Reader reads the account marker, tombstone and conversation in one owner snapshot.
type Reader struct{ Docs *docstore.Store }

// Load treats a tombstoned conversation as absent even if an old copy remains.
func (r Reader) Load(ctx context.Context, c apix.Call, collection, id string, dst any) (bool, error) {
	if collection != "conversations" || !segment(id) {
		return false, synchttp.ErrUnavailable
	}
	var found bool
	err := r.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var tombstone map[string]any
		deleted, err := tx.Get([]string{"deleted_conversations", id}, &tombstone)
		if err != nil || deleted {
			found = false
			return err
		}
		found, err = tx.Get([]string{collection, id}, dst)
		return err
	})
	return found && err == nil, err
}

// Player binds private sync and derived storage. Artifacts selects Python's
// cloud_tasks read contract. This reader never dispatches work to Python.
type Player struct {
	Objects      *gcs.ObjectsService
	Sources      []string
	Cache        string
	Artifacts    bool
	Clock        clock.Clock
	Codec        crypt.Codec
	NewDecoder   func(int) (Decoder, error)
	Sign         func(context.Context, string, time.Duration) (string, error)
	LoadForWrite func(context.Context, string, string, any) (bool, error)
	CheckWrite   func(context.Context, string, string) error
}

func segment(s string) bool {
	return s != "" && s != "." && s != ".." && !strings.ContainsAny(s, "/\\\r\n\x00")
}

// Check every created generation against one final authority and playback snapshot.
func (s *Player) current(ctx context.Context, c apix.Call, r synchttp.PlaybackRequest) bool {
	var now synchttp.AudioConversation
	found, err := s.LoadForWrite(ctx, c.Tenant(), r.Conversation, &now)
	if err != nil || !found || now.Deleted || now.Locked || c.Err() != nil {
		return false
	}
	before, err := json.Marshal(r.Snapshot)
	if err != nil {
		return false
	}
	after, err := json.Marshal(now)
	return err == nil && bytes.Equal(before, after)
}

// Play never resolves a recording alias as an entire covering file: that could
// expose deleted or out-of-window audio. Only the v3 window builder can do that.
func (s *Player) Play(ctx context.Context, c apix.Call, r synchttp.PlaybackRequest) (synchttp.Playback, error) {
	var out synchttp.Playback
	if c.Err() != nil || !segment(c.Tenant()) || !segment(r.Conversation) || r.Snapshot.Pieces != nil || len(r.Snapshot.DeletedSpans) > 0 {
		return out, synchttp.ErrUnavailable
	}
	if len(r.Files) == 0 && (r.Snapshot.Owner == "batch_sync_v1" || r.Snapshot.Owner == "batch_live_v1") {
		return out, synchttp.ErrUnavailable
	}
	for _, f := range r.Files {
		id, ok := f["id"].(string)
		if !ok || !segment(id) || f["recording_id"] != nil {
			return out, synchttp.ErrUnavailable
		}
	}
	run := playbackRun{Player: s}
	prefix := c.Tenant() + "/" + r.Conversation + "/"
	var err error
	if r.Action == "download" {
		out, err = run.download(ctx, c, r, prefix)
	} else {
		out, err = run.warm(ctx, c, r, prefix)
	}
	if c.Err() != nil || (len(run.created) != 0 && !s.current(ctx, c, r)) {
		return synchttp.Playback{}, errors.Join(synchttp.ErrUnavailable, run.rollback(ctx))
	}
	if err != nil {
		return synchttp.Playback{}, err
	}
	return out, nil
}

// The final snapshot covers every cache generation created by this request,
// including a successful publication followed by a later part failing.
type playbackRun struct {
	*Player
	created []publication
}

func (s *playbackRun) download(ctx context.Context, c apix.Call, r synchttp.PlaybackRequest, prefix string) (synchttp.Playback, error) {
	var out synchttp.Playback
	for _, f := range r.Files {
		if f["id"] != r.FileID {
			continue
		}
		if r.Format == "pcm" {
			pcm, err := s.merge(ctx, c.Tenant(), prefix, f)
			if errors.Is(err, errMissing) {
				return synchttp.Playback{Missing: true}, nil
			}
			return synchttp.Playback{Audio: pcm, Extension: "pcm", ContentType: "application/octet-stream"}, err
		}
		obj, generation, err := s.cached(ctx, prefix, r.FileID, !s.Artifacts)
		if err != nil {
			return out, err
		}
		if obj != nil {
			return s.media(ctx, obj, r.Range)
		}
		if s.Artifacts {
			terminal, markerErr := s.terminal(ctx, prefix, r.FileID)
			if markerErr == nil && terminal {
				return synchttp.Playback{State: "unavailable"}, nil
			}
			return out, synchttp.ErrUnavailable
		}
		data, err := s.build(ctx, c, prefix, f, generation)
		if errors.Is(err, errMissing) {
			return synchttp.Playback{Missing: true}, nil
		}
		return synchttp.Playback{Audio: data, ContentType: "audio/wav", Extension: "wav"}, err
	}
	return out, synchttp.ErrUnavailable
}

func (s *playbackRun) build(ctx context.Context, c apix.Call, prefix string, f map[string]any, generation int64) ([]byte, error) {
	pcm, err := s.merge(ctx, c.Tenant(), prefix, f)
	if err != nil {
		return nil, err
	}
	data := wav(pcm)
	id, ok := f["id"].(string)
	// Reuse the admitted manifest. Like Python external_write_fence, check
	// the account and destructive-operation gate immediately before upload.
	// The final snapshot also checks the conversation and its tombstone.
	if !ok || c.Err() != nil || s.CheckWrite(ctx, c.Tenant(), "") != nil {
		return nil, synchttp.ErrUnavailable
	}
	pub, err := s.publish(ctx, "merged/"+prefix+id+".wav", id, generation, data)
	if err != nil {
		return nil, err
	}
	s.created = append(s.created, pub)
	return data, nil
}

func (s *Player) terminal(ctx context.Context, prefix, id string) (bool, error) {
	obj, err := s.lookup(ctx, "playback/"+prefix+id+".unavailable")
	if errors.Is(err, errMissing) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if obj.Size > 128 {
		return false, synchttp.ErrUnavailable
	}
	data, err := s.read(ctx, s.Cache, obj, 0, int(obj.Size), false)
	if err != nil {
		return false, err
	}
	switch string(data) {
	case "chunks_missing", "empty_audio", "source_changed":
		return true, nil
	default:
		// merge_failed is retryable by the merge worker, never a permanent 404.
		return false, synchttp.ErrUnavailable
	}
}

func (s *playbackRun) fileURL(ctx context.Context, c apix.Call, r synchttp.PlaybackRequest, prefix string, f map[string]any) (synchttp.AudioURL, error) {
	id, ok := f["id"].(string)
	if !ok {
		return synchttp.AudioURL{}, synchttp.ErrUnavailable
	}
	strict := !s.Artifacts && r.Action == "precache"
	obj, generation, err := s.cached(ctx, prefix, id, strict)
	if err != nil {
		return synchttp.AudioURL{}, err
	}
	if obj == nil && !s.Artifacts {
		if _, err = s.build(ctx, c, prefix, f, generation); err != nil {
			return synchttp.AudioURL{}, err
		}
		if r.Action == "precache" {
			return synchttp.AudioURL{}, nil
		}
		obj, _, err = s.cached(ctx, prefix, id, strict)
		if err != nil || obj == nil {
			return synchttp.AudioURL{}, synchttp.ErrUnavailable
		}
	}
	duration, _ := number(f["duration"])
	row := synchttp.AudioURL{ID: id, Duration: duration}
	if obj == nil {
		terminal, markerErr := s.terminal(ctx, prefix, id)
		if markerErr != nil || !terminal || r.Action == "precache" {
			return synchttp.AudioURL{}, synchttp.ErrUnavailable
		}
		row.Status = "unavailable"
		return row, nil
	}
	if r.Action != "urls" {
		return row, nil
	}
	link, signErr := s.Sign(ctx, obj.Name, time.Hour)
	if signErr != nil {
		return synchttp.AudioURL{}, synchttp.ErrUnavailable
	}
	row.URL, row.Status = &link, "cached"
	if s.Artifacts {
		content := mediaType(obj.Name)
		row.ContentType = &content
	}
	return row, nil
}

func (s *playbackRun) warm(ctx context.Context, c apix.Call, r synchttp.PlaybackRequest, prefix string) (synchttp.Playback, error) {
	var out synchttp.Playback
	for _, f := range r.Files {
		row, err := s.fileURL(ctx, c, r, prefix, f)
		if err != nil {
			return out, err
		}
		out.Files = append(out.Files, row)
	}
	if r.Action == "precache" {
		n := len(r.Files)
		out.State, out.Count = "started", &n
	} else if s.Artifacts && len(r.Files) > 0 {
		entry, err := s.conversation(ctx, r, prefix)
		if err != nil {
			return out, err
		}
		out.Conversation = entry
	}
	return out, nil
}
